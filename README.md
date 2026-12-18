# pdf-sch-converter

#嘉立创EDA AI生态热身赛

**将矢量 PDF 原理图转换为嘉立创 EDA 可编辑工程（.eprj3/.sch）的 WorkBuddy Agent Skill。**

- 赛道：AI Agent 赛道
- 项目起始：2026-12-15
- 当前版本：0.5.0（见 CHANGELOG.md）

---

## 1. 项目目标

### 1.1 场景与痛点

硬件工程师复用历史图纸、芯片 datasheet 参考电路或第三方资料时，常拿到 PDF 原理图，只能对着图片手工重画进嘉立创 EDA，位号、连线、网络逐个核对，耗时且易引入连接错误。本项目面向原理图数字化与复用环节，解决 PDF 原理图无法直接变成可编辑工程、手工重建效率低且易出错的痛点。

### 1.2 核心功能

开发 WorkBuddy Agent Skill「pdf-sch-converter」，在明确定义的适用范围内将 1 至 16 页矢量 PDF 原理图自动转换为嘉立创 EDA 可编辑多页工程（每个 PDF 页对应一个原理图图页），输出位号、连线与网络均可编辑的原理图。脚本逐页提取文本与图形信息，自动识别位号、元件类别与网络连通并生成工程，布局按 PDF 页面坐标对齐嘉立创原理图（A4 图框 1170×825、y 向上，整页等比居中映射并翻转 Y；库符号按包围盒居中，重叠时最小网格避让）；符号绑定按三级降级：值+封装唯一命中系统库 → 未命中时仅按封装匹配系统库并把元件值填为原理图值 → 两者都无匹配则在工程库复制带脚数校验的通用符号自绘补位（只放符号本体、不布线、逐项进校对清单）。对密集 A3 小字号图纸只提取元件清单（位号/值/封装）并把引脚与网络标为未解析进校对清单，不伪造连接；对同页重复位号只保留首个并列入校对清单；对不满足条件的输入明确提示并要求人工确认，不伪装成功。

### 1.3 EDA 接入

以嘉立创 EDA 专业版桌面客户端（4.1.118 及以上）的 CLI 与 Source API 为写入通道：独立 headless 会话内建工程、落位元件（系统库检索三级绑定；自绘绑定用 lib_Symbol.copy 从真实系统通用符号按脚数校验复制进工程库再 lib_Device.create 建设备，libraryUuid 用工程 uuid 落位）、按网标法布线（自绘占位符号不布线）、等待落盘与文档一致屏障，再由工程自身导出的 Protel2 网表独立回读校验（diffs 额外列出 component_unplaced、pin_geometry_unresolved）。客户端不可用或版本不足时，按能力条件显式降级为可导入的标准原理图文本或 IR 导出（这两类后端不回读自己写出的文件，b2_pass 恒为 false）。

### 1.4 预期交付与验证

交付可安装的 Skill 包、中文 README 与验收表、至少 3 个可运行测试案例（RC、LED 串联、IC 去耦）、范围外案例与损坏 PDF 负向案例、可复现模型运行记录与演示视频。验证采用自建受控矢量 PDF 样例：位号与网络标签与人工标注一致；在真机上由嘉立创 EDA 专业版导出网表并回读核对网络连通。

---

## 2. 适用边界

- 支持 1 至 16 页矢量 PDF（每页文字可选中），每页对应工程内一个原理图页并带独立向导；不支持扫描件、拍照件、超过 16 页、无文本层页、层次电路、总线与跨页连接。
- 密集页（中位字号缩放系数 < 0.75，典型为 A3 横向 4–5pt 小字号 CAD 导出）不做引脚与网络猜测，只提取元件清单并标 unresolved_dense，密集页相关项进校对清单；已唯一绑定到系统库的元件按页放入工程，其余列 unplaceable，工程标 degraded=true 且 b2_pass=false。
- 适用范围内自动完成转换；范围外输出校对清单或明确拒绝，不静默产出错误结果。
- 不保证任意 PDF 100% 还原；不保证任意图纸都能自动绑定到系统库器件（绑定不唯一即进校对清单）。

---

## 3. 验收表

### 3.1 赛事硬指标 A1–A9

| 编号 | 项目 | 当前状态 |
|---|---|---|
| A1 | 赛事期间新建 GitHub 公开仓库，中文 README | 已完成（2026-12-15） |
| A2 | 真实连续 commit/PR，非一次性灌入 | 进行中 |
| A3 | 中文 README + 目标验收表 | 已完成初版，随实现更新（2026-12-15 更新到 0.2.0） |
| A4 | 至少 3 个可运行测试案例（安装步骤 + 运行命令 + 预期结果） | 已完成：case01 至 case03 与 2 个负向案例，命令与预期见 §5 |
| A5 | 可复现模型运行记录（模型名 + 版本 + 样例 + 预期 + 命令） | 待补：未提供模型凭证，evidence/a5 只有占位运行记录，未产生真实模型判定 |
| A6 | 演示视频 | 待录制 |
| A7 | README 与视频话题 `#嘉立创EDA AI生态热身赛` | README 已带，视频待录制 |
| A8 | 仅报一个项目、一个赛道 | 已完成（AI Agent 赛道） |
| A9 | 报名前安装专业版并跑通官方练习提示词（555 呼吸灯 + Type-C 充电） | 待本机实测回填 |

