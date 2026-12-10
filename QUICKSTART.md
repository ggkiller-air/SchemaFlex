# 新服务器部署与运行

[阅读 SchemaFlex 实现](code/schemaflex/) · [查看官方评测](benchmark/)

## 1. 拉取代码

先用自己的 GitHub 凭据登录。默认只下载主仓库，安装脚本会为所选 benchmark 拉取固定提交。也可直接用 `git clone --recurse-submodules`。增量更新时运行 `git submodule update --init --recursive`，不要在子模块内切换开发分支。

```bash
git clone https://github.com/ggkiller-air/SchemaFlex.git
cd SchemaFlex
command -v uv || python3 -m pip install --user uv
export PATH="$HOME/.local/bin:$PATH"
cp -n .env.example .env
chmod 600 .env
bash scripts/setup.sh
bash scripts/setup.sh alfworld-data
bash scripts/smoke_test.sh --all
```

只跑其中几项时，安装和检查脚本都可接收名称列表，例如 `bash scripts/setup.sh tau2 toolsandbox`。四个环境分别使用 Python 3.12、3.9、3.11 和 3.10，对应 tau2、toolsandbox、sopbench 和 alfworld。uv 可自动安装解释器。ALFWorld 数据沿用上游下载器，已有数据时设置 `ALFWORLD_DATA` 并省略下载。需包含 `json_2.1.1/valid_unseen`。

在有权限的机器上用 `bash scripts/setup.sh lightwm` 安装可选的私有 LightWM 源码。只有 ALFWorld 的 lightwm 和 compiled 依赖它。完整离线回归用 `bash scripts/test.sh --lightwm`，没有这份源码时用 `bash scripts/test.sh`。这些检查不会产生论文成绩。

## 2. 配置推理

使用已有服务时，编辑 .env 的 `SLM_MODEL_NAME`、`SLM_BASE_URL` 和 `SLM_API_KEY`。模型名必须与服务返回的 ID 一致。客户模拟器默认使用官方 DeepSeek 的 `deepseek-v4-flash`，温度 0，超时 120 秒。在 .env 设置独立的 `USER_API_KEY`。服务接入时把实际精度、模型版本与工具协议填入 `MODEL_PRECISION`、`MODEL_REVISION` 和 `TOOL_INTERFACE`。配置文件由 Bash 加载，变量值包含特殊字符时用单引号。

本机 NVIDIA 部署用单独环境。下面用一个终端启动服务，另一个终端启动实验。需要 Linux x86-64、支持 BF16 的 GPU 和与 PyTorch 2.8.0 兼容的驱动。先检查 `nvidia-smi` 和可用显存。

```bash
bash scripts/setup.sh inference
bash scripts/download_models.sh --model qwen3-8b
bash scripts/serve.sh --model qwen3-8b --gpus 0 --tools text
```

- 多卡用 `--gpus 0,1`，已有 Hugging Face 格式的权重可用 `--path /path/to/checkpoint`。上下文默认 16,384，可用 `--max-model-len` 和 `--memory` 调整。服务只监听回环地址。
- [模型清单](configs/models/registry.json) 固定了 Qwen3 三个尺寸、Gemma 3 4B IT、Llama 3.1 8B 基础版和 Instruct 版。Gemma 和 Llama 需有对应访问权限并设置 HF_TOKEN。基础版仅供续写验证，客服使用 Instruct 版。切换时同步修改 .env 和启动参数。
- `--tools text` 使用统一 JSON 工具转换，`--tools native` 在 Qwen3 或 Llama Instruct 上使用 vLLM 原生解析，`--tools none` 只启动普通聊天服务。Gemma 使用 text。对比实验应固定协议并核对实际输出。自建服务在 8000 端口，text 模式的内部 vLLM 还使用 18000 端口。
- τ² 的 40 道 Retail 题在对话正常结束后使用上游自然语言裁判 `gpt-4.1-2025-04-14`。在 `.env` 设置 `OPENAI_API_KEY`，使用兼容服务时配置 `OPENAI_API_BASE`。可在服务就绪后用 `--retry-errors` 对保存的对话补评分。ToolSandbox 执行天气、位置等在线查询时读取 `RAPID_API_KEY`，需要对应 API 的订阅。

服务就绪后，在运行脚本的机器检查健康状态和模型 ID。若使用远端服务或修改了端口，替换下面的地址并按服务要求设置认证。

```bash
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/v1/models
```

## 3. 单题后再全量

```bash
bash scripts/run.sh --benchmark tau2 --domain telecom --limit 1 --out runs/check-tau
bash scripts/run.sh --benchmark sopbench --domain library --limit 1 --out runs/check-sop
bash scripts/run.sh --benchmark toolsandbox --suite paper --task-id remove_contact_by_phone --out runs/check-ts
bash scripts/run.sh --benchmark alfworld --method react --limit 1 --out runs/check-alf
```

检查 result.json 和轨迹后，按需要启动全量。每条命令独立执行。下列名称仅作示例，使用新模型或新配置时应更换输出目录。省略 `--out` 可按配置自动生成目录。

```bash
bash scripts/run.sh --benchmark tau2 --suite full --method schemaflex --out runs/tau
bash scripts/run.sh --benchmark sopbench --suite full --method schemaflex --out runs/sop
bash scripts/run.sh --benchmark toolsandbox --suite full --method schemaflex --out runs/ts
bash scripts/run.sh --benchmark alfworld --suite full --method react --out runs/alf
```

加 `--list` 只看数量，加 `--check` 加载环境。单个参数名和值用空格分隔。离线检查通过不代表模型服务、API 权限或完整任务成功率已验证。

## 4. 多卡分片与恢复

在不同进程运行下列两条命令，指向同一推理服务和支持文件锁的同一输出目录。多卡张量并行在 serve.sh 中设置，任务分片负责并发请求，两者可以组合。

```bash
bash scripts/run.sh --benchmark sopbench --shard 0/2 --out runs/sop-shared
bash scripts/run.sh --benchmark sopbench --shard 1/2 --out runs/sop-shared
bash scripts/aggregate.sh runs/sop-shared
```

再次执行同一命令会跳过已完成的任务，包括奖励为零的任务。默认遇到基础设施错误停下，`--keep-going` 可继续。排除故障后加 `--retry-errors` 重试，旧错误会保留。汇总脚本拒绝给未完成实验报成功率，`--partial` 可查看进度。更改代码、任务清单、端点或配置后请换新目录。

## 5. 实验矩阵

```bash
bash scripts/run.sh --experiment ours --plan
bash scripts/run.sh --experiment rq1 --plan
bash scripts/run.sh --experiment rq2 --list
bash scripts/run.sh --experiment rq3 --plan
bash scripts/run.sh --experiment rq4 --model llama-3.1-8b-instruct --plan
```

去掉 `--plan` 或 `--list` 后会实际运行。RQ4 每次使用一个已启动的模型，换模型后再执行，固定模拟用户。RQ1 基础矩阵只包含已接入三套环境的共同方法。RQ3 通过 --schema-root 选择生成版本。实验矩阵不包括所有待定论文配置，详见[协议](docs/protocols.md)。
