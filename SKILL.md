---
name: pdf-sch-converter
description: 在本机具备嘉立创 EDA 专业版客户端 CLI（4.1.118 及以上、提供 open/invoke/session 命令与 Source API 写链路）时，把适用范围内（1 至 16 页矢量 PDF、每页嵌入文本层、正交布线、标准位号与符号）的原理图全自动转换为可编辑多页工程；按 PDF 页面坐标对齐原理图布局（翻转 Y 轴、按图框比例映射、库符号包围盒居中与重叠避让）；符号绑定按「值+封装唯一命中 → 仅封装匹配（值取自原理图）→ 项目库复制通用符号自绘并标校对」三级降级；密集小字号图纸按页提取元件清单、不伪造引脚与网络并进校对清单；CLI 不可用或版本不足时按能力条件降级为可导入文本或 IR 导出，超出范围显式降级为校对清单或直接拒绝。唤醒说法：把这个PDF原理图转成嘉立创的原理图；PDF里的电路图能不能变成能编辑的嘉立创工程；我有一份旧图纸，帮我导入到嘉立创EDA；把这份datasheet里的参考电路转成.eprj3工程；识别这个PDF里的位号和网络，生成嘉立创原理图；PDF转立创原理图/转sch/转eprj3；多页PDF原理图转换；Convert this PDF schematic into a JLCEDA (EasyEDA) schematic；Turn this PDF circuit diagram into an editable .eprj3 project；Extract components and nets from this PDF and build a JLCEDA schematic；Import this PDF schematic into 嘉立创EDA；PDF to EasyEDA schematic converter。不触发：PDF转Word/图片、纯文本摘要、PCB布局、ERC/仿真、KiCad工程、扫描件。
description_zh: 面向适用范围内多页矢量 PDF（每页含文本层）的全自动原理图转换：规则优先，本机客户端 CLI 可用时经 Source API 按页写入同一工程的可编辑多页原理图并独立回读校验，按 PDF 页面坐标对齐原理图布局（Y 轴翻转、图框比例映射、库符号包围盒居中与重叠避让）；符号绑定三级降级（值+封装唯一命中 → 仅封装匹配且值取自原理图 → 项目库复制通用符号自绘），密集页诚实降级为元件清单与校对项，CLI 不可用时显式降级为可导入文本或 IR 导出，超出范围输出人工校对清单，不伪装成功。
description_en: Fully automatic conversion of in-scope multi-page (1-16 pages) vector PDF schematics with embedded text on every page into editable JLCEDA (EasyEDA Pro) projects through the desktop client CLI Source API when available (one schematic page per PDF page), with rule-first decisions, layout aligned to the PDF page coordinates (flipped Y, page-fit onto the sheet frame, symbol bounding-box centring and overlap avoidance), three-tier library binding (unique value+footprint match, then footprint-only match with the schematic value, then a self-drawn project-library generic symbol copied from a real pin-count-verified seed and flagged for review), dense-page truthful degradation to component inventory plus review items, independent netlist readback verification, and explicit capability-conditional degradation to importable text or IR export.
version: 0.5.0
author: 汪工（老汪）
allowed-tools: Bash Read Write Edit Glob
metadata:
  track: ai-agent
  topic: 嘉立创EDA AI生态热身赛
---

# PDF 原理图转嘉立创可编辑工程

本技能在明确定义的适用范围（1 至 16 页矢量 PDF、每页嵌入文本层、正交布线、标准位号与符号）内，可将原理图全自动转换为嘉立创 EDA 可编辑多页工程（每个 PDF 页对应工程内一个原理图图页）；能否生成可编辑工程取决于本机能力：客户端 CLI 可用且版本不低于 4.1.118 时走 Source API 写入链路，否则按能力条件显式降级为可导入文本或 IR 导出。密集 A3 小字号页（中位字号缩放系数低于 0.75）只提取元件清单（位号、值、封装、类别），引脚几何与网络不靠猜测伪造，标 unresolved_dense 并进校对清单；对不满足范围的输入，会显式降级为校对清单或直接拒绝，不伪装成功，也不保证任意图纸 100% 还原。