### 3.2 技能验收 B1–B11

| 编号 | 项目 | Pass 判定 | 当前状态 |
|---|---|---|---|
| B1 | 唤起准确性 | 典型中英文说法可正确唤起，负向示例不误触发 | 文案已定稿（唤醒说法与负向列表未变），待评测 |
| B2 | 端到端转换 | 受控样例产出嘉立创可打开、可编辑的工程；须本机实测回填 | 部分通过：case01 真机实测通过（客户端 4.1.128，evidence/case01_live，b2_pass=true）；case02、case03 在 0.5.0 中全部元件已落位（系统库唯一绑定 + 项目库自绘 2 项/例），但自绘占位符不布线、回读 pin_unmapped 如实不通过（b2_pass=false，NOT PASS） |
| B3 | 位号/网络/符号保真 | 受控样例位号与网络与人工标注一致，符号类别准确率达标 | 通过：4 个夹具离线回归 golden 100%（evidence/summary.json，符号准确率 8/8） |
| B4 | 回读校验 | 生成工程可回读核对位号数与连通关系并输出报告 | 通过：case01 真机 Protel2 网表回读 verify_report.json pass=true、diffs=[] |
| B5 | 校对清单 | 不确定项逐项说明原因 | 通过：case02b 与真机降级样例均有逐项原因（library_ambiguous / footprint_match / custom_symbol / pin_unmapped / component_unplaced / backend_unverifiable） |
| B6 | 可复现性 | 评测者按命令与样例得到一致结果 | 通过：selftest 连跑两次整个输出目录逐字节一致（78 个文件全部同 sha256）；夹具离线回归固定 standard-json 并显式 `--offline`（LCEDA_PRO_CLI 指向不存在路径），全程不打开客户端会话，结果与本机是否安装客户端无关 |
| B7 | 诚实边界声明 | README 明示适用范围、降级行为与不保证 100% 还原 | 已完成 |
| B8 | 自动转换可验证 | 适用范围内样例零人工产出工程 | 部分通过：case01 真机 full_auto_pass=true（零人工、零模型、零重试）；case02、case03 全部元件已自动落位但含工程库自绘占位符号，degraded=true、full_auto_pass=false |
| B9 | 适用范围可检验 | 提供检查工具，损坏 PDF 明确报错且不产出假工程 | 通过：损坏 PDF 退出码 2，只写范围报告，不写 raw/geometry/design_ir |
| B10 | 降级透明性 | 范围外样例明确标注校对状态，不把降级伪装成通过 | 通过：case02b 与后端降级样例 degraded=true、full_auto_pass=false |
| B11 | 模型接入与可复现性 | 至少一家厂商的模型接入并留下可复现运行记录 | 待补：未提供模型凭证，未生成真实模型判定；force-llm 诊断模式已实现并可运行占位记录 |

### 3.3 退出码口径

| 退出码 | 含义 | 触发位置 |
|---|---|---|
| 0 | 成功（含软降级：校对清单非空、degraded=true） | 全部脚本 |
| 2 | 输入或文件级硬失败（非矢量、任一页无文本层、加密、损坏、页数超过 16 页），只写范围报告 | scope_check / run_case |
| 3 | 指定后端不可用（无 CLI、版本低于 4.1.118、命令缺失、符号绑定未解）；auto 链换下一个后端 | write_backend / symbol_resolve --mode api |
| 4 | 外部接口失败（CLI 信封 ok:false 或超时）；auto 链换下一个后端 | write_backend / symbol_resolve --mode api |
| 5 | design_ir 违反字段约定或出现非 BackendError 的程序异常；立即终止 auto 链并停止流水线 | ir_build / write_backend / run_case |

b2_pass 的唯一权威是 verify_report.json：b2_pass = write_ok and verifiable and pass。backend_report.json 的 b2_pass 恒为 null 并带 b2_pass_authority 字段；standard-json 与 ir-only 的 verifiable 恒为 false，diffs 记 backend_unverifiable。

---

## 4. 测试案例

