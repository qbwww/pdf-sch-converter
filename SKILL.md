---
name: pdf-sch-converter
description: 在明确适用范围（单页矢量 PDF、嵌入文本层、正交布线、标准位号与符号、自带符号表覆盖）内把原理图全自动转换为嘉立创 EDA 可编辑工程，超出范围显式降级为校对清单或直接拒绝。唤醒说法：把这个PDF原理图转成嘉立创的原理图；PDF里的电路图能不能变成能编辑的嘉立创工程；我有一份旧图纸，帮我导入到嘉立创EDA；把这份datasheet里的参考电路转成.eprj3工程；识别这个PDF里的位号和网络，生成嘉立创原理图；PDF转立创原理图/转sch/转eprj3；Convert this PDF schematic into a JLCEDA (EasyEDA) schematic；Turn this PDF circuit diagram into an editable .eprj3 project；Extract components and nets from this PDF and build a JLCEDA schematic；Import this PDF schematic into 嘉立创EDA；PDF to EasyEDA schematic converter。不触发：PDF转Word/图片、纯文本摘要、PCB布局、ERC/仿真、KiCad工程、扫描件。
description_zh: 面向适用范围内单页矢量 PDF（含文本层）的全自动原理图转换：规则优先生成嘉立创 EDA 可编辑工程与回读校验报告，超出范围显式降级并输出人工校对清单，不伪装成功。
description_en: Fully automatic conversion of in-scope single-page vector PDF schematics with embedded text into editable JLCEDA (EasyEDA Pro) projects, with rule-first decisions, roundtrip verification and explicit degradation outside scope.
version: 0.1.0
author: 汪工（老汪）
allowed-tools: Bash Read Write Edit Glob
metadata:
  track: ai-agent
  topic: 嘉立创EDA AI生态热身赛
---

# PDF 原理图转嘉立创可编辑工程

本技能在明确定义的适用范围（单页矢量 PDF、嵌入文本层、正交布线、标准位号与符号、自带符号表覆盖）内，可将原理图全自动转换为嘉立创 EDA 可编辑工程，转换过程无需人工干预；对不满足范围的输入，会显式降级为校对清单或直接拒绝，不伪装成功，也不保证任意图纸 100% 还原。

## 触发条件

- 正向：用户给出 PDF 原理图并要求转成嘉立创 EDA 原理图、.eprj3 工程、.sch 工程或可编辑网表；要求识别 PDF 中的位号、网络并生成原理图；datasheet 参考电路转工程。
- 负向：扫描件或纯拍照 PDF、PDF 转 Word 或图片、纯文本摘要、PCB 布局、ERC 与仿真、KiCad 工程。负向输入直接说明不支持，不启动流水线。

## 环境前置

1. 先运行 probe_env.py 生成本机能力报告，确认专业版桌面客户端版本、CLI、Node 与官方校验器是否可用。
2. 客户端 V4.1.70 以下或浏览器版不支持 CLI；CLI 不可用时自动尝试直写后端，两者都不可用则进入 ir-only 兜底，此时可编辑工程验收项标 NOT PASS。
3. Python 3.9+ 为标准库路径；PyMuPDF 为推荐增强依赖，缺失时脚本使用内置受控解析并在 extractor 字段显式标注，不静默伪装。安装方式见 requirements.txt。

## 硬规则

1. 命令行与 API 签名一律运行时发现，禁止把 help/doc 输出写死成固定命令。
2. CLI 后端与直写 .eprj3 后端互斥；编辑器开着时禁止直写磁盘工程。
3. 引脚坐标只读官方几何接口，不自算；自带符号表只给通用符号，不编造料号或供应商编号。
4. 每个命令返回的顶层 ok 必须逐个检查，原始响应留证。
5. 低置信、范围外、冲突项必须进校对清单，不得静默定死。
6. 文件级硬失败（非矢量、无文本层、加密、损坏、多页）退出码 2，只写范围报告，禁止生成中间产物或工程。
7. 空校对清单只是全自动通过的必要条件之一，必须与范围内、回读通过、人工标注一致、无降级无模型兜底无重试合取才成立。
8. 所有脚本按自身位置解析路径，调用时工作目录任意；产物同输入同参数重跑字节一致。

## 决策模式

