# SchemaGen

主评测读取 `code/schemas/*_compiled/`。从仓库根目录可重建全部主实验产物。

```bash
python code/schemagen/compile.py --input inputs/telecom --out ../schemas/telecom_compiled
python code/schemagen/compile_dialogue.py airline
python code/schemagen/compile_dialogue.py retail
PYTHONPATH=benchmark/sopbench .venvs/sopbench/bin/python code/schemagen/compile_sopbench.py
python code/schemagen/compile_toolsandbox.py --input inputs/toolsandbox --out ../schemas/toolsandbox_compiled
```

Telecom 和 ToolSandbox 的 IR 来自历史 SchemaGen 工作区 GPT 和 GPT_TS 的 ir 目录。当前默认构建使用这两份冻结的 IR，不加载历史评测轨迹的修正。Airline 和 Retail 使用固定上游版本的 policy.md、公开工具签名、docstring 和 data_model.py；每份 IR 旁有生成模型、输入来源和提示摘要。SOPBench 使用七个领域的公开依赖表、正反措辞与参数默认值。ToolSandbox 通用族由 visible_tools_data/prompt.md 生成 IR，再经过与专用族相同的编译检查，执行时绑定可见工具名。可用 gen_ir.py --responses --model gpt-6.2-astra --data visible_tools_data --output inputs/visible_tools 重新生成。

重新研究 Airline 或 Retail 的信息来源时，将新 IR 与编译产物写到独立目录。下面的例子保留工具和政策并拿掉数据类型。生成程序读取 Responses 服务的 SCHEMAGEN_BASE_URL 和 SCHEMAGEN_API_KEY。若要运行三套全集，可先复制默认 bundle，再替换其中的实验域。

```bash
cp -r code/schemas runs/without-types
.venvs/tau2/bin/python code/schemagen/compile_dialogue.py airline --generate --model gpt-6.2-astra \
  --sources policy tools --workspace runs/airline-without-types --out runs/without-types/airline_compiled
bash scripts/run.sh --experiment rq3 --schema-root runs/without-types --out runs/rq3-without-types
```

Telecom 和 ToolSandbox 的 `gen_ir.py --sources workflow policy user_tools tools` 可选择追加哪些原始资料。每次运行记录实际文件名和完整提示的 SHA-256。比较来源时保持 prompt.md 固定，其中已有的领域词汇也要在报告中列明。

[研究问题与 C/P/M/K 分层](../../docs/method.md)

## 历史 Telecom 与 ALFWorld 研究记录

以下数字和绝对路径来自原实验，当前三套主评测的结果按本次运行另行统计。

## Status

Fully auto-generated (no golden), evaluated on local qwen3-8b:

| set | result |
|-----|--------|
| `telecom_strat90` (90 tasks, 1–8 stacked faults) | **89/90 = 98.9%, 0 timeouts** |

The one miss is a depth-6 MMS task (per-step SLM error compounding over a long chain, not a schema
bug). Ceiling = 100% (the sealed hand spec hits 2285/2285 on `telecom_full`).

How the score is built up: **C+P+M** (structure, from docs alone) gives a timeout-free skeleton; a
thin **K** layer (a few domain-perception caveats, learned from real failures via the run-log loop —
no golden) closes the rest.

---

## Layout

```
SchemaGen/
  .env                gen_ir.py credentials (git-ignored): EXT_API_KEY / EXT_API_URL / GEN_MODEL
  telecom_data/       the ONLY per-domain inputs:
      prompt.md           generation contract (annotated [PROTOCOL]/[C]/[P]/[M]/[R])
      workflow_solo.md    support-workflow document
      main_policy_solo.md suspension/payment/refuel policy (REQUIRED — payment subtree lives here)
      user_tools.py / tools.py   device + backend tool source
      k_caveats.json      authored K caveats (for the static inject_k path)
  gen_ir.py           docs -> IR        (external OpenAI-compatible model)
  compile.py          IR  -> spec       (C+P+M; deterministic; NEVER reads golden)
  inject_k.py         spec + K -> spec  (static last-mile K; reads no golden)
  diff.py             spec vs golden    (EVAL-ONLY; the ONLY script that reads golden)
  distill_runlog.py   tau2 results -> cases.json   (local)
  analyze_runlog.py   cases.json -> repairs.json   (external big model)
  <WS>/               per-run workspace: <WS>/{ir, compile, report.txt, cases.json, repairs.json}
  golden/ golden_minus_k/   eval references (diff.py only)
  ir/ compiled/       hand-authored reference build (compile.py with no --input)
  alfworld_data/      ALFWorld domain inputs (prompt.md + workflow_alfworld.md + tools.py)
  compile_alfworld.py IR -> ESSA spec (task_specs.json + subtask_specs.json for the LightWM harness)
  extract_golden_alfworld.py  dataset expert plans -> alfworld_golden/golden_traces.md (opt-in attach)
```

