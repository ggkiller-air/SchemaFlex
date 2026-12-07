# SchemaFlex

在一台新服务器上运行 SchemaFlex、对照方法和四套评测。代码与论文放在本仓库，官方 benchmark 按提交号下载到 `benchmarks/`。主入口不会给上游打补丁。每次运行保存任务清单、种子、方法配置、代码版本、单题轨迹和官方评分。

**先看 [新服务器部署](QUICKSTART.md)、[评测协议](docs/protocols.md) 和 [验证记录](docs/validation.md)。**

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

| 目录 | 用途 |
|---|---|
| [src/schemaflex](src/schemaflex) | 原始运行时和单独保存的 corrected 版本 |
| [src/schemagen](src/schemagen) · [schemas](schemas) | 离线编译器、领域资料及专家和编译 schema |
| [adapters](adapters) · [src/baselines](src/baselines) | 运行适配、基线与评分接线 |
| [configs](configs) · [tasksets](tasksets) | 上游提交、模型 revision、实验矩阵、只含标识符的任务清单 |
| [environments](environments) · [scripts](scripts) | 独立依赖锁、下载、服务、运行、汇总 |
| [tests](tests) · [results](results) | 可重跑的检查和小规模验证记录 |
| [paper](paper) | 2026-12-07 用户提供的 ACL 稿件。在根目录运行 `bash paper/build.sh --fresh` |

保留旧仓库以核对来源。当前项目没有自动同步旧仓库的后续更改。不要提交 .env、权重、原始运行日志、评审材料或同学的私有数据。第三方条款见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