## 触发条件

- 正向：用户给出 PDF 原理图并要求转成嘉立创 EDA 原理图、.eprj3 工程、.sch 工程或可编辑网表；要求识别 PDF 中的位号、网络并生成原理图；datasheet 参考电路转工程。
- 负向：扫描件或纯拍照 PDF、PDF 转 Word 或图片、纯文本摘要、PCB 布局、ERC 与仿真、KiCad 工程。负向输入直接说明不支持，不启动流水线。

## 环境前置

1. 先运行 probe_env.py 生成本机能力报告 env.json（schema 1.1）：只记录 cli_command 基名、cli_source 分类、client_version、cli_commands 命令清单与能力位，不记录任何绝对路径。
2. 客户端低于 4.1.118 或不提供 open/invoke/session 命令时，cli-source 后端 preflight 失败（退出码 3），auto 链自动尝试 standard-json、ir-only，此时可编辑工程验收项 B2 标 NOT PASS。
3. Python 3.9+ 为标准库路径；PyMuPDF 为推荐增强依赖（多页、旋转页与真实 CAD 导出 PDF 必须安装，缺失时内置受控解析只适用于单页简单矢量 PDF，在 extractor 字段显式标注，不静默伪装）。安装方式见 requirements.txt。

## 硬规则

1. CLI 命令与选项来自 `--help` 解析（probe_env.py 每次运行现场解析版本横幅与 Commands 块），禁止把 help 输出写死成固定命令；Source API 方法存在性在调用前用 `typeof` 探针逐项检查，缺失按不可用归类（退出码 3），方法签名以 4.1.128 实测固化于 references/write-backends.md（版本边界见该文件）。
2. 所有 CLI 会话只经 cli_bridge.py 打开：`open --headless true` → `invoke --session --code-file --timeout` → `session close --session --destroy`；try/finally 保证关闭且销毁自己开的会话，绝不触碰用户已开的会话。
3. 引脚坐标只读官方几何接口（落位后读 sch_SourcePin.getGeometry，库符号读 lib_Symbol.getGeometry），不自算、不按左右位置猜极性；布局坐标来自 PDF 页面坐标与图框比例（Y 轴翻转、原点图框左下、y 向上），符号包围盒取自 lib_Symbol.getGeometry.fullBBox 仅用于居中与避让，不用于推断引脚号或极性；符号绑定三级降级：① 值+封装确定性过滤后唯一命中才绑定系统库器件（多候选但符号唯一按 supplierId 最小）；② 未命中或被判歧义时用封装（footprintName）与原理图 package 匹配系统库同类器件，确定性择优并把 Value 填为原理图值；③ 两者皆无匹配时在项目库复制真实系统通用符号（校验实际引脚数=要求值）并建设备自绘补位，仍进校对清单并标 degraded；绝不编造料号或供应商编号，项目库自绘符号的 library_uuid 仅在写入时解析为工程 uuid。
4. 每个 CLI 信封的顶层 ok 必须逐个检查，原始响应摘要与代码留证；证据文件只写摘要与相对文件名，不写盘符、安装路径或 URL。
5. 低置信、范围外、冲突项必须进校对清单，不得静默定死；符号 pin_map 解不出属高危项。
6. 文件级硬失败（非矢量、任一页无文本层、加密、损坏、页数超过 16 页）退出码 2，只写范围报告，禁止生成中间产物或工程。
7. 空校对清单只是全自动通过的必要条件之一，必须与范围内、回读通过、人工标注一致、无降级无模型兜底无重试合取才成立。
8. 所有脚本按自身位置解析路径，调用时工作目录任意；产物同输入同参数重跑字节一致（selftest 连跑两次整个输出目录逐字节一致；夹具回归固定 standard-json 并显式 `--offline`，把 LCEDA_PRO_CLI 指向不存在路径，全程不打开客户端会话）。
9. design_ir.json 违反字段约定、或出现未归类的程序异常，一律退出码 5 立即终止自动链，不降级、不换后端。

