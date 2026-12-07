# 评测协议

主仓库只保存上游 Git 引用。提交号记录在 [配置](../configs/benchmarks.json)，运行时检查子模块版本与工作区。代理、提示、工具解析和结果转换放在 [code/adapters](../code/adapters)。历史 SOPBench 补丁仅供核对，启动流程不会应用它。更新上游时应同步提交 Git 引用、配置、任务清单和测试记录。

## SOPBench

默认 `full` 覆盖 Bank 134、DMV 97、Healthcare 124、Hotel 195、Library 66、Online Market 172、University 42，共 830 题。每题用官方环境初始化数据库，调用上游有向图评测函数。运行时只给代理提供任务允许的工具。上游任务定义中的流程约束用于离线编译领域模板，这一设定应随论文结果披露。测试夹具注入的真实意图和用户已知信息不作为正式模型的预测。

`--suite paper` 选择 Hotel 和 Library。只有显式使用 `--suite paper --protocol legacy` 才启动旧版兼容路径。当前 ReAct、HiAgent 的提示和接口有适配，跨版本比较请同时重跑基线。

## ToolSandbox

固定上游版本的 129 个基础场景各含原版和 7 个变体，共 1,032 个场景。主指标使用上游完整评价，严格相似度等于 1 计成功。历史 54 题还记录单独的 custom_similarity，不能混入主指标。正式分析应同时按基础场景和变体分组，避免把相关变体当作独立样本。

602 个场景使用已有任务族，430 个进入基于可见工具的通用流程，其中包括缺少手写任务族的 344 个场景及额外的工具名打乱场景。需分组检查通用流程表现。该适配器使用场景和角色自身的轮数限制，不能用统一的 --max-steps 推断实际轮数。523 个场景的可选工具涉及 RapidAPI，部分只作为干扰项。全量前检查账号、订阅、用量和连通性。

## τ² 和 ALFWorld

τ² 的 full 范围为 Telecom、Airline、Retail 的对话任务。部分 Telecom 和 Retail 题需要独立的自然语言裁判。Telecom 可另选 Solo 或 strat90。ALFWorld 使用有效的 TextWorld valid_unseen 游戏，共 145 个，论文清单固定 50 个。ALFWorld 的 lightwm 和 compiled 需要私有的 LightWM 源码，其他 benchmark 的 lightwm-ablation 是本地消融实现，两者应分开标注。

## 比较与复现

- [RQ1](../configs/experiments/rq1.json) 在 τ²、SOPBench、ToolSandbox 比较 ReAct、HiAgent 和 SchemaFlex。
- [RQ2](../configs/experiments/rq2.json) 在 Telecom 比较四种调度策略。实验矩阵默认关闭 HILO。
- [RQ3](../configs/experiments/rq3.json) 覆盖 Telecom Solo、ToolSandbox 论文子集的两种 schema，以及 ALFWorld 的两种 LightWM 配置。
- [RQ4](../configs/experiments/rq4.json) 每个已部署模型分别执行 Telecom 的 ReAct 与 SchemaFlex。

这些配置覆盖已经接入的实验。复现特定论文表格前还应核对方法、任务 ID、用户模拟器、模型版本、精度、工具协议、预算和随机种子。每个实验目录只对应一组配置。汇总以全部指定任务为分母，错误和缺失项会阻止发布完整成功率。保存 manifest.json、结果与轨迹时注意脱敏。
