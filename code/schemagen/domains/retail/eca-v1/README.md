# Retail ECA 生成与评测

①和②在完整 Retail 开发集上均为 3/57，满分题完全重合。[配对结果与轨迹分析](results.md) · [逐题记录](paired-dev.csv)

两组均使用领域政策、公开工具签名及说明、数据模型。①使用共用的 ECA 格式。②额外要求从材料推导业务动作的各条合法前提、获取证据的来源及证据的适用范围。两个提示均调用同一个生成模型一次。生成产物在评测前冻结。[共用格式](../../../eca-format.md) · [结构化生成附加指令](../../../eca-structured.md)

运行时从真实客户消息或工具返回开始，经模型提出事实更新、执行器检查来源和原文片段、计算合法动作，再由客服模型选择其中一个。条件以声明的已知值判断，finish 完成当前请求并回复客户，整场对话由上游协议终止。正式配对使用按当前合法动作生成的 JSON Schema 约束解码。对话动作必须附上给客户的文字，工具动作必须填入尚未绑定的必选参数。绑定参数由执行器填入。若没有规则可用或模型输出仍无法派发，执行器发送通用澄清问题，并在状态日志中区分两类回退。保留最近八条交互摘要，单个事件最多向模型呈现一万字符。短引文校验确保证据来自当前事件，语义解释由客服模型负责。

在仓库根目录设置 SCHEMAGEN_BASE_URL 和 SCHEMAGEN_API_KEY 后，可在新目录重新采样。评测命令读取本地模型服务和客户模拟器的项目环境变量。冻结的版本可以脱离生成服务进行评测。

```bash
.venvs/tau2/bin/python code/schemagen/direct.py retail --method eca-direct \
  --model deepseek-v4-pro --out runs/retail-eca-direct-new
.venvs/tau2/bin/python code/schemagen/direct.py retail --method eca-structured \
  --model deepseek-v4-pro --out runs/retail-eca-structured-new
bash scripts/run.sh --benchmark tau2 --domain retail --method eca --split dev \
  --schema-root code/schemagen/domains/retail/eca-v1/eca-direct --seed 300 --max-steps 150 \
  --out runs/retail-eca-direct-replay
```

最后一条命令评测仓库中已冻结的①。把 schema 目录换为同级的 `eca-structured`，并使用独立的输出目录，即可用相同配置评测②。
