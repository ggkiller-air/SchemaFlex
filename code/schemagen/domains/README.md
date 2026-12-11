# 按领域开发 SchemaGen

每个领域在自己的目录登记允许读取的材料和开发样本。生成模型输出可执行的领域定义。适配器负责加载公开材料以及转换运行时格式。研究先在 Retail 开发，再将冻结的设计用于 Airline，随后选一个 SOPBench 领域检验不同约束表示。领域内改进记录修复与回归的任务 ID。候选规则合并到共享生成器时，重新测试已经开发的领域。

Retail 已在同一事件、条件、动作执行器上重建①与②，并完成 57 题配对评测。两组均有 3 题满分。①有 43 题遇到过没有合法动作的回合，②有 9 题在核验身份前调用了订单查询。[配对评测与失败案例](retail/eca-v1/results.md) · [执行器设计](retail/harness-design.md)

最新一轮使用项目提供的 Codex API 调用 GPT-6.2 Astra，完成 Retail 直接生成、结构化生成、两轮静态修订、两轮轨迹反馈修订四组对照。57 题满分数依次为 3、1、3、3，开发留出侧均为 0/29。[GPT 四组结果与规则分析](retail/gpt62-v1/results.md)

## 生成与修订对照

| 配置 | 生成器可见信息 | 比较 |
|---|---|---|
| 直接生成 | 公开领域材料、运行时接口，一次输出 IR | 测量起点 |
| 结构化生成 | 相同材料和接口，显式提取事实、建立动作契约，再为局部执行器写说明 | 有组织地生成领域定义能否改善执行 |
| 结构化生成＋静态审查 | 从同一份结构化初稿出发，用材料、schema 和编译诊断修订 | 衡量重新检查和额外生成预算的作用 |
| 结构化生成＋执行反馈 | 同一初稿、相同允许修改范围和修订预算，再提供开发任务的轨迹与结果 | 衡量外部执行证据的增量作用 |

直接生成和结构化生成共用最低格式要求、编译器和执行器。主比较固定生成模型，记录调用数和 token；比较生成策略时尽量匹配预算。两种修订配置固定轮数 T、生成调用和 token 上限。经验只来自开发集内用于修订的任务组，另留任务组检查改动能否迁移，定稿后使用盲测。逐域报告编译有效率、配对成功率、步数和首次可定位错误，并报告各域等权平均，避免 Telecom 的任务量决定总趋势。一次生成的小样本结果用于找机制，多次独立生成用于估计方法差异。

## 前期设计中 C、P、M 和 K 的位置