## 决策模式

- auto-first（默认）：规则优先。位号与参数双正则命中、前缀与几何一致、符号落在符号表内时直接自动接受，不发起任何模型请求，llm_decisions.json 中 model_calls 为空数组；这是可复现与零幻觉的设计特性，不代表未接入模型。
- force-llm（用户可调用的一等诊断模式）：对同一批范围内样例强制走模型路径，产出模型判定与规则判定对比，只写 evidence/a5/，不写生产 design_ir.json，不计入全自动成功率。
- 生产兜底：超出范围的前缀与几何冲突案例在默认 auto-first 下自动转模型裁决，原始响应写 evidence/llm/，裁决结果带 llm 标记并进校对清单；模型不可用或响应不合规则转 candidate_only，绝不静默接受。

可复制命令（在技能根目录执行）：

```bash
python scripts/run_case.py --case case01_simple_rc --backend auto --decision-mode auto-first --out evidence/case01
python scripts/run_case.py --case case01_simple_rc --backend cli-source --out evidence/case01_live
python scripts/run_case.py --case case02b_prefix_conflict --backend auto --decision-mode auto-first --out evidence/case02b
python scripts/run_case.py --case case01_simple_rc --backend auto --decision-mode force-llm --models MODEL_A,MODEL_B --out evidence
```

示例中的 MODEL_A 与 MODEL_B 仅为命令行占位，需替换为厂商真实模型标识；证据里的模型名称与版本只取自 API 响应，无响应时留空。force-llm 证据固定落在 evidence/a5/ 一层目录下。

模型凭证从环境变量读取（LLM_API_KEY 或 OPENAI_API_KEY），接口地址与模型名可用 LLM_BASE_URL 与 LLM_MODEL 覆盖；脚本内不保存任何密钥。未配置凭证时脚本显式记录失败原因，不生成模型判定。

## 工作流程

1. 探测环境：probe_env.py 输出 env.json（cli / cli_command / cli_source / client_version / cli_commands / capabilities）。
2. 文件级快速判定：scope_check.py --stage file 检查页数、矢量、文本层、加密与损坏，硬失败立即停止。
3. 提取与归一：pdf_extract.py 产出 raw.json；geometry_normalize.py 产出 geometry.json。
4. 完整范围判定：scope_check.py --stage all 逐条判定 13 项（D1 只看 CLI 是否可用），产出 scope_report.json。
5. 符号解析与网络：symbol_resolve.py --mode table 先产出符号表结果 symbol_refs.json；env.cli 为真时再以 --mode api 经 CLI 检索系统库做三级绑定与 pin_map：值+封装唯一命中 → 仅封装匹配（值取自原理图）→ 项目库复制通用符号自绘（custom_symbol，供写入阶段创建并落位，逐项进校对清单），退出码 0（全部系统库唯一命中）/3（有自绘或未解项，继续降级写入）/4（接口失败）都不中断流水线；net_build.py 产出 netlist_candidate.json。
6. 决策与装配：llm_io.py 产出 llm_decisions.json；ir_build.py 产出 design_ir.json 并在末尾校验 IR 字段约定。
7. 写入与校验：write_backend.py 按 cli-source → standard-json → ir-only 顺序写工程并产出 backend_report.json（只写 write_ok，b2_pass 恒为 null）；cli-source 在同一工程内按 PDF 页数创建对应原理图页，布局按 PDF 页面坐标与 A4 图框（1170×825、y 向上）映射对齐，按元件页归属落位（包围盒居中、重叠最小网格避让）/取引脚/布线，并逐页激活导出 Protel2 网表合并回读；verify_roundtrip.py 产出 verify_report.json（b2_pass 唯一权威）；review_sheet.py 产出 review.md 与 review.json。密集页允许部分写入（已绑定元件落位、其余列为 unplaceable 与校对项），write_ok 为真但 degraded 与 b2_pass=false 如实标注。
8. 复现汇总：run_case.py 逐案例执行并在 --collect 模式汇总 summary.json 与全自动成功率。

