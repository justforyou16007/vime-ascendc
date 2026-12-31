"""Export a VIME prompt index from the TaskPackages used by a Polar host."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

THIRD_PARTY = Path(__file__).resolve().parents[1] / "third_party"
PRO_RL = THIRD_PARTY / "ProRL-Agent-Server"
sys.path.insert(0, str(THIRD_PARTY / "trajevo/packages/ascendc-sandbox/src"))

from ascendc_sandbox import lint_task_package, load_task_package


def package_root(profile_path: Path) -> Path:
    profile = yaml.safe_load(profile_path.read_text(encoding="utf-8"))
    runtime = profile["operator_runtime"]
    if runtime.get("workflow") != "ascendc_sandbox":
        raise ValueError("Expected operator_runtime.workflow=ascendc_sandbox")
    sandbox = runtime["ascendc_sandbox"]
    if sandbox.get("task_dir") or not sandbox.get("tasks_root"):
        raise ValueError("Set ascendc_sandbox.tasks_root and leave task_dir empty for per-task lookup")
    # Polar resolves profile paths relative to its repository, not the profile file.
    return (PRO_RL / sandbox["tasks_root"]).resolve(strict=True)


def build_index(root: Path) -> list[dict]:
    rows = []
    for directory in sorted(root.iterdir()):
        if not directory.is_dir() or directory.name.startswith("."):
            continue
        if not any((directory / name).exists() for name in ("task.toml", "instruction.md", "tests", "environment")):
            continue
        problems = lint_task_package(directory)
        if problems:
            raise ValueError(f"{directory}: {', '.join(problems)}")
        task = load_task_package(directory)
        # Polar looks up tasks_root / op_name. trajevo.json may have a different display name.
        name = directory.name
        if name.strip() != name or "\\" in name:
            raise ValueError(f"Invalid Polar TaskPackage directory name: {name!r}")
        rows.append({"prompt": task.instruction, "label": name, "metadata": {"op_name": name}})
    if not rows:
        raise ValueError(f"No TaskPackages under {root}")
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True, help="Polar ascendc_sandbox YAML profile")
    parser.add_argument("--output", type=Path, default=Path("/mnt/pipeline-data/polar/task_packages.jsonl"))
    args = parser.parse_args()
    rows = build_index(package_root(args.profile))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False), file=stream)
    print(f"Indexed {len(rows)} Polar TaskPackages in {args.output}")


if __name__ == "__main__":
    main()
