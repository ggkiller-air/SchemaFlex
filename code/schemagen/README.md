# SchemaGen

按领域开展的生成实验从 [Retail 直接生成与后续对照](domains/README.md) 开始。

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

[历史 Telecom 与 ALFWorld 生成实验](../../docs/history/schemagen.md)
