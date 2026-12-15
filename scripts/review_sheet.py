"""Generate the human review checklist. Empty is valid but never self-certifies."""

from __future__ import annotations

import argparse
import sys

from _common import dump_json, emit, fail, load_json, resolve_input, resolve_output

EMPTY_LINE = "本次无待确认项（适用范围全自动）"
SEVERITY_ORDER = {"high": 0, "med": 1, "low": 2}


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
    for index, diff in enumerate(verify.get("diffs", []), 1):
        items.append(
            {
                "id": "rv-roundtrip-" + str(index),
                "kind": "roundtrip",
                "ref": "verify",
                "severity": "high" if verify.get("verifiable") else "low",
                "reason": str(diff)[:300],
                "evidence": backend_report.get("backend", ""),
            }
        )
    for skipped in backend_report.get("skipped", []):
        items.append(
            {
                "id": "rv-backend-" + str(len(items) + 1),
                "kind": "backend",
                "ref": skipped.get("backend", ""),
                "severity": "low",
                "reason": "backend unavailable: " + skipped.get("reason", "")[:200],
                "evidence": "exit=" + str(skipped.get("code", "")),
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
            "schema_version": "1.0",
            "run_id": args.run_id,
            "items": items,
            "empty_reason": "scope_in_auto" if not items else "",
            "is_full_auto_evidence": False,
        },
    )
    emit({"ok": True, "out": str(out_dir), "items": len(items), "empty_reason": "scope_in_auto" if not items else ""})
    return 0


if __name__ == "__main__":
    sys.exit(main())
