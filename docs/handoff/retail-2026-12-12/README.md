# SchemaFlex Retail 换服务器交接 · 2026-12-12

从方案 2 的 `focus` 配置接着开发。它会让 Qwen 从已经核实归属的订单中显式选择当前操作对象。本轮同题满分从对照的 7/57 增到 9/57，上一轮主动查订单曾为 12/57，整题提升还未稳定。眼下有两个优先事项：复原 AAAI 的 59/114 系统，检验当前提议能否让客户看懂商品规格、价格和操作范围。[会话记录](session.md) · [最新实验报告](../../../code/schemagen/domains/retail/structured-development/focus-iterations/README.md)

## AAAI 的 59/114 和当前结果

项目负责人查到投稿版 Retail 成功 59/114，即 51.8%。当前显式选单为 9/57，即 15.8%。两者表面相差 36.0 个百分点。旧分子覆盖全 Retail，本轮只跑固定的 57 道开发题，缺少旧版逐题记录时无法得出同题降幅。旧稿归档给出原对话协议使用 GPT-5.4 客户，并报告三领域合计 87.6%；本地留存稿的匹配对照表中 Retail 对应的成功率格为空。具体产生 59/114 的启动命令、schema、执行器、Retail 的验证器配置和逐题奖励仍待原始记录确认。[历史协议表](https://github.com/ggkiller-air/SchemaFlex/blob/666feb2f9e4ccc9ebc3ed508e71f55ba47cb41a9/paper/tables/settings.tex) · [历史汇总表](https://github.com/ggkiller-air/SchemaFlex/blob/666feb2f9e4ccc9ebc3ed508e71f55ba47cb41a9/paper/sections/appendix/comparisons.tex)

- 会话早先所说的 **3/57** 来自两次旧文件移植实验。把 Solo 文件载入当前对话执行器后，身份入口退回默认的索取电话号码，57 题均无真实工具调用。载入另一份历史对话文件后，仅 9 题调用过按邮箱查身份的工具，两组都没有实际写操作。这说明移植存在接口失配，不能据此判断投稿版的能力。[移植实验](../../../code/schemagen/domains/retail/structured-development/historical-retail.md)
- 本轮 **9/57** 使用重新生成的 ECA 流程。53 道有参考写操作的题中，16 道至少精确完成一笔参考写入，全体共匹配 19/88 笔。官方奖励中，38 道已有明确的数据库失败，另有 5 道数据库通过但整题未过，4 道触及步数上限、1 道以错误数过多终止。由此可确定当前系统的首要损失在业务状态更新；即使把那 5 道数据库通过的题全算成功，也只有 14/57。等价写入可能与参考动作不同，正式得分仍取官方终态评估。[逐题成绩](../../../code/schemagen/domains/retail/structured-development/focus-iterations/tasks.csv) · [操作级记录](../../../code/schemagen/domains/retail/structured-development/focus-iterations/actions.csv)
- 原始结果到手后先按任务 ID 截取这 57 道的旧分数，逐题列出退步与恢复。对退步题核对身份查找、目标订单、提议、实际写调用、数据库及语言断言。核对旧版客户、裁判、轮数、是否有强模型协助，再在相同设置中分别替换 schema 和执行器。这样才能把协议差异与方法退步分开量化。当前独立盲测 57 题保留至定稿。

## 本次会话的研究决定

1. AAAI 后的重点是 schema 的组成因素。由 SchemaGen 依据公开材料生成领域 schema；各领域独立开发，观察哪些组成可合并。保留 `base` 作为现有 Telecom 主方法；Retail 这条实验线使用 `--method eca`。跨域研究清单覆盖 3 个 benchmark、11 个领域，开发和盲测各 1,897 项。[任务划分](../../../configs/tasksets/schema-research-v1/README.md)
2. 四种方案依次为直接生成、结构化生成、从结构化初稿静态修订、从同一初稿按反馈轨迹迭代。第一批完整对照为 3、1、3、3 道满分。当前专攻结构化生成，方案 4 暂停。实际生成使用 `gpt-6.2-astra`、medium；在线客服为 Qwen3-8B。研究者用反馈失败定位机制，生成输入与执行阶段均未使用官方成功对话或 Sol 轨迹。[四组对照](../../../code/schemagen/domains/retail/gpt62-v1/README.md) · [参考轨迹的范围](../../../code/schemagen/domains/retail/structured-development/failure-clusters/reference-inventory.md)
3. 全部 57 道开发题固定按客户组划分为反馈 28、开发留出 29。最后六组的满分数依次为同期对照 7、显式选单 9、参数草案 6、选单加草案 7、选单加库存计数 8、选单加核验问句计数 8。Sol 与 Qwen 在冻结的方案 1 上分别为 4/57、3/57。[最新六组](../../../code/schemagen/domains/retail/structured-development/focus-iterations/README.md) · [Sol 配对明细](../../../code/schemagen/domains/retail/structured-development/sol-actor-paired.csv)
4. 固定的 9 道未切换订单题，同期对照 4 道切对、1 道写对原先漏掉的操作；显式选单后分别为 8 道和 4 道。显式选单的反馈组还有 10 道出现正确操作与目标的提议但未提交。5 道始终参数不对；5 道曾提对参数，其中题 70、75 的客户要求解释替换 ID 对应的规格，题 70 还要求精确差价。下一项可检验的改动是让提议把真实查询得到的规格和金额与冻结参数一起展示，保持原有授权约束。比较该固定子集、整组反馈与留出成绩，列出新增与丢失的满分题。

## 新服务器先读轨迹，再复跑

以下命令在仓库根目录执行。新机器先用自己的 GitHub 凭据克隆仓库。预先安装 Python、uv；本地提供 Qwen 时还需 GPU 环境。[部署说明](../../deployment.md)

```bash
git clone https://github.com/ggkiller-air/SchemaFlex.git
cd SchemaFlex
git submodule update --init benchmark/tau2
d=code/schemagen/domains/retail/structured-development/focus-iterations
h=docs/handoff/retail-2026-12-12
mkdir -p runs/handoff-evidence
tar -xzf "$h/retail-dev-traces.tar.gz" -C runs/handoff-evidence
python3 "$d/stages.py" runs/handoff-evidence/focus-iterations-v1 runs/handoff-audit \
  --arms control focus draft focus-draft focus-count focus-count-grounded
cmp runs/handoff-audit/tasks.csv "$d/tasks.csv"
cmp runs/handoff-audit/actions.csv "$d/actions.csv"
```

归档含最近六组 342 条开发轨迹和上一轮主动查单对照 57 条，附每组运行清单。每道保留对话、工具调用、评分与逐轮状态；去掉供应商原始响应和音频等未用的消息元数据。以上核对只需要 Python 标准库和固定版本的 τ² 任务文件。归档 SHA-256 为 `1205875de1f95e0cb1c904dac277f2ed48740605d085497d350ab30da1a17177`。旧服务器的其余原始运行日志、生成服务日志和运行时快照在 `runs/schemagen/retail/`；如需完整原目录可另行使用 rsync 从有权限的旧机复制。

要开始一个新的显式选单实验，先运行 `bash scripts/setup.sh tau2`，再依部署文档启动 Qwen 服务或连接已有服务。在新机私有 `.env` 中配置客户与裁判的凭据和地址。为复现本轮，使用 `USER_MODEL=deepseek-flash`、`USER_REVISION=DeepSeek-V4.1-Flash-1017`、`TAU2_JUDGE_MODEL=deepseek/deepseek-flash`，并让裁判地址指向对应 DeepSeek 服务。仓库通用模板的裁判默认值与本轮不同。若需重新生成 schema，另设 `SCHEMAGEN_BASE_URL` 和 `SCHEMAGEN_API_KEY`。密钥、模型权重、虚拟环境由新机器提供。

```bash
d=code/schemagen/domains/retail/structured-development/focus-iterations
python3 "$d/compose.py" focus runs/handoff-focus/schema
unset SCHEMAFLEX_DRAFT SCHEMAFLEX_VARIANT_JOIN SCHEMAFLEX_CATALOG_COUNT
export SCHEMAFLEX_QWEN_EXECUTION=grounded-v1 SCHEMAFLEX_RECEIPT_INDEX=discover SCHEMAFLEX_ORDER_FOCUS=1
opts=(--benchmark tau2 --domain retail --method eca --split dev --seed 300
      --max-steps 150 --max-tokens 1024 --schema-root runs/handoff-focus/schema)
bash scripts/run.sh "${opts[@]}" --check
bash scripts/run.sh "${opts[@]}" --out runs/handoff-focus/eval-dev --keep-going --retry-errors
```

预检应显示 `tau2/retail OK 57`。六组 schema 可从仓库内冻结的 GPT 产物逐字节重组；其他组的执行开关见运行清单。短测默认 Slurm `overload/overload`，正式长跑用 `yangyc/user_wangzihao`。本轮任务均已结束，新机可以直接开始独立运行。[冻结清单](../../../code/schemagen/domains/retail/structured-development/focus-iterations/arm-manifests.json) · [生成与复现说明](../../../code/schemagen/domains/retail/structured-development/focus-iterations/reproduce.md)
