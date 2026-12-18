# 中间数据格式与校对清单

design_ir.json 是写入后端的唯一输入面。后端只消费这个文件，不回读 PDF，不读模型原始文本。字段缺失、置信度来源不明或从属关系矛盾时，装配脚本与写入入口各校验一次（_common.validate_ir），违规一律退出码 5 并立即终止自动链，不生成看似成功的工程。

## 坐标形状

IR 层单点坐标统一为对象 `{"x": number, "y": number}`（components、pins、netlabels 三处一致）；多点折线 wires[].points 与 geometry.json 层保持 `[x, y]` 数组。转换只在 ir_build 做一次，后端禁止双形状兼容：收到数组形状即判字段约定违规。

## design_ir 字段

```json
{
  "schema_version": "1.1",
  "run_id": "case01-run001",
  "source": {"file": "schematic.pdf", "pages": 1, "page_sizes": [{"page": 1, "width": 600.0, "height": 400.0}], "extractor": "pymupdf-2.2"},
  "units": {"kind": "sch", "per_unit": "10mil", "scale": 1.0},
  "scope_result": {
    "scope_version": "v0.3-13",
    "scope_in": true,
    "mode": "full_auto",
    "failed_ids": [],
    "checks_ref": "scope_report.json"
  },
  "components": [{
    "id": "c1",
    "page": 1,
    "designator": "R1",
    "value": "10k",
    "package": "0603",
    "pin_geometry": "",
    "symbol_class": "resistor",
    "confidence": 1.0,
    "confidence_source": "rule",
    "rule_id": "A2+C2",
    "needs_review": false,
    "decision": "auto",
    "symbol_ref": {"table_version": "1.1", "symbol_key": "SCH_RESISTOR_2PIN", "pin_count": 2, "pin_numbering_rule": "standard_horizontal"},
    "library_binding": {"library_uuid": "0819f05c4eef4c71ace90d822a990e87", "device_name": "HoAR0603-1/10W-10KR-0.1%-TCR25", "symbol_uuid": "6263454ff6d242378fb52c1a537b6c0c", "supplier_id": "C5123581", "footprint": "R0603", "keyword": "10k 0603 1%", "selection_basis": "single_winner", "candidates_count": 1},
    "symbol_bbox": {"x1": -10.0, "y1": -4.0, "x2": 10.0, "y2": 4.0},
    "pin_map": {"map": {"1": "1", "2": "2"}, "basis": "number", "unresolved": []},
    "library_candidates": [],
    "chosen_candidate": null,
    "supplier_id": "C5123581",
    "position": {"x": 300, "y": 200},
    "rotation": 0,
    "pins": [{"number": "1", "position": {"x": 270, "y": 200}}, {"number": "2", "position": {"x": 330, "y": 200}}],
    "outline_signature": "rect_2pin"
  }],
  "wires": [{"id": "w1", "points": [[330, 200], [430, 200]], "net": "N1", "confidence": 1.0, "confidence_source": "rule"}],
  "netlabels": [{"id": "n1", "kind": "power", "name": "VCC", "position": {"x": 430, "y": 200}, "wire": "w1"}],
  "nets": [{"name": "N1", "members": [{"component_id": "c1", "pin": "2"}], "needs_review": false, "decision": "auto"}],
  "review_items": [],
  "all_auto": true,
  "provenance": {
    "degraded": false,
    "degradation_kind": "none",
    "llm_invoked": false,
    "llm_status": "not_called",
    "retries": 0,
    "human_actions": [],
    "model_runs": [],
    "backend": "",
    "rule_version": "scope-rules-v3",
    "full_auto_pass": false
  }
}
```

字段纪律：confidence_source 只能是 rule 或 llm。rule 来源的 confidence 必须为 1.0，不写 0.99 之类的伪概率；llm 来源的 confidence 取模型输出并保留原值。decision 只能是 auto、review 或 candidate_only。chosen_candidate 为 null 是合法状态；supplierId 不得由脚本生成；supplier_id、library_binding、pin_map 缺省为 null 表示未绑定。ID 按阅读顺序稳定编号，时间戳只允许出现在证据文件，不进入装配结果，以保证重复执行逐字节一致。