客服对话里已有两个不同层面的研究对象。Schema-Guided Dialogue 按服务提供意图、槽位与自然语言描述，ABCD 进一步标注客服政策约束下的动作序列。这支持在我们的错误分析里区分“漏掉业务概念”和“概念齐全但动作次序或前提有误”。独立的生成阶段是否有收益仍需做配对实验。[Schema-Guided Dialogue](https://arxiv.org/abs/1909.05855) · [Action-Based Conversations Dataset](https://aclanthology.org/2021.naacl-main.239/)

- **C 描述领域事实**。从公开政策、工作流和工具契约提取对象、状态、动作和业务限制。记录哪些信息可以从哪些文件得到。
- **P 描述可执行约束**。把事实编成动作的进入条件、允许写入的状态、完成所需的观测以及适用的后续步骤。编译诊断定位未声明字段或工具；轨迹可以揭示语法合法但不可达的流程。PROC2PDDL 将过程文本转换成带前置条件和效果的动作，并分别分析语法和语义错误。它的分步任务提示在该数据集上优于普通思维链，值得在本项目独立验证。[PROC2PDDL](https://aclanthology.org/2024.nlrse-1.2/)
- **M 描述执行器需要的局部说明**。在确定的动作和写权限下生成参数说明、观测解析和提问方式。M 的增益用相同 C/P 下的简短说明与显式说明比较。SWE-agent 实验表明，接口呈现方式可以影响代理行为；其软件工程任务与客服场景不同。[SWE-agent](https://arxiv.org/abs/2405.15793)
- **K 标注经验的来源和修订位置**。把开发轨迹涉及的错误映射回 C、P 或 M，保存证据与修改前后的行为。首轮直接生成时没有开发轨迹。ExpeL 从成功与失败轨迹提取经验，CRITIC 用外部工具反馈修订输出。这两项工作支持设置含轨迹和仅静态审查的配对对照。[ExpeL](https://arxiv.org/abs/2308.10144) · [CRITIC](https://arxiv.org/abs/2305.11738)

对 RSI 的问题限定为“何种可观察反馈足以指导下一次可靠修改、修改应落在哪一层、能否迁移到留出的任务组”。本实验固定生成过程，把一次修订修好与损坏的任务都计入。最终检查合成版本相对逐领域版本的收益和损失。

GEPA 从执行轨迹提炼提示修改，并合并在不同样本上有优势的候选。这里可以借用它的比较思路：保留各域候选，比较三种生成器在同一批留出组上的得分，即原始共用版、各域单独开发版、合成后冻结的共用版。另行记录适配器是否提供领域信息。共享规则若提高平均分却使某域退步，要列出该域的差值和失败类型。Darwin Gödel Machine 研究修改代理自身代码的递归过程；本项目可为这种研究提供“何时接受或撤销一次修改”的经验证据。[GEPA](https://proceedings.iclr.cc/paper_files/paper/2026/hash/0e9e708b6f48e14fd0ac29e167413f76-Abstract-Conference.html) · [Darwin Gödel Machine](https://arxiv.org/abs/2505.22954)

## Retail 第一版

[完整开发集结果与失败归因](retail/direct-v1/results.md) · [57 题的配对记录](retail/direct-v1/paired-dev.csv)

直接生成只使用固定的 τ² Retail 政策、公开工具签名与 docstring、数据模型和共用 IR 接口。它复用现有格式编译器。评测覆盖全部 57 道 Retail 开发题，种子 300，沿用项目默认的 150 步上限。20 道题包含自然语言断言，其余 37 道由程序评分。任务编号和打分标签仅供评测端读取。客服使用本地 Qwen3-8B。本次开发环境的客户与自然语言断言裁判使用其已配置的 DeepSeek Flash，正式协议的裁判另有配置。[领域配置](retail/direct-v1.json) · [直接生成提示](../direct-v1.md)

固定版本的生成模型是 DeepSeek V4 Pro。首次按 16,384 token 上限返回了被截断的 JSON。保留该次调用记录后，使用相同提示，将上限提高到 65,536，再独立调用一次并冻结其 IR。该版本用 7,077 个输入 token，24,647 个输出 token（含模型推理）。可直接从冻结的 IR 重建两份运行时 JSON。[首次调用](retail/direct-v1/truncated-16k.json) · [成功调用](retail/direct-v1/provenance.json) · [冻结的 IR](retail/direct-v1/workflow_ir.json)

```bash
python3 code/schemagen/compile_dialogue.py retail \
  --workspace code/schemagen/domains/retail/direct-v1 \
  --out runs/rebuild-retail/retail_compiled
```

下例在仓库根目录执行。通过环境变量 SCHEMAGEN_BASE_URL 和 SCHEMAGEN_API_KEY 指定生成服务。每次采样写入新目录，保留完整输入、原始输出、IR、调用元数据和可执行 schema。

```bash
.venvs/tau2/bin/python code/schemagen/direct.py retail --model deepseek-v4-pro \
  --out runs/schemagen/retail/direct-v1
bash scripts/run.sh --benchmark tau2 --domain retail --method schemaflex \
  --split dev --seed 300 --max-steps 150 \
  --schema-root runs/schemagen/retail/direct-v1/schemas --out runs/retail-direct-dev
```
