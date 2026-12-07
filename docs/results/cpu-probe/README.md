# Gemma 和 Llama 的 τ² Telecom 工具验证

2026-12-07 在原开发服务器上运行。CUDA 初始化失败，改用 llama.cpp b13044 的 CPU 后端。三份 GGUF 权重均为 Q4_K_M，已逐一与 Ollama Registry 的 SHA-256 核对。原始输出、提示、调用参数、数据库回执摘要和模型来源保存在 results 下。

| 模型 | 按手机号查客户 | 用返回的 ID 取最近 1 张账单 |
|---|---|---|
| [Gemma-3-4B-IT](Gemma-3-4B-IT.json) | 返回 C1001 | 返回 1 张 |
| [Llama-3.1-8B 基础版](Llama-3.1-8B.json) | 选对工具，参数中复制了字段定义，未执行 | 未进入 |
| [Llama-3.1-8B-Instruct](Llama-3.1-8B-Instruct.json) | 返回 C1001 | 返回 1 张 |

两个指令模型使用聊天模板，基础版使用文本续写。每次给出本地 τ² Telecom 的全部 13 个客服工具定义，要求模型用 JSON 选择工具并填写参数。解析时允许去掉 Markdown 代码围栏，未改写参数。只执行通过检查的只读请求。第二步将第一步查回的客户 ID 提供给模型。温度为 0，seed 为 300，每次最多生成 128 个 token。

这项检查覆盖本地推理、工具选择、参数传递和模拟数据库执行。未运行完整 SchemaFlex 对话、ReAct 配对实验或原生 function calling 评测，不能据此估计论文成功率。未改动论文数据。


复现脚本见 [cpu_probe.py](../../../scripts/cpu_probe.py)。用 τ² 环境运行，传入本机 GGUF 权重和对应的校验清单。