多页与密集页字段：components/wires/netlabels 顶层对象均带 `page`（1 起）；`source.pages` 为 PDF 总页数。常规页元件 `pin_geometry` 为空串（缺省，引脚几何已提取）；密集页元件 `pin_geometry` 为 `unresolved_dense`、`pins` 为空数组、`symbol_verified` 为 false，值/封装来自标签块，轮廓签名由位号前缀确定性推断（如 R→rect_2pin、C→parallel_2pin、U→rect_multipin）。密集页元件可只有 library_binding 而无 pin_map（pin_map 为空 map 或 null），此类元件只落位符号本体，不进入布线；ir_build 强制其 needs_review=true、decision=review、auto_accept_gate=false，并为每个密集页生成一条 `kind="pins"`、`severity="high"`、`ref="page<N>"` 的 review_item，同时 provenance.degraded=true。多页写入后回读时，未落位元件如实产生 designator_missing diff，b2_pass 保持 false。

library_binding 由 symbol_resolve.py --mode api 按三级判定写入：
- 系统库值+封装匹配（source="system_library"，selection_basis=single_winner / same_symbol）：library_uuid、device_name、symbol_uuid、supplier_id、footprint 取自系统库响应，keyword 为值检索词。
- 系统库仅封装匹配（source="system_library"，selection_basis=footprint_match）：按 footprintName 包含原理图 package 过滤同类候选后确定性取第一个，keyword 为封装检索词；落位 Value/Comment 仍取原理图 value。
- 项目库自绘（source="custom_symbol"，library_uuid="@project" 写入阶段占位、supplier_id=""）：带 custom_symbol `{device_name, symbol_name, symbol_class, pin_count, prefix, package, seed_keywords}`，同时顶层 `components[].custom_symbol` 冗余携带该 spec 供 plan_placement 传递；该类一律 needs_review=true（reason 追加 custom_symbol）且 degraded=true；写入器在工程库复制带脚数校验的通用符号并建设备后落位，pin_map 恒为 null，仅放置符号本体、不布线。
pin_map 形如 {"map": {pdf_pin: lib_pin}, "basis": "number" | "semantic_name", "unresolved": [...]}；二极管、LED、三极管只认语义引脚名，禁止按左右位置或编号猜极性；unresolved 非空时该器件不进入写入。

布局字段：`source.page_sizes` 为逐页 PDF 尺寸 `[{page, width, height}]`（PDF 点，来自 geometry.page_sizes），`components[].position` 始终是 PDF 显示坐标（页面左上原点、y 向下），由 plan_placement 在写入前换算到嘉立创原理图坐标（A4 图框左下原点、x 向右、y 向上、10 mil 单位）：等比缩放并居中贴合图框 `s = min(1170/W, 825/H)`、`ox = (1170 − W·s)/2`、`oy = (825 − H·s)/2`，`x_sch = ox + x·s`、`y_sch = oy + (H − y)·s`；缺页尺寸时按页聚类并翻转 Y、以 100/72 单位/点缩放。`symbol_bbox` 为库符号 fullBBox 相对锚点的包围盒 `{x1,y1,x2,y2}`（10 mil 单位，x1<x2、y1<y2），来自 lib_Symbol.getGeometry；布局用其中心把符号本体对齐 PDF 位置，并在同页包围盒重叠时做最小网格避让。二者均为可选增强字段：缺省时仍可写入（默认保守包围盒），validate_ir 不强制要求。

自动接受门禁：scope_result.scope_in 为真，条目 confidence_source 为 rule 且 confidence 等于 1.0，needs_review 为 false，无对应 review_item，provenance.degradation_kind 为 none，五项同时成立才写 decision 为 auto。全局 all_auto 还要求 review_items 为空数组。

