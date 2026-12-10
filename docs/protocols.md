# 评测协议

主仓库只保存上游 Git 引用。提交号记录在 [配置](../configs/benchmarks.json)，运行时检查子模块版本与工作区。代理、提示、工具解析和结果转换放在 [code/adapters](../code/adapters)。历史 SOPBench 补丁仅供核对，启动流程不会应用它。更新上游时应同步提交 Git 引用、配置、任务清单和测试记录。

## SOPBench

默认 `full` 覆盖 Bank 134、DMV 97、Healthcare 124、Hotel 195、Library 66、Online Market 172、University 42，共 830 题。每题用官方环境初始化数据库，调用上游有向图评测函数。运行时只给代理提供任务允许的工具。SchemaGen 从公开领域依赖表编译模板。客户模型按官方 user_info 生成首轮请求并回答补充问题。测试夹具注入的真实意图和用户已知信息不作为正式模型的预测。

`--suite paper` 选择 Hotel 和 Library。只有显式使用 `--suite paper --protocol legacy` 才启动旧版兼容路径。当前 ReAct、HiAgent 的提示和接口有适配，跨版本比较请同时重跑基线。

## ToolSandbox

主实验采用 `--suite no-rapidapi`，共 515 个场景。清单按场景最终生效的工具权限筛选，保留上游任务顺序。固定上游版本的 129 个基础场景各含原版和 7 个变体，共 1,032 个场景。主指标使用上游完整评价，严格相似度等于 1 计成功。历史 54 题还记录单独的 custom_similarity，不能混入主指标。正式分析应同时按基础场景和变体分组，避免把相关变体当作独立样本。

已有生成任务族按名称复用。工具名打乱或缺少专用任务族时，运行时将生成的通用步骤绑定到本轮可见工具。该适配器使用场景和角色自身的轮数限制，不能用统一的 --max-steps 推断实际轮数。按场景生效后的工具权限统计，515 个场景不提供 RapidAPI 工具，325 个提供但评分里程碑不要求调用，192 个至少有一项评分里程碑明确要求调用这类工具。实际执行在线工具时才访问 RapidAPI，例如天气、地理位置、股票或汇率查询。缺少相应服务时该场景记录为基础设施错误，可用 `--retry-errors` 补跑。

## τ² 和 ALFWorld

τ² 的 full 范围为 Telecom、Airline、Retail 的对话任务。固定版本的 2,285 道 Telecom 和 50 道 Airline 题全部由程序评分。114 道 Retail 题中有 40 道把 `NL_ASSERTION` 计入奖励，正常结束后使用 `gpt-6.2-sol` 对上游定义的断言逐条评分。保留上游提示和奖励合成规则。上游默认裁判为 `gpt-4.1-2025-04-14`，运行清单和逐题评分记录实际使用的裁判。例如 Retail 第 2 题要求客服告知用户有 10 种 T 恤可选。Telecom 可另选 Solo 或 strat90。ALFWorld 使用有效的 TextWorld valid_unseen 游戏，共 145 个，论文清单固定 50 个。ALFWorld 的 lightwm 和 compiled 需要私有的 LightWM 源码，其他 benchmark 的 lightwm-ablation 是本地消融实现，两者应分开标注。

## 比较与复现

- [RQ1](../configs/experiments/rq1.json) 在 τ²、SOPBench、ToolSandbox 比较 ReAct、HiAgent 和 SchemaFlex。
- [RQ2](../configs/experiments/rq2.json) 在 Telecom 全集比较四种调度策略，其中 base 为 ours。
- [RQ3](../configs/experiments/rq3.json) 用不同的 SchemaGen 产物在三套主实验清单上做配对评测。
- [RQ4](../configs/experiments/rq4.json) 更换客服模型，在三套主实验清单比较 ReAct 与 SchemaFlex。

这些配置覆盖已经接入的实验。复现特定论文表格前还应核对方法、任务 ID、用户模拟器、模型版本、精度、工具协议、预算和随机种子。每个实验目录只对应一组配置。汇总以全部指定任务为分母，错误和缺失项会阻止发布完整成功率。保存 manifest.json、结果与轨迹时注意脱敏。