- auto-first（默认）：规则优先。位号与参数双正则命中、前缀与几何一致、符号落在自带表内时直接自动接受，不发起任何模型请求，llm_decisions.json 中 model_calls 为空数组；这是可复现与零幻觉的设计特性，不代表未接入模型。
- force-llm（用户可调用的一等诊断模式）：对同一批范围内样例强制走模型路径，产出模型判定与规则判定对比，只写 evidence/a5/，不写生产 design_ir.json，不计入全自动成功率。
- 生产兜底：超出范围的前缀与几何冲突案例在默认 auto-first 下自动转模型裁决，原始响应写 evidence/llm/，裁决结果带 llm 标记并进校对清单；模型不可用或响应不合规则转 candidate_only，绝不静默接受。

可复制命令（在技能根目录执行）：

```bash
python scripts/run_case.py --case case01_simple_rc --backend auto --decision-mode auto-first --out evidence/case01
python scripts/run_case.py --case case02b_prefix_conflict --backend auto --decision-mode auto-first --out evidence/case02b
python scripts/run_case.py --case case01_simple_rc --backend auto --decision-mode force-llm --models MODEL_A,MODEL_B --out evidence
```

示例中的 MODEL_A 与 MODEL_B 仅为命令行占位，需替换为厂商真实模型标识；证据里的模型名称与版本只取自 API 响应，无响应时留空。force-llm 证据固定落在 evidence/a5/ 一层目录下。

模型凭证从环境变量读取（LLM_API_KEY 或 OPENAI_API_KEY），接口地址与模型名可用 LLM_BASE_URL 与 LLM_MODEL 覆盖；脚本内不保存任何密钥。未配置凭证时脚本显式记录失败原因，不生成模型判定。

## 工作流程

1. 探测环境：probe_env.py 输出 env.json 与可用后端列表。
2. 文件级快速判定：scope_check.py --stage file 检查页数、矢量、文本层、加密与损坏，硬失败立即停止。
3. 提取与归一：pdf_extract.py 产出 raw.json；geometry_normalize.py 产出 geometry.json。
4. 完整范围判定：scope_check.py --stage all 逐条判定 13 项，产出 scope_report.json。
5. 符号解析与网络：symbol_resolve.py 产出 symbol_refs.json；net_build.py 产出 netlist_candidate.json。
6. 决策与装配：llm_io.py 产出 llm_decisions.json；ir_build.py 产出 design_ir.json。
7. 写入与校验：write_backend.py 产出工程目录与 backend_report.json；verify_roundtrip.py 产出 verify_report.json；review_sheet.py 产出 review.md 与 review.json。
8. 复现汇总：run_case.py 逐案例执行并在 --collect 模式汇总 evidence/summary.json 与全自动成功率。

## 中间产物

raw.json → geometry.json → scope_report.json → symbol_refs.json / netlist_candidate.json / llm_decisions.json → design_ir.json → 工程目录 → verify_report.json → review.md。design_ir.json 是写入后端的唯一输入面，后端不回读 PDF、不读模型原始文本。

## 输出规范

- 输出目录由 --out 显式指定，默认位于技能目录 out/ 下对应案例名。
- evidence/ 保存命令、退出码、模型名称与版本、原始响应与预期结果；force-llm 证据单独放 evidence/a5/。
- review.md 必出；无待确认项时首行为固定文案“本次无待确认项（适用范围全自动）”。

## 降级与失败

- 硬失败退出码 2：非矢量、无文本层、加密、损坏、多页；只写范围报告。
- 软降级退出码 0：正则未命中、前缀与几何冲突、符号表外、歧义网络；产出尽力而为工程，校对清单非空，degraded 为 true。
- 后端降级：指定后端不可用退出码 3；auto 模式按 cli-source、eprj3-direct、standard-json、ir-only 顺序切换并标 degraded；ir-only 的 b2_pass 为 false。
- 模型调用失败转 candidate_only 进校对清单，不静默接受；全部失败项不得进入“全自动通过”栏。

## 按需加载

- 进入提取阶段读 references/pdf-extract-scope.md（13 项判定原文与坐标约定）。
- 进入模型兜底阶段读 references/symbol-prompts.md。
- 进入装配与回读阶段读 references/ir-schema.md。
- 进入符号解析阶段读 references/library-mapping.md。
- 进入写入阶段读 references/write-backends.md。
- 打包与提交阶段读 references/competition-submit.md。

## 注意事项

- 库检索接口为 BETA，默认不使用；仅用户显式指定料号或封装时才查询，查不到返回空列表。
- 客户端版本漂移会导致命令变化，每次运行先探测；不要凭记忆写死命令。
- 适用范围判定只证明输入可确定处理，不等于图纸语义一定正确；人工标注 golden 本身也需复核。
- 参赛只报 AI Agent 赛道，话题标签为嘉立创EDA AI生态热身赛；3 个范围内案例与 1 个范围外案例的证据分开保存。