---

## ALFWorld domain (ESSA / LightWM harness target)

Same pipeline, third domain. The ALFWorld evaluation runs on the LightWM agent
harness (Wang et al., ICML 2026, https://openreview.net/forum?id=WLnpZpShzr),
whose reference implementation is not yet publicly released — request access
from the LightWM authors. `<LIGHTWM_ROOT>` below denotes that checkout. The
compiled spec is consumed by `ESSAAgent`
(`<LIGHTWM_ROOT>/src/LightWM/agent/ESSAAgent.py`), which loads it via the
`ESSA_SPEC_DIR` env var. The package includes the SchemaGen inputs
(`alfworld_data/`) and compiled specifications; historical generation
workspaces are intentionally excluded.

```bash
# from SchemaGen/
python3 gen_ir.py          --data alfworld_data --output GPT_ALF    # docs -> GPT_ALF/ir/
python3 compile_alfworld.py --input GPT_ALF                          # IR -> GPT_ALF/compile_alf/

# evaluate (from <LIGHTWM_ROOT>/, local vLLM):
ESSA_SPEC_DIR=<REPO_ROOT>/schemagen/GPT_ALF/compile_alf \
bash scripts/run_essa_with_local_model.sh --port 7000 --max-tasks 10
```

### Golden attachment — OPT-IN switch

For domains/tasks where golden traces exist, `gen_ir.py --golden <file-or-dir>` attaches
them to the generation prompt. **Default off** — the docs-only discipline stays the
default; golden attach is an explicit, stamped deviation:

```bash
python3 extract_golden_alfworld.py --data <LIGHTWM_ROOT>/data/alfworld/valid_seen --per-type 2
python3 gen_ir.py --data alfworld_data --output GPT_ALF_G --golden alfworld_golden
python3 compile_alfworld.py --input GPT_ALF_G
```

- `gen_ir.py` writes `<WS>/ir/provenance.json` (`golden_attached: true/false` + file list)
  on every run; `compile_alfworld.py` copies it into `compile_alf/` so the flag follows
  the spec into eval. **Golden-assisted numbers must be reported as such**, never mixed
  into docs-only results.
- Golden never lives inside a `<domain>_data/` folder and is never picked up implicitly.
- `alfworld_golden/golden_traces.md` lists which dataset trials it used — check overlap
  with the eval split before reporting.

### ALFWorld K loop (run-log repairs)

Same feedback loop as telecom, targeting the ESSA smoke logs:

```bash
python3 distill_alfworld.py --run <LIGHTWM_ROOT>/logs/essa_smoke_<ts> --output GPT_ALF_G  # -> cases.json
python3 analyze_runlog_alf.py --input GPT_ALF_G     # -> repairs.json (external big model)
python3 compile_alfworld.py   --input GPT_ALF_G     # auto-injects GPT_ALF_G/repairs.json
```

Injection is write-scope locked to two text surfaces: `field=executor_rules` REPLACES a subtask's
`executor_sys_rules` (max 3), `field=operation_note` APPENDS one line to its `operation_space`
under `[EXPERIENCE NOTES]`. Structural proposals are reported and skipped. `--no-repairs`
compiles the pre-K spec.

---

## Quickstart

Put credentials in `SchemaGen/.env` (git-ignored): `EXT_API_KEY`, `EXT_API_URL`, `GEN_MODEL=gpt-5.4`.

```bash
# from SchemaGen/
python3 gen_ir.py  --data telecom_data --output GPT   # 1. docs -> GPT/ir/
python3 compile.py --input GPT                         # 2. IR -> GPT/compile/  (C+P+M, runnable)
python3 diff.py    --input GPT                          # 3. (optional) eval-only diff vs golden
```

Evaluate on tau2 (from `tau2-bench/`, 8B vLLM on :9000):

```bash
OPENAI_API_BASE=http://127.0.0.1:9000/v1 \
SCHEMAFLEX_SPEC_DIR=<REPO_ROOT>/schemagen/GPT/compile \
scripts/run.sh <run-name> --task-set-name telecom_strat90 --max-concurrency 8
```

`gen_ir` calls an external model so the IR varies run-to-run, but `compile.py` is hardened (below)
so any reasonable IR compiles to a structurally sound, timeout-free spec — this is self-serve.

---

## How it works — C / P / M / K

- **C** — compiled skeleton from docs + tools (nodes, tools, writes, triggers, mappings).
- **P** — structural invariants enforced by `compile.py` lints.
- **M** — 8B-executor scaffolding (one-tool-per-subtask, `on_enter_reset`, `retest_guard`, explicit args).
- **K** — domain-perception caveats the 8B misreads; NOT in the docs, supplied last (see "Adding K").

C+P+M come purely from the docs. K is the only piece that needs experience.

### compile.py guarantees (generator-agnostic; no-ops on the hand build)

The agent's guarded walk has **no per-subtask step cap**, so an unsatisfiable `done` or a dead guard
= a hung task. `compile.py` repairs a noisy IR into a spec that can't hang and where every fix can
fire. Two buckets:

*Termination — no subtask can loop forever:*
- **satisfiable enum done** — a fix can't require its *pre-fix* value (`network_mode == '2g_only'`); use the post-fix target.
- **deferred-fix demotion** — a fix whose effect only lands after a reboot (`reset_apn_settings`) becomes a single-tool action; the dedicated REBOOT+RETEST nodes confirm.
- **parenthesis-free guards** — the runtime DSL is flat DNF; an `or` trigger is distributed (`A and (x or y)` → `A and x or A and y`), never parenthesized (which it mis-parses → guard always false).
- **drop tool-less nodes** — a tool-less subtask would send `tool_choice=required` with no tools → vLLM 400.

*Reachability — every fix's guard can actually become true:*
- **null-tolerant remediation gates** — an idempotent fix (`enable_`/`set_`/`grant_`) gates on `field != good`, not `== bad`, so it fires even when its diagnostic hasn't run (a null field). Real toggles keep strict `== bad`.
- **refuel is standard, not authorized** — `FIX_DATA_USAGE` gates only on the diagnostic `data_usage_exceeded`, never the ticket field `refuel_allowed` (unlike payment, which *does* gate on `pay_allowed`).
- **candidate_line_ids** — forced into the producer (`IDENTIFY_CUSTOMER`) + walker (`RESOLVE_LINE`) so line resolution can advance.
- **init authorization fields** — explicit ticket-extraction for `is_abroad` / `pay_allowed` / `refuel_allowed`; a bare "extract verbatim" leaves them null and fails-closed every fix gated on them.
- **dep-lint** — a guard reading `F == <value>` with no upstream producer gets the producing read-tool injected (from the IR's own tools_ir).
- **ESCALATE by type / family-merge** — recognize the transfer node by `type` (not a flag); merge over-split families to the 3 routing keys.

> Several of these encode hard rules distilled while hand-authoring the telecom schema (gate on what every
> tool reliably writes, never on a field the 8B omits; field types end in `|null`). They generalize.

---

## Adding K — two paths

**Feedback loop (used here; learns K from real failures, no golden):**

```bash
# after a tau2 run -> data/simulations/<run>
python3 distill_runlog.py --run data/simulations/<run> --output GPT   # -> GPT/cases.json
python3 analyze_runlog.py --input GPT                                 # -> GPT/repairs.json (external; GEN_EFFORT=medium to dodge gateway timeouts)
python3 compile.py --input GPT                                        # auto-injects GPT/repairs.json
```

Injection is **write-scope locked** to `parse_rules` / `executor_sys_rules` text — structural
proposals are reported and skipped, so the loop self-evolves but never drifts the structure.

**Static (authored):** `inject_k.py --input GPT` places the caveats from `telecom_data/k_caveats.json`
directly onto the relevant subtasks. Fast, no run needed.

---

## Rules (don't break these)

- **Edit only `telecom_data/prompt.md`, `compile.py`, `gen_ir.py`** to change generated quality —
  never hand-edit the generated `<WS>/ir` or `<WS>/compile` JSON.
- **`compile.py` never reads golden.** `diff.py` is the only golden reader, and it is **eval-only** —
  diff numbers must never feed generation or selection (that's leakage).
- Keep `main_policy_solo.md` in the inputs — the payment/suspension subtree is defined there, not in `workflow_solo.md`.
