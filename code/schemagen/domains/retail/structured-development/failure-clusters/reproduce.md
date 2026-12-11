# Reproduce the Retail feedback experiments

Run from the project root in the project environments. Each candidate was frozen before its own evaluation. The `base.json` workflow and the two model-generated declarations are preserved beside this file. `arm-manifests.json` records schema and runner hashes, models, revisions, settings and environment flags. The original full runs, exact runner copies, launchers, prompt and response logs are in `runs/schemagen/retail/failure-clusters-v1`.

To regenerate one declaration, load the existing schema-generator API configuration and run `generate.py index <output>` or `generate.py join <output>` with the Python environment containing the OpenAI client. The prompt and its SHA-256 are saved. Each generation uses public policy, public tool signatures/docstrings, model types and the common frozen workflow. Generated output can vary between API calls.

To reproduce the evaluated schema files using the saved declarations, add the contents of `receipt-index.json` to the base object as `receipt_index`. For repeat, join and combined, also add `variant-join.json` as `variant_join`. Save under `<schema-root>/retail_compiled/eca.json`. The three schemas within each group were byte-identical. Exact serialization and runner snapshots can be reused directly from the original run directory.

Start the project's Qwen3-8B server and set the profiled arm's environment variables as recorded. For each arm use a separate output directory. Example using an existing frozen schema directory and local server:

```bash
export SCHEMAFLEX_QWEN_EXECUTION=grounded-v1
export SCHEMAFLEX_RECEIPT_INDEX=discover
bash scripts/run.sh --benchmark tau2 --domain retail --method eca \
  --schema-root runs/schemagen/retail/failure-clusters-v1/discover/schemas \
  --split dev --seed 300 --max-steps 150 --base-url "$QWEN_URL" --out "$RESULTS"
```

For diagnostics, `cluster_failures.py <eval-dev> --out <csv>` uses only the 28 feedback tasks by default. After all candidates finish, `summarize.py <run-root> <report-dir>` validates and pairs the 57 tasks per arm, checks each proactive lookup against the authenticated profile and tool trace, and writes per-task results. It uses the benchmark's outcome reward as the success criterion. Matching a successful reference mutation requires an exact tool name and complete arguments, consuming each matching occurrence once. This auxiliary metric can miss equivalent solutions and ignores alternate ordering across calls.

For the first unmatched reference mutation, the focus diagnostic checks whether any recorded active order document contained its order ID. The preparation diagnostic checks selection of the corresponding proposal action on a turn with that order in focus. Both can be true even if no fully specified proposal was subsequently presented to the customer.
