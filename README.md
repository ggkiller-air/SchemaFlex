# SchemaFlex

**[我们的方法在 code/schemaflex/](code/schemaflex/)** · [官方评测在 benchmark/](benchmark/) · [新服务器部署](QUICKSTART.md)

正式方法将 **Executable Schema 与 Dependency-aware Pruning** 合为第一项贡献，第二项是 **SchemaGen 分层生成**，第三项是 **Repair and Revalidation**。τ² Telecom 的 ours 使用 base，按 schema 顺序选择满足依赖的子任务。三套主评测的完整运行入口为 `bash scripts/run.sh --experiment ours`。[方法与分层实验](docs/method.md)

| 想看什么 | 打开这里 |
|---|---|
| SchemaFlex 在不同评测里的实现 | [τ²](code/schemaflex/tau2/) · [SOPBench](code/schemaflex/sopbench/schemaflex_agent.py) · [ToolSandbox](code/schemaflex/toolsandbox/) |
| 任务定义、依赖条件、允许写入的字段 | [code/schemas/](code/schemas/) · [自动生成器](code/schemagen/) |
| ReAct、HiAgent 等对照方法 | [code/baselines/](code/baselines/) |
| 如何加载任务、连接模型和调用上游评分器 | [code/adapters/](code/adapters/) |
| 实验设置和任务清单 | [configs/experiments/](configs/experiments/) · [configs/tasksets/](configs/tasksets/) · [模型版本](configs/models/registry.json) |
| 安装、运行和测试 | [environments/](environments/) · [scripts/](scripts/) · [tests/](tests/) |
| 评测范围与已验证项目 | [评测协议](docs/protocols.md) · [验证记录](docs/validation.md) |

## 任务范围

官方项目通过 Git 子模块固定提交，启动脚本不会给上游打补丁。`paper` 是历史实验的任务选择参数。仓库只维护实验工程。

| Benchmark | 默认 full | paper | 入口 |
|---|---:|---:|---|
| τ² 对话 | 2,449 | 2,449 | Telecom 2,285、Airline 50、Retail 114。另有 Telecom Solo 和 strat90 |
| SOPBench | 830 | 261 | 全部 7 个领域。历史子集为 Hotel 和 Library |
| ToolSandbox | 1,032 | 54 | 上游 129 个基础场景及其增强版本。历史子集为 34 个单轮和 20 个多轮场景 |
| ALFWorld | 145 | 50 | TextWorld 可解的 valid_unseen 游戏。50 题来自历史运行的共同清单 |

`full` 指上表的范围。τ² 不含语音和知识检索任务，ALFWorld 不含训练集和视觉环境。ToolSandbox 的 1,032 个场景包含增强变体，不能当作 1,032 个独立基础任务。

## 最短路径

Linux 服务器需要 Git、Python 3.10+、Bash、uv 和此私有库的读取权限。连接已有 OpenAI 兼容推理服务时可以跳过本地 GPU 环境。

```bash
git clone https://github.com/ggkiller-air/SchemaFlex.git
cd SchemaFlex
bash scripts/setup.sh sopbench
bash scripts/smoke_test.sh sopbench
bash scripts/run.sh --benchmark sopbench --list
```

上面三条脚本不会请求模型。已在本机 8000 端口提供名为 qwen3-8b 的模型时，可运行以下命令。

```bash
bash scripts/run.sh --benchmark sopbench --domain library --limit 1 --out runs/first
bash scripts/aggregate.sh runs/first
```

请勿提交密钥、模型权重或原始运行日志。第三方条款见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
