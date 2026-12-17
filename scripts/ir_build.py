"""Assemble design_ir.json from geometry, scope, symbols, decisions and nets."""

from __future__ import annotations

import argparse
import sys

from _common import (
    RULE_VERSION,
    IRContractError,
    dump_json,
    emit,
    fail,
    load_json,
    prefix_class,
    resolve_input,
    resolve_output,
    validate_ir,
)

SEVERITY = {
    "A1": "high", "A2": "med", "A3": "high", "B1": "high", "B2": "high",
    "B3": "med", "B4": "high", "B5": "high", "C1": "high", "C2": "med",
    "C3": "med", "C4": "low", "D1": "low",
}


def build(geometry, scope, symbols, llm, netlist, run_id):
    failed_ids = list(scope.get("failed_ids", []))
    check_map = {row["id"]: row for row in scope.get("checks", [])}
    symbol_map = {row["id"]: row for row in symbols.get("items", [])}
    decision_map = {row["ref"]: row for row in llm.get("decisions", [])}
    review_items = []
    components = []

    for comp in geometry.get("components", []):
        ref = comp.get("designator", "")
        symbol = symbol_map.get(comp.get("id", ""), {})
        decision = decision_map.get(ref, {})
        confidence_source = decision.get("confidence_source", "rule")
        if confidence_source not in ("rule", "llm"):
            confidence_source = "rule"
        confidence = 1.0 if confidence_source == "rule" else float(decision.get("confidence", 0.0))
        symbol_class = decision.get("symbol_class") or prefix_class(ref) or "unknown"
        pin_geometry = comp.get("pin_geometry", "")
        dense_unresolved = pin_geometry == "unresolved_dense"
        needs_review = bool(decision.get("needs_review") or symbol.get("needs_review") or dense_unresolved)
        rule_ready = confidence_source == "rule" and confidence >= 1.0 and not needs_review
        gate = bool(scope.get("scope_in")) and rule_ready
        decision_value = "auto" if rule_ready else "review"

        components.append(
            {
                "id": comp.get("id", ""),
                "page": int(comp.get("page", 1) or 1),
                "designator": ref,
                "value": comp.get("value", ""),
                "package": comp.get("package", ""),
                "pin_geometry": pin_geometry,
                "symbol_class": symbol_class,
                "confidence": confidence,
                "confidence_source": confidence_source,
                "rule_id": decision.get("rule_id", ""),
                "decision": decision_value,
                "auto_accept_gate": gate,
                "needs_review": needs_review,
                "symbol_ref": symbol.get("symbol_ref"),
                "library_binding": symbol.get("library_binding"),
                "symbol_bbox": symbol.get("symbol_bbox"),
                "pin_map": symbol.get("pin_map"),
                "library_candidates": symbol.get("library_candidates", []),
                "chosen_candidate": None,
                "supplier_id": (symbol.get("library_binding") or {}).get("supplier_id"),
                "position": {"x": comp.get("position", [0, 0])[0], "y": comp.get("position", [0, 0])[1]},
                "rotation": 0,
                "pins": [
                    {"number": pin.get("number", ""), "position": {"x": pin["position"][0], "y": pin["position"][1]}}
                    for pin in comp.get("pins", [])
                ],
                "outline_signature": comp.get("outline_signature", ""),
                "pin_count": comp.get("pin_count", 0),
            }
        )

    for index, fid in enumerate(failed_ids, 1):
        check = check_map.get(fid, {})
        review_items.append(
            {
                "id": "rv" + str(index),
                "kind": "backend" if fid == "D1" else "scope",
                "ref": fid,
                "severity": SEVERITY.get(fid, "med"),
                "reason": fid + " not satisfied",
                "evidence": check.get("evidence", ""),
            }
        )

    next_id = len(review_items) + 1
    for row in llm.get("decisions", []):
        if row.get("needs_review"):
            review_items.append(
                {
                    "id": "rv" + str(next_id),
                    "kind": "model" if row.get("confidence_source") == "llm" else "symbol_class",
                    "ref": row.get("ref", ""),
                    "severity": "med",
                    "reason": row.get("reason", "rule conflict or low confidence"),
                    "evidence": row.get("rule_id", ""),
                }
            )
            next_id += 1

    for row in symbols.get("items", []):
        if row.get("needs_review") and not any(item["ref"] == row.get("ref") for item in review_items):
            reason = row.get("reason", "symbol not resolved")
            if "pin_map_unresolved" in reason or "pin_unmatched" in reason:
                severity = "high"
            elif reason == "supplier_id_requested":
                severity = "low"
            else:
                severity = "med"
            review_items.append(
                {
                    "id": "rv" + str(next_id),
                    "kind": "library",
                    "ref": row.get("ref", ""),
                    "severity": severity,
                    "reason": reason,
                    "evidence": "symbol_refs.json",
                }
            )
            next_id += 1

    dense_pages = [int(p) for p in netlist.get("dense_pages", [])]
    if dense_pages:
        by_page = {}
        for comp in components:
            by_page.setdefault(int(comp.get("page", 1)), []).append(comp.get("designator", ""))
        for page in dense_pages:
            refs = by_page.get(page, [])
            review_items.append(
                {
                    "id": "rv" + str(next_id),
                    "kind": "pins",
                    "ref": "page" + str(page),
                    "severity": "high",
                    "reason": "dense_page_pin_geometry_unresolved: " + str(len(refs))
                    + " components on page " + str(page) + " have no extracted pin/net connectivity",
                    "evidence": "geometry.json dense_pages",
                }
            )
            next_id += 1
    if netlist.get("needs_review") and not dense_pages:
        review_items.append(
            {
                "id": "rv" + str(next_id),
                "kind": "net",
                "ref": "netlist",
                "severity": "high",
                "reason": "one or more net scope items failed",
                "evidence": ",".join(failed_ids),
            }
        )
        next_id += 1

    wire_net_map = {row["id"]: row.get("net", "") for row in netlist.get("wire_nets", [])}
    wires = []
    for wire in geometry.get("wires", []):
        wires.append(
            {
                "id": wire["id"],
                "page": int(wire.get("page", 1) or 1),
                "points": wire["points"],
                "net": wire_net_map.get(wire["id"], ""),
                "confidence": 1.0,
                "confidence_source": "rule",
            }
        )

    # geometry layer uses [x, y]; the IR layer is the only place that converts to
    # {"x": n, "y": n} (single coordinate shape, asserted by validate_ir).
    netlabels = []
    for label in geometry.get("netlabels", []):
        position = label.get("position") or [0, 0]
        netlabels.append(
            {
                "id": label.get("id", ""),
                "page": int(label.get("page", 1) or 1),
                "kind": label.get("kind", "netlabel"),
                "name": label.get("name", ""),
                "position": {"x": position[0], "y": position[1]},
                "wire": label.get("wire") or "",
            }
        )

    non_env_failures = [fid for fid in failed_ids if fid != "D1"]
    if non_env_failures:
        degradation_kind = "model" if llm.get("llm_invoked") else "scope"
    elif failed_ids:
        degradation_kind = "backend"
    elif llm.get("candidate_only"):
        degradation_kind = "model"
    else:
        degradation_kind = "none"
    degraded = (
        bool(failed_ids) or bool(review_items) or bool(symbols.get("degraded"))
        or bool(llm.get("candidate_only")) or bool(dense_pages)
    )

    all_auto = (
        bool(scope.get("scope_in"))
        and not review_items
        and all(comp["auto_accept_gate"] for comp in components)
    )

    ir = {
        "schema_version": "1.1",
        "run_id": run_id,
        "source": {
            "file": "schematic.pdf",
            "pages": len(geometry.get("pages", [1])),
            "page_sizes": geometry.get("page_sizes", []),
            "extractor": "see raw.json",
        },
        "units": {"kind": "sch", "per_unit": "10mil", "scale": 1.0},
        "scope_result": {
            "scope_version": scope.get("scope_version", ""),
            "scope_in": bool(scope.get("scope_in")),
            "mode": scope.get("mode", ""),
            "failed_ids": failed_ids,
            "checks_ref": "scope_report.json",
        },
        "components": components,
        "wires": wires,
        "netlabels": netlabels,
        "nets": netlist.get("nets", []),
        "review_items": review_items,
        "all_auto": all_auto,
        "provenance": {
            "degraded": degraded,
            "degradation_kind": degradation_kind,
            "llm_invoked": bool(llm.get("llm_invoked")),
            "llm_status": llm.get("llm_status", "not_called"),
            "retries": int(llm.get("retries", 0)),
            "human_actions": [],
            "model_runs": llm.get("model_calls", []),
            "backend": "",
            "rule_version": RULE_VERSION,
            "prompt_hash": llm.get("prompt_hash", ""),
            "full_auto_pass": False,
        },
    }
    validate_ir(ir)
    return ir


def main():
    parser = argparse.ArgumentParser(description="Assemble design_ir.json")
    parser.add_argument("--geometry", required=True)
    parser.add_argument("--scope", required=True)
    parser.add_argument("--symbols", required=True)
    parser.add_argument("--llm", required=True)
    parser.add_argument("--netlist", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-id", default="run001")
    args = parser.parse_args()
    sources = [args.geometry, args.scope, args.symbols, args.llm, args.netlist]
    data = []
    for path in sources:
        try:
            data.append(load_json(resolve_input(path)))
        except (OSError, ValueError) as exc:
            fail("cannot read input " + path + ": " + str(exc), 3)
    try:
        result = build(*data, args.run_id)
    except IRContractError as exc:
        fail("IRContractError: " + str(exc), 5, {"kind": "ir_invalid"})
    target = dump_json(resolve_output(args.out), result)
    emit({"ok": True, "out": str(target), "components": len(result["components"]), "all_auto": result["all_auto"]})
    return 0


if __name__ == "__main__":
    sys.exit(main())
