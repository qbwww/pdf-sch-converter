"""Generate the human review checklist. Empty is valid but never self-certifies.

b2_pass is read from verify_report.json only; this script never computes it.
"""

from __future__ import annotations

import argparse
import json
import sys

from _common import dump_json, emit, load_json, resolve_input, resolve_output

EMPTY_LINE = "本次无待确认项（适用范围全自动）"
SEVERITY_ORDER = {"high": 0, "med": 1, "low": 2}
# Skipped backends are graded by failure kind: an IR contract violation or a
# program error is high, an unresolved binding is med, everything else low.
SEVERITY_BY_KIND = {
    "program": "high",
    "ir_invalid": "high",
    "binding_unresolved": "med",
    "unavailable": "low",
    "interface": "low",
    "timeout": "low",
}
INTERFACE_KINDS = ("interface", "timeout")


def _diff_text(diff):
    if isinstance(diff, dict):
        kind = str(diff.get("kind", "diff"))
        detail = {key: value for key, value in diff.items() if key != "kind"}
        if not detail:
            return kind
        return kind + " " + json.dumps(detail, ensure_ascii=False, sort_keys=True)
    return str(diff)


def main():
    parser = argparse.ArgumentParser(description="Generate review.md and review.json")
    parser.add_argument("--ir", required=True)
    parser.add_argument("--verify", required=True)
    parser.add_argument("--backend-report", required=True)
    parser.add_argument("--scope", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-id", default="run001")
    args = parser.parse_args()

    ir = load_json(resolve_input(args.ir))
    verify = load_json(resolve_input(args.verify))
    backend_report = load_json(resolve_input(args.backend_report))
    scope = load_json(resolve_input(args.scope))

    items = [dict(row) for row in ir.get("review_items", [])]
    verifiable = bool(verify.get("verifiable"))
    for index, diff in enumerate(verify.get("diffs", []), 1):
        kind = diff.get("kind", "diff") if isinstance(diff, dict) else "diff"
        items.append(
            {
                "id": "rv-verify-" + str(index),
                "kind": "verify" if kind != "backend_unverifiable" else "backend",
                "ref": kind,
                "severity": "high" if verifiable else "low",
                "reason": _diff_text(diff)[:300],
                "evidence": "verify_report.json",
            }
        )
    for skipped in backend_report.get("skipped", []):
        skipped_kind = str(skipped.get("kind", "") or "")
        severity = SEVERITY_BY_KIND.get(skipped_kind, "low")
        prefix = "backend interface failure: " if skipped_kind in INTERFACE_KINDS else "backend unavailable: "
        items.append(
            {
                "id": "rv-backend-" + str(len(items) + 1),
                "kind": "backend",
                "ref": skipped.get("backend", ""),
                "severity": severity,
                "reason": prefix + str(skipped.get("reason", ""))[:200],
                "evidence": "exit=" + str(skipped.get("code", "")) + ", kind=" + skipped_kind,
            }
        )
    for fid in scope.get("failed_ids", []):
        if not any(row.get("ref") == fid for row in items):
            items.append(
                {
                    "id": "rv-scope-" + str(len(items) + 1),
                    "kind": "scope",
                    "ref": fid,
                    "severity": "med",
                    "reason": fid + " not satisfied",
                    "evidence": "scope_report.json",
                }
            )

    items.sort(key=lambda row: (SEVERITY_ORDER.get(row.get("severity", "low"), 3), row.get("id", "")))
    out_dir = resolve_output(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    if items:
        lines = ["# 人工校对清单", "", "本次存在待确认项，不能按全自动通过统计。", ""]
        for row in items:
            lines.append(
                "- [{0}] {1} / {2} / {3}：{4}（证据：{5}）".format(
                    row.get("severity", "low"),
                    row.get("kind", "scope"),
                    row.get("ref", ""),
                    row.get("id", ""),
                    row.get("reason", ""),
                    row.get("evidence", ""),
                )
            )
    else:
        lines = [EMPTY_LINE, "", "# 人工校对清单", "", "空清单只是全自动通过的必要条件之一，需与范围内、回读、人工标注一致及无降级合取。"]
    (out_dir / "review.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    dump_json(
        out_dir / "review.json",
        {
            "schema_version": "1.1",
            "run_id": args.run_id,
            "items": items,
            "b2_pass": bool(verify.get("b2_pass")),
            "b2_pass_authority": "verify_report.json",
            "verify": {
                "verifiable": verifiable,
                "pass": bool(verify.get("pass")),
                "write_ok": bool(verify.get("write_ok")),
                "diffs": len(verify.get("diffs", [])),
            },
            "empty_reason": "scope_in_auto" if not items else "",
            "is_full_auto_evidence": False,
        },
    )
    emit({"ok": True, "out": str(out_dir), "items": len(items), "b2_pass": bool(verify.get("b2_pass")),
          "empty_reason": "scope_in_auto" if not items else ""})
    return 0


if __name__ == "__main__":
    sys.exit(main())
