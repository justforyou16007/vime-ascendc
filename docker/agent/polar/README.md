# polar — ProRL-Agent-Server

Polar is the **agentic RL server** for SWE / operator / math scenarios. It is a
separate repo (a fork of NVIDIA-NeMo/ProRL-Agent-Server with the NPU adaptation
layer), so it is **not vendored here** — this dir only documents how to pull and
deploy it alongside the vime training image.

- package: `polar` (pure Python; `src/{polar, ascend_operator, slime_bridge}`)
- role: drives task rollouts and bridges to the vime trainer via `slime_bridge`
  (weight sync, task request/response); co-located with training (reserves a
  slice of NPUs via `polar_reserved`).
- runs each task inside the **sandbox** image (`ascendc-tilelang`, see
  `../sandbox/`).

## Pull (git submodules)

Both Polar and TrajEvo (`kernel-device-broker` branch, which ships `packages/ascendc-sandbox`) are tracked as git submodules:
- `third_party/ProRL-Agent-Server` -> `https://github.com/justforyou16007/ProRL-Agent-Server.git` (`feat/ascendc-rl-t2a-remote-ssh`)
- `third_party/trajevo` -> `https://github.com/justforyou16007/trajevo.git` (`kernel-device-broker`)

```bash
git submodule update --init third_party/ProRL-Agent-Server third_party/trajevo
pip install -e third_party/ProRL-Agent-Server
pip install -e third_party/trajevo/packages/ascendc-sandbox
```

> Note: Do not run `--recursive` blindly unless you also want nested submodules inside `trajevo`; installing `third_party/ProRL-Agent-Server` and `third_party/trajevo/packages/ascendc-sandbox` directly keeps a single shared `polar.runtime` copy.

## Deploy (Standalone Polar Host + `ascendc-sandbox` + RESTful API + SSH/PEM)

When deploying Polar on a **non-training host** with remote sandbox containers:
1. Pick the profile:
   - **SFT/RL aligned (`ascendc-sandbox`, recommended)**: `deploy/ascend_operator/profile.ascendc_sandbox.remote_ssh.yaml` — Polar Gateway proxies vLLM (token IDs, logprobs, policy version) while environment preparation, `.cannbot/skills`, pure source collection, and independent verification all delegate to `third_party/trajevo/packages/ascendc-sandbox`.
   - **Legacy `operator_runtime_t2a`**: `deploy/ascend_operator/profile.t2a.remote_ssh.yaml`.
2. Edit the chosen profile and replace all `<PLACEHOLDER_...>` fields:
   - `service.rollout_url` / `service.gateway_url` -> Polar host IP
   - `service.sglang_router_url` -> training-side vLLM router (`VLLM_ROUTER_IP:VLLM_ROUTER_PORT`)
   - `operator_runtime.ascendc_sandbox.tasks_root` (for `ascendc_sandbox` profile) -> TrajEvo `TaskPackage` root directory
   - `operator.runtime.rest_api.*` -> container management RESTful API endpoints/token (async 3-step: create -> poll status -> get SSH info; teardown: stop -> delete)
   - `operator.runtime.ssh.pem_path` -> PEM private key on the Polar host (`chmod 600`)
3. Start Polar on the non-training host:

```bash
cd third_party/ProRL-Agent-Server
POLAR_PROFILE=deploy/ascend_operator/profile.ascendc_sandbox.remote_ssh.yaml \
POLAR_RUN_ID=polar_$(date +%Y%m%d_%H%M%S) \
NO_PROXY=127.0.0.1,localhost,<train-host>,<vllm-host>,<polar-host> \
no_proxy=127.0.0.1,localhost,<train-host>,<vllm-host>,<polar-host> \
  bash deploy/ascend_operator/restart_polar_host.sh
```

3. On the training host (`start_sync_hybrid.sh` / `start_pd_worker.sh`), set:
   - `POLAR_HOST=<polar-host>` (or `POLAR_ROLLOUT_URL=http://<polar-host>:8180`)
   - `POLAR_CALLBACK_HOST=<train-head-ip>` (so Polar can POST `/callback/task_result` back to the trainer driver)

Traffic topology:
- Trainer <-> Polar: direct HTTP (task submit, `/callback/task_result`, policy pause/resume, vLLM proxy)
- Polar <-> Sandbox container: RESTful API (async create/stop/delete + status polling + recreate retry) + SSH/PEM (detached exec with disconnect recovery, tar file sync with retry, `-R` reverse tunnel with watchdog mapping container `127.0.0.1:18100` to Polar gateway `:8200`)

### Lifecycle Modes (`fast_init` switch)

In `profile.t2a.remote_ssh.yaml` under `operator.runtime.fast_init`:
- **`enabled: false` (standard mode)**: every rollout/eval runtime creates a new container via REST API (async polling up to `start_timeout_sec=900s`, retries on failure) and asynchronously stops/deletes it on completion.
- **`enabled: true` (`fast_init` container reuse pool)**:
  - Reuses a pool of `N` containers (either pre-created SSH entries with per-container `host`/`port`/`user`/`pem_path` in `fast_init.containers`, or REST-created up to `pool_size`).
  - Strictly exclusive lease (1 task per container; when eval uses `refresh_runtime=true`, a session holds 2 distinct containers simultaneously, so configure `pool_size >= 2`). Overflow callers wait in a FIFO queue up to `acquire_timeout_sec` (default `7200s` = 2 hours).
  - On first join, Polar records a baseline PID whitelist; on reuse/release, Polar kills all processes outside the whitelist and clears only the workspace directory (`workdir` + `/polar/session`).
  - If a pooled container fails health check or reset, Polar deletes it via REST API and recreates a fresh replacement via REST API.

### Standalone Reuse via `pip`

`ProRL-Agent-Server` stays an independent pure-Python package so other repositories can reuse `polar.runtime` directly via `pip install`:

```bash
pip install "git+https://github.com/justforyou16007/ProRL-Agent-Server.git@feat/ascendc-rl-t2a-remote-ssh"
```

See `third_party/ProRL-Agent-Server/src/polar/runtime/README.md` for the standalone API guide.

## Scenarios (profile + runtime)

`feat/ascendc-rl-t2a` ships three operator scenarios; pick the matching polar
profile + runtime dir:

| scenario | profile | runtime dir | sandbox |
|---|---|---|---|
| triton  | `deploy/ascend_operator/profile.vime.yaml` | `operator_runtime` | triton sandbox |
| ascendc (t2a) | `deploy/ascend_operator/profile.t2a.yaml` | `operator_runtime_t2a` | `ascendc-tilelang` |

See `../RUNBOOK.md` for the full launch flow (training container + polar host +
resource layout). The polar profile's inference endpoint (`sglang_router_url`
field, legacy name) points at vime's vLLM router `:8001`.

## Pin

Tentative branch `feat/ascendc-rl-t2a` — currently at `4f0e1a4e`. Pin an exact
commit for reproducibility once it stabilizes.
