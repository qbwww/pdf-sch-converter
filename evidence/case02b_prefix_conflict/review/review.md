# 人工校对清单

本次存在待确认项，不能按全自动通过统计。

- [med] scope / C2 / rv1：C2 not satisfied（证据：conflicts=[{'ref': 'R1', 'prefix_class': 'resistor', 'outline_class': 'diode'}], unreadable_pin_numbering=[]）
- [med] symbol_class / R1 / rv2：model_unavailable_or_invalid_response（证据：C2_CONFLICT）
- [low] backend / backend_unverifiable / rv-verify-1：backend_unverifiable {"reason": "backend standard-json has no independent readback"}（证据：verify_report.json）
