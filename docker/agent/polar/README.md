# 在 spec-kv 上使用 Polar 和 TrajEvo TaskPackage

VIME 用 `generate_rollout_polar_async` 和 `session_pool` 调度算子任务。Polar 负责启动 Agent、采集推理轨迹和管理远程容器。TrajEvo 的 `ascendc-sandbox` 在 Polar 主机上读取任务包、准备环境、收集源码并在独立环境执行验证。

## 1. 在 Polar 主机安装两个子仓

从 VIME 仓根目录执行，使用 Python 3.11 或更新版本。

```bash
git submodule update --init third_party/ProRL-Agent-Server third_party/trajevo
python -m pip install -e third_party/ProRL-Agent-Server -e third_party/trajevo/packages/ascendc-sandbox
```

两个顶层子模块都跟踪 `justforyou16007` 的 `main`。常规部署使用 VIME 提交中固定的版本。只初始化这两个子模块，避免导入 TrajEvo 内嵌的另一份 `polar.runtime`。

## 2. 配置任务与远程容器

把 `third_party/ProRL-Agent-Server/deploy/ascend_operator/profile.ascendc_sandbox.remote_ssh.yaml` 复制到仓外。替换全部占位符，配置容器 REST API、SSH 用户和密钥路径。不要提交含凭据的配置或渲染出来的拓扑文件。

| 配置项 | 设置 |
|---|---|
| `service.rollout_url` / `service.gateway_url` | Polar 主机可达地址，模板端口分别为 8180 和 8200 |
| `service.sglang_router_url` | VIME 的 vLLM 路由地址，`start_sync_hybrid.sh` 使用 8011 |
| `service.model_served` | 与训练入口的 `VLLM_SERVED_MODEL_NAME` 一致，模板模型名需修改 |
| `operator_runtime.workflow` | `ascendc_sandbox` |
| `operator_runtime.ascendc_sandbox.tasks_root` | Polar 主机上的任务根目录，`task_dir` 留空 |
| `operator_runtime.ascendc_sandbox.skills_source` | 默认从同级 TrajEvo 子仓读取技能包 |
| `operator.runtime` | 使用 `remote_ssh`，确保沙箱可写入工作目录和 `/logs` |

Polar 配置中的相对路径以 ProRL 仓根目录解析。任务根目录下每个子目录是一份完整的 TaskPackage。

```text
tasks_root/
  001_Add/
    task.toml
    instruction.md
    environment/
    tests/test.sh
```

## 3. 导出索引并启动 Polar

在 Polar 主机从 VIME 仓根目录运行。索引只包含指令和目录名，VIME 使用目录名作为 `metadata.op_name` 和标签。任务目录、源码和判分文件留在 Polar 侧。更新任务后重新生成索引。没有共享存储时，只需把索引同步到训练侧。

```bash
export POLAR_PROFILE=/etc/polar/ascendc.yaml
export POLAR_TASK_INDEX=/mnt/pipeline-data/polar/task_packages.jsonl
python scripts/prepare_polar_tasks.py --profile "$POLAR_PROFILE" --output "$POLAR_TASK_INDEX"
cd third_party/ProRL-Agent-Server
POLAR_RUN_ID="polar_$(date +%Y%m%d_%H%M%S)" bash deploy/ascend_operator/restart_polar_host.sh
```

## 4. 启动 VIME 并检查结果

在训练和推理节点检查网络、训练镜像、模型路径、断点目录、DSpark 权重和资源布局。将 Polar 及 vLLM 路由地址加入各节点的 `NO_PROXY` 和 `no_proxy`。以下命令在各节点的 VIME 根目录执行，替换示例主机名。

```bash
export POLAR_ROLLOUT_URL=http://polar-host:8180
export POLAR_TASK_INDEX=/mnt/pipeline-data/polar/task_packages.jsonl
# 训练主节点
bash scripts/start_sync_hybrid.sh
# 在另一台 worker 节点上执行
bash scripts/start_pd_worker.sh
```

训练侧向 `/rollout/operator_samples/submit` 提交任务，通过 `/rollout/task/{task_id}` 轮询结果。检查 Polar 是否按目录名找到了正确任务，独立判分能否产生 `reward.json`，训练侧能否收到有效分数、token 和 logprob，并在更新权重后进入下一轮。

在已初始化两个子仓且安装了测试依赖的环境可运行 `python -m pytest -q tests/test_polar_task_packages.py`。测试使用真实的配置展开、产物收集与奖励解析代码，远程执行和文件传输由测试替身模拟。
