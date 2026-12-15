"""Resolve components against the bundled minimal symbol table.

Default mode is table (zero network calls, zero BETA API calls). API mode is only
entered with --require-supplier-id and never fabricates identifiers.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys

from _common import (
    REFERENCES_DIR,
    class_from_outline,
    discover_cli,
    dump_json,
    emit,
    fail,
    load_json,
    prefix_class,
    resolve_input,
    resolve_output,
    symbol_table_lookup,
)


def _discover_cli():
    executable = discover_cli()
    if not executable:
        return "", ""
    try:
        result = subprocess.run([executable, "--help"], capture_output=True, text=True, timeout=5)
        return executable, result.stdout[:2000]
    except (OSError, subprocess.SubprocessError):
        return executable, ""


def resolve(geometry, scope, mode, require_supplier_id, table):
    failed_ids = set(scope.get("failed_ids", [])) if scope else set()
    items = []
    degraded = False
    cli_executable, help_text = _discover_cli() if mode == "api" else ("", "")
    api_available = bool(cli_executable and help_text and "invoke" in help_text)

    for comp in geometry.get("components", []):
        ref = comp.get("designator", "")
        symbol_class = prefix_class(ref) or class_from_outline(comp.get("outline_signature", ""))
        entry = symbol_table_lookup(symbol_class, comp.get("pin_count", 0)) if symbol_class else None
        needs_review = False
        reason = ""
        if entry is None:
            needs_review = True
            reason = "symbol_table_miss"
            degraded = True
        if "C2" in failed_ids:
            needs_review = True
            reason = (reason + "+c2_conflict").strip("+")
            degraded = True
        if "C3" in failed_ids:
            needs_review = True
            reason = (reason + "+c3_out_of_coverage").strip("+")
            degraded = True

        candidates = []
        if require_supplier_id:
            degraded = True
            needs_review = True
            reason = (reason + "+supplier_id_requested").strip("+")
            if api_available:
                reason = (reason + "+api_candidates_unavailable_without_runtime_doc").strip("+")
            else:
                reason = (reason + "+cli_not_discovered").strip("+")

        items.append(
            {
                "id": comp.get("id", ""),
                "ref": ref,
                "symbol_class": symbol_class,
                "pin_count": comp.get("pin_count", 0),
                "symbol_ref": (
                    {
                        "table_version": table.get("table_version", ""),
                        "symbol_key": entry["symbol_key"],
                        "pin_count": entry["pin_count"],
                        "pin_numbering_rule": entry["pin_numbering_rule"],
                        "outline_signature": entry["outline_signature"],
                    }
                    if entry
                    else None
                ),
                "needs_review": needs_review,
                "reason": reason,
                "library_candidates": candidates,
                "chosen_candidate": None,
                "supplier_id": None,
            }
        )
    return {
        "schema_version": "1.0",
        "mode": mode,
        "table_version": table.get("table_version", ""),
        "api_call_attempted": mode == "api" and api_available,
        "api_available": api_available,
        "degraded": degraded,
        "items": items,
    }


def main():
    parser = argparse.ArgumentParser(description="Resolve symbols with the bundled table")
    parser.add_argument("--geometry", required=True)
    parser.add_argument("--scope")
    parser.add_argument("--mode", choices=["table", "api"], default="table")
    parser.add_argument("--require-supplier-id", action="store_true")
    parser.add_argument("--table", default=str(REFERENCES_DIR / "symbol-table.json"))
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-id", default="run001")
    args = parser.parse_args()

    geometry = load_json(resolve_input(args.geometry))
    scope = load_json(resolve_input(args.scope)) if args.scope else {}
    table_path = resolve_input(args.table)
    if not table_path.is_file():
        fail("symbol table not found: " + str(table_path), 3)
    table = load_json(table_path)
    result = resolve(geometry, scope, args.mode, args.require_supplier_id, table)
    result["run_id"] = args.run_id
    target = dump_json(resolve_output(args.out), result)
    emit({"ok": True, "out": str(target), "mode": args.mode, "degraded": result["degraded"], "items": len(result["items"])})
    return 0


if __name__ == "__main__":
    sys.exit(main())
