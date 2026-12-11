# vime + Polar 部署总指引(docker/agent)

vime 算子 RL 全栈的容器镜像与部署脚本,目标平台 **Ascend A3(910_93 类)/ aarch64,
CANN 9.0.0**。这是**统一入口**——下面先讲三块怎么拼、外部按什么顺序用,再给文档索引。

## 三块组成

| 目录 | 镜像 | 是什么 |
|-----|------|--------|
| [`training/`](training/) | `vime:a3-release` | RL **训练镜像**:vllm / vllm-ascend / Megatron / MindSpeed / fla_npu,各自从**官方上游** pin 版本 + 小 patch。NPU 自定义算子首次进容器再编(build 期无 NPU)。 |
| [`sandbox/`](sandbox/) | `ascendc-tilelang:v1`(profile 里现名 `sandbox:v1`) | Polar agent 跑任务的**沙箱镜像**:TileLang(源码编)+ torch/torch_npu + cmake<4 + Claude Code CLI。 |
| [`polar/`](polar/) | — | **Polar**(`ProRL-Agent-Server`,agentic RL server)。保持独立 Python 包并以 git submodule 纳入 `third_party/ProRL-Agent-Server`（分支 `feat/ascendc-rl-t2a-remote-ssh`，可被其他仓库 `pip install` 复用）；保留 Polar Rollout/Gateway 抓 token_ids/logprobs 与版本控制，支持部署在非训练主机上，提供标准 RESTful API 异步生命周期与 `fast_init` 预创建容器复用池，并通过 SSH + PEM（含断联恢复与 `-R` 反向端口转发）驱动沙箱容器。 |
| `third_party/trajevo` | — | **TrajEvo (`kernel-device-broker` 分支)** 中的 `packages/ascendc-sandbox`。与 SFT 数据生产共用同一套 TaskPackage、工作区初始化、`.cannbot/skills` 与独立验证器判分，通过 Polar 的 `workflow: ascendc_sandbox` + `evaluator: ascendc_sandbox` 接入 RL rollout，实现 SFT/RL 环境与数据 100% 对齐。 |

```
  training/  vime:a3-release   (RL 训练器: actor + vLLM rollout)
        │  直连 HTTP（任务提交/回调 + vLLM proxy）
  polar/    third_party/ProRL-Agent-Server (独立 Python 包，部署在非训练主机：Gateway 抓 token_ids/logprobs)
        │  环境准备 / 源码收集 / 独立验证器 -> third_party/trajevo/packages/ascendc-sandbox (SFT/RL 统一)
        │  容器供给 -> polar.runtime (标准 REST 异步模式 / fast_init 预创建复用池)
        │  SSH + PEM（脱离终端 exec 断联恢复 / tar 同步重试 / -R 反向隧道看门狗）
  sandbox/  ascendc-tilelang   (每任务执行环境: sshd + tilelang / AscendC)
```

## 外部使用流程(按此顺序)

1. **构建训练镜像** —— 按 [`training/README.md`](training/README.md):把 triton-ascend
   wheel 放进 `training/wheels/`,`docker build -f Dockerfile.release -t vime:a3-release .`。
   (本地测试可用 `Dockerfile.release.cann900`。)
2. **首次编 NPU 算子** —— 在 A3 机器上进训练容器跑一次
   `bash /workspace/build_npu_kernels.sh`(编 vllm-ascend 自定义算子 + fla_npu),
   可选 `docker commit` 成 `vime:a3-final`。
3. **构建沙箱镜像** —— 按 [`sandbox/README.md`](sandbox/README.md):
   `bash build_ascendc_tilelang.sh` 出 `ascendc-tilelang:v1`。
4. **拉起 Polar** —— 按 [`polar/README.md`](polar/README.md):在宿主机 clone
   `ProRL-Agent-Server` checkout `feat/ascendc-rl-t2a`、`pip install -e`。
5. **启动训练** —— 按 [`RUNBOOK.md`](RUNBOOK.md):单机/双机拉起 vime+polar,
   profile 按场景选(triton→`profile.vime.yaml`,ascendc→`profile.t2a.yaml`)。

## 文档索引

- [`RUNBOOK.md`](RUNBOOK.md) —— **主启动参考**(镜像加载、Polar profile、resource
  layout、单机/双机启动命令、调参、验证、常见问题)。
- [`training/README.md`](training/README.md) —— 训练镜像构建 + 首次算子编译 + 依赖基线表。
- [`sandbox/README.md`](sandbox/README.md) —— 沙箱镜像构建 + A3/aarch64 说明。
- [`polar/README.md`](polar/README.md) —— Polar 拉取 + 场景(triton/ascendc)profile 对照 + 部署。

## 提交进 vime 仓的约定

- `training/wheels/*.whl`(triton-ascend wheel,~188MB)**已 .gitignore**,不提交;按
  `training/README.md` 从 gitcode releases 下载。
- `training/patches/*.patch`(小文本)与所有 Dockerfile/脚本正常提交。
- Polar 是独立仓(不 vendor 进来),`polar/` 只写怎么拉+部署。
