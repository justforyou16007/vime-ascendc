"""Exercise VIME, Polar and TrajEvo together without an NPU or a live SSH service."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import yaml

from vime_bridge import wire
from vime_bridge.adapter import session_result_to_samples
from vime_bridge.config import resolve_polar_slime_config
from vime_bridge.rollout import PolarRolloutSchedulerError, _build_submission_payload

ROOT = Path(__file__).resolve().parents[1]
POLAR = ROOT / "third_party/ProRL-Agent-Server"
SANDBOX = ROOT / "third_party/trajevo/packages/ascendc-sandbox/src"


def submit(row):
    args = SimpleNamespace(polar_url="http://polar:8180")
    config = resolve_polar_slime_config(args)
    assert config.submit_mode == "operator_samples"
    assert config.scheduler_mode == "session_pool"
    sample = SimpleNamespace(**row, group_index=7, index=0)
    return _build_submission_payload(args=args, config=config, group=[sample], rollout_id=1, task_position=0)


@pytest.mark.parametrize("name", [None, "", "../foo", "x/y", "x\\y", "..", " op "])
def test_invalid_package_name(name):
    with pytest.raises(PolarRolloutSchedulerError, match="op_name"):
        submit({"prompt": "test", "metadata": {"op_name": name}})


def test_operator_scheduler_is_session_pool_only():
    with pytest.raises(ValueError, match="session_pool"):
        resolve_polar_slime_config(SimpleNamespace(polar_url="http://polar", rollout_scheduler_mode="group"))


@pytest.fixture
def package(tmp_path, monkeypatch):
    if not (POLAR / "src/polar").is_dir() or not (SANDBOX / "ascendc_sandbox").is_dir():
        pytest.skip("Initialize both top-level Polar and TrajEvo submodules for integration tests")
    monkeypatch.syspath_prepend(str(POLAR / "src"))
    monkeypatch.syspath_prepend(str(SANDBOX))
    task = tmp_path / "tasks" / "001_Add"
    (task / "environment").mkdir(parents=True)
    (task / "tests").mkdir()
    (task / "tests/test.sh").write_text("exit 0", encoding="utf-8")
    (task / "task.toml").write_text("[verifier]\n", encoding="utf-8")
    (task / "trajevo.json").write_text('{"operator":"Add"}', encoding="utf-8")
    (task / "instruction.md").write_text("实现 Add\nUse {x} and {y}.", encoding="utf-8")
    return task


def test_incomplete_package_rejected(package):
    from scripts.prepare_polar_tasks import build_index

    (package / "tests/test.sh").unlink()
    with pytest.raises(ValueError, match="tests/test.sh"):
        build_index(package.parent)


@pytest.mark.parametrize("lazy", [True, False])
def test_task_package_to_polar_and_verifier(package, tmp_path, lazy):
    from polar.config import RolloutServiceConfig
    from polar.gateway.node import GatewayNodeManager
    from polar.rollout.models import OperatorSampleRequest
    from polar.rollout.operator_profile import expand_operator_sample_request
    from polar.runtime.base import BaseRuntime
    from polar.trajectory.evaluator.ascendc_sandbox import AscendcSandboxEvaluator
    from polar.trajectory.models import Trace, Trajectory

    deploy = POLAR / "deploy/ascend_operator"
    profile = yaml.safe_load((deploy / "profile.ascendc_sandbox.remote_ssh.yaml").read_text(encoding="utf-8"))
    profile["operator_runtime"]["ascendc_sandbox"]["tasks_root"] = str(package.parent)
    topology = tmp_path / "topology.yaml"
    profile["paths"].update(output_dir=str(tmp_path / "output"), effective_topology=str(topology))
    path = tmp_path / "profile.yaml"
    path.write_text(yaml.safe_dump(profile), encoding="utf-8")
    index = tmp_path / "tasks.jsonl"
    for script, options in [
        (ROOT / "scripts/prepare_polar_tasks.py", ["--output", index]),
        (deploy / "tools/load_polar_profile.py", ["--repo-root", POLAR]),
    ]:
        subprocess.run([sys.executable, script, "--profile", path, *options], check=True, stdout=subprocess.DEVNULL)

    payload = submit(json.loads(index.read_text(encoding="utf-8")))
    assert payload["sample"]["op_name"] == package.name
    assert "task_source" not in payload["sample"] and "task_source_sha256" not in payload["sample"]
    rollout = RolloutServiceConfig.model_validate(yaml.safe_load(topology.read_text(encoding="utf-8"))["rollout"])
    request = expand_operator_sample_request(OperatorSampleRequest.model_validate(payload), rollout)
    assert request.instruction == (package / "instruction.md").read_text(encoding="utf-8")
    assert request.runtime.kwargs["ascendc_sandbox"]["op_name"] == package.name
    assert request.evaluator.strategy == "ascendc_sandbox"
    assert GatewayNodeManager._use_lazy_eval_runtime(request)
    evaluator = AscendcSandboxEvaluator(**request.evaluator.config)
    assert evaluator._load_sandbox_and_task()[1].root == package

    async def download(remote, local):
        if remote.endswith("/verifier"):
            (Path(local) / "reward.json").write_text('{"partial_credit":0.75}', encoding="utf-8")
        elif remote.endswith("/artifacts"):
            (Path(local) / "kernel.cpp").write_text("source", encoding="utf-8")

    agent, judge = Mock(spec=BaseRuntime), Mock(spec=BaseRuntime)
    for runtime in (agent, judge):
        runtime.exec.return_value = SimpleNamespace(return_code=0, stdout="", stderr="")
        runtime.download_dir.side_effect = download
    context = {"runtime": agent}
    if lazy:
        manager = GatewayNodeManager.__new__(GatewayNodeManager)
        managed = SimpleNamespace(runtime=agent, request=request, artifacts_dir=tmp_path)
        context = asyncio.run(manager._extract_ascendc_sandbox_artifacts(managed, request.evaluator))
    result = asyncio.run(evaluator.evaluate(
        None, artifacts_dir=tmp_path, fresh_eval_runtime=judge, refresh_runtime=True, **context
    ))
    assert result.outcome_reward == 0.75
    assert result.metadata["task_name"] == "Add"
    assert any(call.args[0] == str(package / "tests") for call in judge.upload_dir.await_args_list)
    trace = Trace(prompt_ids=[1], response_ids=[2], loss_mask=[1], response_logprobs=[-0.2], finish_reason="stop")
    graded = GatewayNodeManager._merge_eval_result(
        Trajectory(status="COMPLETED", traces=[trace]), result, request.evaluator
    )
    session = wire.SessionResult(
        session_id="test", task_id=request.task_id, status=wire.SessionStatus.COMPLETED,
        trajectory=graded.model_dump(mode="json"),
    )
    sample, = session_result_to_samples(session, group_index=7, trajectory_index=0, reward_key="score")
    assert sample.reward == {"score": 0.75}
    assert sample.tokens == [1, 2]
    assert sample.rollout_log_probs == [-0.2]