## 中间产物

raw.json → geometry.json → scope_report.json → symbol_refs.json / netlist_candidate.json / llm_decisions.json → design_ir.json → 工程目录（<out>/<run_id>_cli/ 等）→ verify_report.json → review.md。design_ir.json 是写入后端的唯一输入面，后端不回读 PDF、不读模型原始文本。

## 输出规范

- 输出目录由 --out 显式指定；证据与报告内的相对路径一律以 --out 为基准（backend_report.relative_to = "out_dir"）。
- 证据只记录摘要：脱敏后的命令、退出码、信封摘要、模型名称与版本、预期与实测结果；force-llm 证据单独放 evidence/a5/。
- cli-source 的独立回读来自工程自身导出的 Protel2 网表，按页激活后逐页导出并合并落盘为 <out>/<run_id>_cli/netlist_protel2.txt（脱敏后保存并附 sha256）。
- review.md 必出；无待确认项时首行为固定文案“本次无待确认项（适用范围全自动）”。

## 降级与失败

- 硬失败退出码 2：非矢量、任一页无文本层、加密、损坏、页数超过 16 页；只写范围报告。
- 软降级退出码 0：正则未命中、前缀与几何冲突、符号表外、歧义网络、密集页（pins 未解析，仅元件清单）与多页未全自动项；产出尽力而为工程，校对清单非空，degraded 为 true。
- 后端降级退出码 3：指定后端不可用（无 CLI、版本不足、命令缺失、符号绑定未解）时写 backend_report 并把 skipped 记入校对清单；auto 模式按 cli-source、standard-json、ir-only 顺序切换并标 degraded；每个 skipped 项带 code 与 kind。
- 接口失败退出码 4：CLI 信封 ok:false 或调用超时；auto 链继续尝试下一个后端。
- 约定违规与程序错误退出码 5：design_ir 违反字段约定或出现非 BackendError 异常，立即终止 auto 链并停止流水线。
- b2_pass 只在 verify_report.json 中给出：b2_pass = write_ok and verifiable and pass；standard-json 与 ir-only 一律 verifiable 为 false，diffs 记 backend_unverifiable，不回读自己写出的文件来自证。
- 模型调用失败转 candidate_only 进校对清单，不静默接受；全部失败项不得进入“全自动通过”栏。

## 按需加载

- 进入提取阶段读 references/pdf-extract-scope.md（13 项判定原文与坐标约定）。
- 进入模型兜底阶段读 references/symbol-prompts.md。
- 进入装配与回读阶段读 references/ir-schema.md。
- 进入符号解析阶段读 references/library-mapping.md。
- 进入写入阶段读 references/write-backends.md。
- 打包与提交阶段读 references/competition-submit.md。

## 注意事项

- 系统库检索（lib_Device.search）是绑定料号的唯一来源，只在 CLI 可用时使用；先按「值+封装」唯一过滤，未命中或被判歧义时按封装匹配同类器件（值仍取自原理图，引脚映射来自真实库符号），两者皆无则用项目库复制的通用符号自绘补位并逐项进校对清单；供应商编号只取自真实响应，绝不猜料号或编造 supplierId。
- 客户端版本漂移会导致命令变化，每次运行先探测；不要凭记忆写死命令。Source API 方法存在性用 `typeof` 探针，签名基线为 4.1.128 实测（见 references/write-backends.md）。
- 适用范围判定只证明输入可确定处理，不等于图纸语义一定正确；人工标注 golden 本身也需复核。
- 参赛只报 AI Agent 赛道，话题标签为嘉立创EDA AI生态热身赛；3 个范围内案例与 1 个范围外案例的证据分开保存。