| 案例 | 输入特征 | 预期结果 | 状态 |
|---|---|---|---|
| case01_simple_rc | 受控矢量 PDF，RC 简单电路（R1 10k、C1 100n） | 真机可编辑工程，位号与网络一致，回读通过 | 真机通过（evidence/case01_live） |
| case02_led_series | 受控矢量 PDF，LED 串联（R1 330R、LED1、C1 100n） | 离线 golden 一致；真机 330R 候选不唯一、LED1 无值，0.5.0 按项目库自绘 2P 占位符号落位全部 3 元件（自绘不布线），C1 系统库绑定并布线，回读 pin_unmapped 如实不通过、进校对清单 | 离线通过，真机落位 3/3、降级（b2_pass=false） |
| case03_ic_decouple | 受控矢量 PDF，IC 去耦（U1 8 脚、C1 100n、C2 10u） | 离线 golden 一致；真机 U1 无型号、C2 无唯一候选，0.5.0 按项目库自绘 SOP-8/2P 占位符号落位全部 3 元件（自绘不布线），C1 系统库绑定并布线，回读 pin_unmapped 如实不通过、进校对清单 | 离线通过，真机落位 3/3、降级（b2_pass=false） |
| case02b_prefix_conflict | 前缀与几何类别冲突 | 范围内判定失败（C2），软降级，校对清单非空 | 通过（evidence/case02b_prefix_conflict） |
| 负向案例 bad_malformed.pdf | 损坏 PDF | 退出码 2，只写范围报告，不生成工程 | 通过（evidence/bad_scope.json） |
| D133CBS-RiscV-KunLun-Pi-原理图.pdf | 真实 7 页 A3 横向、/Rotate 90、密集小字号 CAD 导出（4.4/4.6pt） | 7 页对应 7 个原理图页，元件清单 153 项；0.5.0 三级绑定全部解决：系统库唯一命中 35、仅封装匹配 54（共 89 系统库绑定，值取自原理图），其余 64 项用工程库自绘 6 个通用符号补位（RESISTOR/CAPACITOR/INDUCTOR/DIODE 2P、IC 8P、CONNECTOR 2P，均按实际种子引脚数校验）；落位 145（8 项同页重复位号 duplicate_designator_on_page 只保留首项并进校对清单）、place errors=0；format validate 7/7 通过；回读 diffs=9（8 component_unplaced + 1 pin_geometry_unresolved）b2_pass=false，校对清单 176 项逐项可查 | 真机通过落位与格式校验、按规则降级（输出目录 `../../tmp/d133_v050c_out`，工程 `Documents/LCEDA-Pro/projects/pdf-sch-d133v050c`） |

---

## 5. 复现方式

安装：Python 3.9+ 标准库即可；可选 `python -m pip install pymupdf>=1.23` 作为推荐增强（缺失时脚本自动使用内置受控解析并在 extractor 字段标注）。真机写入另需本机安装嘉立创 EDA 专业版桌面客户端 4.1.118 及以上（CLI 可执行文件由 probe_env.py 在 PATH / 安装目录发现，也可用环境变量 LCEDA_PRO_CLI 指定）。

以下命令均在技能根目录执行，产物一律写入显式 --out，不污染技能目录：

```bash
# 自测：单元断言 + 幂等（同输入两次字节一致）+ 坏 PDF 退出码 2
python scripts/selftest.py --out "$TMPDIR/pdf-sch-selftest"
# 夹具离线回归：4 个夹具走 standard-json 后端（子进程强制 --offline，不拉起客户端），golden 位号/网络/符号必须一致
python scripts/selftest.py --fixtures --out "$TMPDIR/pdf-sch-selftest"
# 单独跑一个离线夹具（--offline 把 LCEDA_PRO_CLI 指向不存在路径，跳过库绑定步骤）
python scripts/run_case.py --case case01_simple_rc --backend standard-json --offline --out "$TMPDIR/case01_offline"
# 真机端到端：case01 走 cli-source 后端（建工程 → 落位 → 布线 → 回读校验）
python scripts/run_case.py --case case01_simple_rc --backend cli-source --out evidence/case01_live --run-id run001
# 范围外案例：前缀与几何冲突，软降级 + 校对清单
python scripts/run_case.py --case case02b_prefix_conflict --backend standard-json --out evidence/case02b_prefix_conflict
# 汇总：3 个范围内案例的全自动成功率与符号准确率
python scripts/run_case.py --collect --out evidence
```

预期结果：selftest 退出码 0 且 report.json 的 errors 为空；case01 真机运行 summary.json 中 full_auto_pass=true、verify_report.json 中 pass=true、b2_pass=true、diffs=[]、review.md 首行为“本次无待确认项（适用范围全自动）”；case02b 的 scope_failed_ids 含 C2、degraded=true、full_auto_pass=false。

证据目录：evidence/case01_live（真机完整链路）、evidence/case01_simple_rc 至 case03_ic_decouple（离线）、evidence/case02b_prefix_conflict（范围外）、evidence/bad_scope.json（损坏 PDF）、evidence/a5（force-llm 占位记录，未产生真实模型判定）、evidence/real_client_probe（真机探测与已知限制）。

`scripts/run_case.py --collect` 的主证据选取规则：同一案例同时存在真机目录 `<case>_live`（或短名 `<caseNN>_live`）与离线目录 `<case>` 时，取真机目录作为该案例的主证据；选取只看目录名（真机 > 离线 > 其它），不按通过与否筛选。

#嘉立创EDA AI生态热身赛
