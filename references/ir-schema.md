# 中间数据格式与校对清单

design_ir.json 是写入后端的唯一输入面。后端只消费这个文件，不回读 PDF，不读模型原始文本。字段缺失、置信度来源不明或从属关系矛盾时，装配脚本显式失败，不生成看似成功的工程。

## design_ir 字段

```json
{
  "schema_version": "1.1",
  "run_id": "case01-run001",
  "source": {"file": "schematic.pdf", "pages": 1, "extractor": "stdlib-simple-pdf-v1"},
  "units": {"kind": "sch", "per_unit": "10mil", "scale": 1.0},
  "scope_result": {
    "scope_version": "v0.2-13",
    "scope_in": true,
    "mode": "full_auto",
    "failed_ids": [],
    "checks_ref": "scope_report.json"
  },
  "components": [{
    "id": "c1",
    "designator": "R1",
    "value": "10k",
    "symbol_class": "resistor",
    "confidence": 1.0,
    "confidence_source": "rule",
    "rule_id": "A2+C2",
    "needs_review": false,
    "decision": "auto",
    "symbol_ref": {"table_version": "1.0", "symbol_key": "SCH_RESISTOR_2PIN", "pin_count": 2, "pin_numbering_rule": "standard_horizontal"},
    "library_candidates": [],
    "chosen_candidate": null,
    "position": {"x": 300, "y": 200},
    "rotation": 0,
    "pins": [{"number": "1", "position": {"x": 270, "y": 200}}, {"number": "2", "position": {"x": 330, "y": 200}}],
    "outline_signature": "rect_2pin"
  }],
  "wires": [{"id": "w1", "points": [[330, 200], [430, 200]], "net": "N1", "confidence": 1.0, "confidence_source": "rule"}],
  "netlabels": [{"id": "n1", "name": "VCC", "position": {"x": 430, "y": 200}, "wire": "w1"}],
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
    "rule_version": "scope-rules-v2",
    "full_auto_pass": false
  }
}
```

字段纪律：confidence_source 只能是 rule 或 llm。rule 来源的 confidence 必须为 1.0，不写 0.99 之类的伪概率；llm 来源的 confidence 取模型输出并保留原值。decision 只能是 auto、review 或 candidate_only。chosen_candidate 为 null 是合法状态；supplierId 不得由脚本生成。ID 按阅读顺序稳定编号，时间戳只允许出现在证据文件，不进入装配结果，以保证重复执行逐字节一致。

自动接受门禁：scope_result.scope_in 为真，条目 confidence_source 为 rule 且 confidence 等于 1.0，needs_review 为 false，无对应 review_item，provenance.degradation_kind 为 none，五项同时成立才写 decision 为 auto。全局 all_auto 还要求 review_items 为空数组。

## 校对清单格式

review.json 顶层含 items、empty_reason、is_full_auto_evidence。每条 item 含 id、kind、ref、severity、reason、evidence。kind 取 scope、symbol_class、text、net、library、model、backend、roundtrip 之一；severity 取 high、med、low；reason 为纯字符串，evidence 指向具体条目或坐标，不允许空泛措辞。

items 为空时，review.md 首行固定写“本次无待确认项（适用范围全自动）”，empty_reason 为 scope_in_auto，is_full_auto_evidence 初始为 false。该字段只能由汇总脚本在五项合取成立时改写为 true，校对清单脚本不得自证。

五项合取：scope_result.scope_in 为真；review.json 的 items 长度为 0；verify_report.verifiable 与 pass 同时为真；与人工标注比对时位号和网络标签 100% 一致、符号类别不低于 95%；provenance 的 degraded 与 llm_invoked 均为 false 且 retries 为 0。任一项不成立，full_auto_pass 为 false，并在证据里写明失败项。

## 严重度约定

high：会导致网络错误或位号错误，必须人工确认后才能作为正式工程使用。med：符号类别或料号候选不确定，工程可打开但需核对。low：布局或说明性差异，不阻塞工程使用。任何 high 项存在时，README 对应验收项标 NOT PASS。
