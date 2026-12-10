# 验证记录

## 主实验清单

ToolSandbox 的 515 个场景逐一与固定上游的工具权限比对，均不提供 RapidAPI 工具。τ²、SOPBench 和 ToolSandbox 共 3,794 项，按 11 份领域 schema 运行。H200 的成功率以该机正式运行的结果为准。

## 2026-12-10 上游全集与生成物

三套主环境按固定子模块加载 2,449 / 830 / 1,032 项。SOPBench 使用真实任务的助手提示逐项解析约束并调用官方评分函数，830 项均通过，未匹配子句为零。ToolSandbox 按编译后的 schema 路由，497 项匹配专用任务族，535 项采用动态绑定可见工具的通用步骤。τ² 三个域和 ToolSandbox 的冻结 IR 均可重编译得到字节一致的 schema。τ² 的正式加载器逐题核对了奖励条件，2,449 题中有 40 道 Retail 题在正常结束后使用独立自然语言裁判。


2026-12-07 在 Linux 主机验证。下列检查用于确认工程可运行，尚未在目标 GPU 服务器上进行全量模型评测。

| 检查 | 已验证的范围 |
|---|---|
| 安装 | 四个独立 Python 环境均通过 uv pip check，四个上游工作区干净 |
| 任务清单 | τ² 2,449，SOPBench 830，ToolSandbox 1,032，ALFWorld 145。ALFWorld 实际加载游戏并执行一步 |
| SOPBench | 830 题全部用测试夹具提供已知意图，运行控制流程并调用上游评分器，均返回评分。该检查不衡量模型解题能力 |
| ToolSandbox | 1,032 个场景均能加载、分配任务族并找到评分器。检查不调用外部工具 |
| 本地模拟服务 | 普通配置 24 组，加上私有 LightWM 两组共 26 组。另测两分片合并、缺题拦截、重复运行跳过和种子冲突拦截 |
| GPU 推理 | vLLM 环境完成依赖解析。当前主机 CUDA 初始化失败，未实测 GPU 启动、显存占用、吞吐或正式模型精度 |

## 真模型小样本

[单题记录](results/smoke.json) 使用 CPU llama.cpp、Llama 3.1 8B Instruct Q4_K_M，命令预算为 3 步和 192 tokens，ToolSandbox 另有自己的轮次限制。SOPBench 的 add_book/0 和 ToolSandbox 的 remove_contact_by_phone 各得 1 分，τ² Telecom 达到步数限制得 0 分，ALFWorld 的 ReAct 得 0 分。四条均产生有效结果。样本量很小，不能据此推断全量成功率。

[跨模型工具调用](results/cpu-probe/) 另测了 Gemma 3 4B IT、Llama 3.1 8B Instruct 和基础版。前两者通过两次数据库调用检查，基础版参数格式失败。

## 在目标机复查

按[部署说明](deployment.md)安装环境和 ALFWorld 数据后运行以下命令。

```bash
bash scripts/smoke_test.sh --all
bash scripts/test.sh
# 已取得可选 LightWM 源码时可改用 bash scripts/test.sh --lightwm
```

启动推理服务后先跑单题。目标服务器仍需实测 GPU 服务、模型权限、固定用户模拟器、裁判和 RapidAPI 订阅。模型权重、访问令牌和原始轨迹不随仓库分发。

## GitHub 迁移复查

从私有仓库重新克隆主项目，创建四个新虚拟环境，完成全量清单检查、24 组常规接口测试和断点续跑测试。ToolSandbox 与 ALFWorld 子模块直接从 GitHub 获取。τ² 和 SOPBench 的大文件使用本机 Git 缓存，另从各自的 GitHub 上游独立获取并比对了固定提交。复用了本机 uv 缓存和 ALFWorld 数据。可选的两组 LightWM 测试在有权限的原工作区通过。

RQ1 至 RQ4 的列表模式依次展开 9、4、6、2 组命令。当前入口在需要外部服务的任务上记录错误。`--keep-going` 会继续后续任务，τ² 已保存的完整对话可单独补评分。代理的健康检查和模型列表转发使用本地 HTTP 测试服务验证。
