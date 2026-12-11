# Retail 四组 GPT 生成实验

四组已完成全部 57 题配对评测，满分题数依次为 3、1、3、3。[结果与失败机制](results.md) · [写工具可达性与状态写入](write-failures.md) · [逐题配对](paired-dev.csv)

四组使用同一版本 τ² Retail 的政策、工具签名与说明、数据模型，共享 ECA 执行器。生成器通过项目提供的 Codex 网关调用 Responses API，请求 `gpt-6.2-astra`、medium 推理强度、每次最多 65,536 个输出 token。每次调用存档实际返回的模型名、token 用量、提示和材料摘要、原始文本、验证后的规则。前一轮冻结的规则文件与诊断文件的 SHA-256 写入修订记录。

| 组别 | 初稿和修订证据 | 最终评测 |
|---|---|---|
| 1 直接 | 公开材料和可执行格式，一次生成 | 全开发集 |
| 2 结构化 | 方案 1 的输入，加上按业务动作整理合法前提、替代路径、证据来源、适用对象和结果的指令 | 全开发集 |
| 3 静态修订 | 从方案 2 出发，每轮对上一版做静态检查，GPT 根据检查结果和公开材料重写完整规则 | 全开发集 |
| 4 轨迹反馈修订 | 从方案 2 的同一份初稿出发，两轮均使用与方案 3 相同的静态检查，另提供上一版在反馈组的逐题得分、终止原因和压缩的动作与事实轨迹 | 全开发集 |

在本轮 GPT 评测开始前按已有客户组划分 57 题。按字典序排列 27 个组，使用 Python 的 `random.Random(300).sample(groups, 13)` 连续抽取，取首个含 28 题且含 10 道自然语言断言题的组合。本次为第 15 次抽取。反馈组 13 组 28 题，开发留出组 14 组 29 题，两侧各含 10 道自然语言断言题。方案 4 只读取反馈侧记录并移除任务编号、客户原文和评分断言，两轮的反馈分别来自方案 2 和方案 4 的第一轮产物。此前的 DeepSeek 实验已在全部 57 道开发题运行过；这 29 题是针对本次自动修订流程的留出题。独立盲测集留待设计定稿后使用。[分组清单](dev-groups.csv)

静态检查计算初始可选动作，核对工具覆盖，并逐条检查账户动作是否依赖身份查找证据、调用后是否有与回执有关的条件。检查输出是供生成器核对的候选问题。客服使用本地 Qwen3-8B BF16，客户及需要语言裁判的开发题使用项目开发环境的 DeepSeek Flash。固定每题最多 150 步、每次输出上限 1,024 token、种子 300，使用同一服务完成配对评测。

## 重现生成

在仓库根目录加载项目的 `SCHEMAGEN_BASE_URL` 和 `SCHEMAGEN_API_KEY`。以下命令生成方案 1 和 2，两组使用不同的空输出目录。

```bash
p=runs/retail-gpt-reproduction
mkdir -p "$p"
for arm in direct structured; do
  .venvs/tau2/bin/python code/schemagen/direct.py retail --api responses \
    --model gpt-6.2-astra --method "eca-$arm" --out "$p/$arm"
done
```

评测每份候选使用相同的 `--base-url`、`--method eca --split dev --seed 300 --max-steps 150`，以及该候选的 `--schema-root "$p/$arm/schemas"`，输出到 `"$p/$arm/eval-dev"`。每轮修订先使用下列命令准备静态审查，再生成新版本。方案 4 给审查命令额外传入 `--eval "$p/$parent/eval-dev"`，把生成方法从 `eca-static` 切换为 `eca-feedback`。两组第二轮的 parent 分别换成各自的第一轮版本。

```bash
parent=structured
arm=static-r1
python3 code/schemagen/domains/retail/review.py "$p/$parent" --round 1 --out "$p/$arm-review.json"
.venvs/tau2/bin/python code/schemagen/direct.py retail --api responses --model gpt-6.2-astra \
  --method eca-static --parent "$p/$parent/workflow_ir.json" \
  --review "$p/$arm-review.json" --out "$p/$arm"
```

四组运行结束后，运行 `python3 code/schemagen/domains/retail/four_way.py "$p" --csv "$p/paired-dev.csv"`，校验任务与运行配置并汇总三种口径。