## 写入报告 backend_report.json（schema 1.1）

顶层含 schema_version、backend（cli-source / standard-json / ir-only / none）、requested_backend、write_ok、editable_project、b2_pass（恒为 null）、b2_pass_authority（"verify_report.json"）、verifiable、degraded、degradation_kind、relative_to（"out_dir"）、skipped。cli-source 另含 project_dir（`<run_id>_cli`）、netlist_file、netlist_sha256、project、placement（含 unplaceable：no_library_binding / pin_map_unresolved / duplicate_designator_on_page）、custom_symbols（requested / created / failed / details：工程库自绘副本符号与设备 uuid、种子名与关键词）、wiring、barriers、format_validate、session（opened、invocations、invocation_names、closed、destroyed、close_error）、client（cli_command、client_version）、pin_map_source。degraded 在使用任何自绘符号或存在 unplaceable 时为 true，degradation_kind=write_partial。skipped 每项含 backend、code、kind、phase、reason、detail。所有路径相对 --out，不写绝对路径。

## 回读报告 verify_report.json（schema 1.1）

顶层含 schema_version、run_id、backend、verifiable、pass、b2_pass、write_ok、source、checks、expected、actual、diffs。只有 cli-source 且存在 netlist_file 时才做独立回读：解析 Protel2 网表的位号块与网络块，expected 由 design_ir 的网表经每个器件的 pin_map 映射到库引脚号后得到，diffs 的 kind 取 designator_missing、designator_extra、net_missing、net_extra、pin_missing、pin_extra、format_validate_failed。其余后端 verifiable 为 false，diffs 记 [{"kind": "backend_unverifiable"}]。b2_pass = write_ok and verifiable and pass，这是 b2_pass 的唯一计算处。

## 校对清单格式

review.json（schema 1.1）顶层含 items、b2_pass（读自 verify_report）、b2_pass_authority、verify（verifiable / pass / write_ok / diffs 条数）、empty_reason、is_full_auto_evidence。每条 item 含 id、kind、ref、severity、reason、evidence。kind 取 scope、symbol_class、text、net、library、model、backend、verify 之一；severity 取 high、med、low；reason 为纯字符串，evidence 指向具体条目或相对文件名，不允许空泛措辞。

items 为空时，review.md 首行固定写“本次无待确认项（适用范围全自动）”，empty_reason 为 scope_in_auto，is_full_auto_evidence 初始为 false。该字段只能由汇总脚本在五项合取成立时改写为 true，校对清单脚本不得自证。

五项合取：scope_result.scope_in 为真；review.json 的 items 长度为 0；verify_report.verifiable 与 pass 同时为真；与人工标注比对时位号和网络标签 100% 一致、符号类别不低于 95%；provenance 的 degraded 与 llm_invoked 均为 false 且 retries 为 0。任一项不成立，full_auto_pass 为 false，并在证据里写明失败项。

## 环境报告 env.json（schema 1.1）

顶层含 schema_version、cli、cli_command（可执行文件基名）、cli_source（env_override / PATH / ProgramFiles / ProgramFiles(x86) / LOCALAPPDATA / macos_app / home_bin / not_found）、client_version、min_client_version（4.1.118）、client_version_ok、cli_commands（命令名到布尔的映射，如 open、invoke、session、session/close、format/validate）、cli_help（退出码与字符数）、version_probe（仅在帮助横幅缺版本时才出现）、capabilities、notes。不存可执行文件绝对路径与会话路径。

## 严重度约定

high：会导致网络错误或位号错误，必须人工确认后才能作为正式工程使用（pin_map 解不出、pin_unmatched 即属此类）。med：符号类别或料号候选不确定（library_ambiguous、value_missing、library_no_match），工程可打开但需核对。low：布局或说明性差异、后端降级提示，不阻塞工程使用。任何 high 项存在时，README 对应验收项标 NOT PASS。
