# SchemaFlex

[2026-12-12 Retail 研究交接、会话记录与可移植轨迹](docs/handoff/retail-2026-12-12/README.md)

SchemaFlex 用领域 schema 指导客服模型完成多轮工具任务。schema 定义子任务、前置条件和可用工具。执行器按依赖裁剪任务，修复环境后重新观测。正式评测直接加载仓库里的 11 份领域 schema。生成和修改 schema 是单独的离线实验。[方法与消融](docs/method.md) · [领域 schema 索引](code/schemas/README.md)

| 主评测 | 领域 schema | 任务清单 |
|---|---:|---|
| τ² | 3 | Telecom 2,285、Airline 50、Retail 114，共 2,449 题 |
| SOPBench | 7 | Bank、DMV、Healthcare、Hotel、Library、Online Market、University，共 830 题 |
| ToolSandbox | 1 | 手机助手环境。按实际工具权限筛出的 515 个场景均不提供 RapidAPI 工具 |
| 合计 | **11** | **3,794 项** |

研究 schema 设计时，可用 `--split dev` 选择开发集，定稿后用 `--split blind` 评估。两份清单按领域和题型固定，各 1,897 项。[题型覆盖与划分说明](configs/tasksets/schema-research-v1/README.md)

τ² Telecom 的 `base` 是 ours。三套评测都使用 DeepSeek 模拟客户。τ² Retail 有 40 题在对话结束后需要核对自然语言断言，主实验使用米醋的 `gpt-6.2-sol`，其余题目由程序评分。模型和任务范围写入每次运行的 `manifest.json`。[评测协议](docs/protocols.md)

## 在 H200 上运行

需要 Linux、Git、Bash、Python 3.10+、uv 和可用的 NVIDIA 驱动。在仓库根目录运行后续命令。安装脚本会拉取三个评测的固定版本并创建独立环境。

```bash
git clone https://github.com/ggkiller-air/SchemaFlex.git
cd SchemaFlex
bash scripts/run.sh --experiment ours --list
cp -n .env.example .env
chmod 600 .env
bash scripts/setup.sh tau2 sopbench toolsandbox inference
```

在 `.env` 中填写两项密钥。`USER_API_KEY` 用官方 DeepSeek 密钥，`TAU2_JUDGE_API_KEY` 用米醋密钥。示例已设置两个端点、Sol 的 Responses 接口和本地 Qwen3-8B 的 BF16 配置。若 H200 已有推理服务，可只安装三个评测环境，并按已部署模型更新 `SLM_*`、`MODEL_*` 和 `TOOL_INTERFACE`。[环境变量示例](.env.example)

单张 H200 上，在第一个终端启动客服模型。

```bash
bash scripts/download_models.sh --model qwen3-8b
bash scripts/serve.sh --model qwen3-8b --gpus 0 --tools text
```

在第二个终端先验证一题，再启动主实验。第一条命令检查模型服务，第二条同时检验 Retail 对话和裁判的接入。

```bash
curl -fsS http://127.0.0.1:8000/health
bash scripts/run.sh --benchmark tau2 --domain retail --task-id 2 --out runs/check-retail
bash scripts/run.sh --experiment ours --keep-going --out runs/ours
```

主实验按 benchmark 创建子目录。重复同一命令会从未完成的题目继续。可按下例查看单个 benchmark 的进度，去掉 `--partial` 汇总完整结果。[部署、分片与恢复](docs/deployment.md)

```bash
bash scripts/aggregate.sh runs/ours/00-tau2-schemaflex --partial
```

## 在哪里改代码

| 目的 | 位置 |
|---|---|
| 改代理、剪枝、修复与复测 | [code/schemaflex/](code/schemaflex/) |
| 研究生成器输入或查看实际加载的 schema | [code/schemagen/](code/schemagen/) · [code/schemas/](code/schemas/) |
| 改 benchmark 接入或基线 | [code/adapters/](code/adapters/) · [code/baselines/](code/baselines/) |
| 改实验组合、任务范围或模型版本 | [configs/experiments/](configs/experiments/) · [configs/tasksets/](configs/tasksets/) · [模型清单](configs/models/registry.json) |
| 核对上游版本、依赖或运行回归 | [benchmark/](benchmark/) · [environments/](environments/) · [tests/](tests/) |

对项目的离线检查与历史实验记录见[验证记录](docs/validation.md)。第三方组件及其许可证见[第三方说明](THIRD_PARTY_NOTICES.md)。
