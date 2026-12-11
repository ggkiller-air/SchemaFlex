# 旧 Retail schema 在当前 57 道开发对话上的成绩

| 载入的两个历史产物 | 满分 | 反馈组 | 留出组 | 有真实工具调用的题 | 真实写操作 |
|---|---:|---:|---:|---:|---:|
| 最早留存的 Retail Solo schema，原样放入对话执行器 | 3/57 | 3/28 | 0/29 | 0 | 0 |
| 研究开始前默认的 Retail 对话 schema | 3/57 | 3/28 | 0/29 | 9 | 0 |

两组满分题号均为 10、12、65。它们的官方评分依据包括环境数据库和自然语言断言。最早的文件在元数据中声明 Solo、8B 与稀疏 GPT-5.4 辅助。它与提交 0a4fc05 中 schemas/retail 下的两个 JSON 文件字节完全一致。今天的 Retail 环境明确拒绝 solo_mode。本次用仓库的对话执行器从空状态开始，两组都使用 Qwen3-8B、DeepSeek Flash 客户和开发裁判、种子 300、最多 150 步。早期 schema 没有对话执行器的身份入口配置，57 题都触发默认的“请告诉我账户电话号码”。另一份对话 schema 的 9 次工具调用均为按邮箱查找身份。[早期 schema](../../../../schemas/retail/task_spec.json) · [对话版 schema](../../../../schemas/retail_compiled/task_spec.json) · [逐题结果](historical-paired.csv) · [环境实现](../../../../../benchmark/tau2/src/tau2/domains/retail/environment.py)

当前仓库留存的稿件主表列出 Retail 有 114 题，匹配设置下的成功率格为空。附录历史表报告 SchemaFlex 在原 τ² 对话协议的汇总成功率为 87.6%，对应三个领域共 2,449 题、GPT-5.4 客户，Telecom 可使用辅助验证。这些档案没有提供本次 57 道 Retail 开发题的历史分项成绩，也没有证据证明仓库最早的 Solo 文件就是投稿时测出对话汇总分的文件。[历史稿件主表源码](https://github.com/ggkiller-air/SchemaFlex/blob/666feb2f9e4ccc9ebc3ed508e71f55ba47cb41a9/paper/tables/system.tex) · [历史汇总表](https://github.com/ggkiller-air/SchemaFlex/blob/666feb2f9e4ccc9ebc3ed508e71f55ba47cb41a9/paper/sections/appendix/comparisons.tex)

本次冻结输入、每题完整对话和官方评分保存在 runs/schemagen/retail/qwen-profile-v1 的 archive 与 dialogue 子目录中。档案重跑只用于比较，两份旧 schema 都没有作为新方案 2 的输入。

两套文件可在仓库根目录用 Git 核对来源。最早留存版本取自 `0a4fc05:schemas/retail/`，后来的主实验编译版本在提交 `1490378:code/schemas/retail_compiled/` 中已经存在。57 题的客户组划分与方案 2 相同。[开发分组](../gpt62-v1/dev-groups.csv)

交接时项目负责人查到 AAAI 版 Retail 为 59/114。这里的 3/57 只描述本次移植实验。新旧同题配对、已知的数据库失败与仍需补齐的旧版配置见[交接对照](../../../../../docs/handoff/retail-2026-12-12/README.md)。
