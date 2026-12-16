"""Machine-check the 13 scope items. Terminology: scope only.

Exit 0: in-scope or out-of-scope (distinguished by mode); exit 2: file-level hard
failure (A1-A3) with only the scope report written; exit 3: unreadable inputs.
"""

from __future__ import annotations

import argparse
import math
import re
import sys

from _common import (
    DESIGNATOR_PATTERN,
    DESIGNATOR_RE,
    GRID_UNITS,
    MAX_PAGES,
    NC_TOLERANCE_UNITS,
    RULE_VERSION,
    SCOPE_VERSION,
    VALUE_PATTERNS,
    VALUE_RES,
    class_from_outline,
    dump_json,
    emit,
    fail,
    inspect_pdf,
    load_json,
    prefix_class,
    resolve_input,
    resolve_output,
    symbol_table_lookup,
)

FONT_BLACKLIST = ("abcd", "wingdings", "symbolraw", "tofu")
B4_KEYWORDS = ("SHEET", "OFFPAGE", "HIERARCH", "BUS", "PORT", "CROSSREF")


def _check(check_id, status, evidence):
    return {"id": check_id, "status": status, "evidence": evidence}


def _chebyshev(a, b):
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))


def _segment_intersection(p1, p2, p3, p4):
    def cross(a, b):
        return a[0] * b[1] - a[1] * b[0]

    r = [p2[0] - p1[0], p2[1] - p1[1]]
    s = [p4[0] - p3[0], p4[1] - p3[1]]
    denom = cross(r, s)
    if abs(denom) < 1e-9:
        return None
    qp = [p3[0] - p1[0], p3[1] - p1[1]]
    t = cross(qp, s) / denom
    u = cross(qp, r) / denom
    if 0.0 < t < 1.0 and 0.0 < u < 1.0:
        return [p1[0] + t * r[0], p1[1] + t * r[1]]
    return None


def _point_on_segment(point, seg, tolerance=0.5):
    a, b = seg["points"][0], seg["points"][1]
    if abs(a[0] - b[0]) < 1e-9:
        return abs(point[0] - a[0]) <= tolerance and min(a[1], b[1]) - tolerance <= point[1] <= max(a[1], b[1]) + tolerance
    if abs(a[1] - b[1]) < 1e-9:
        return abs(point[1] - a[1]) <= tolerance and min(a[0], b[0]) - tolerance <= point[0] <= max(a[0], b[0]) + tolerance
    return False


def _evidence_block():
    return {
        "rule_version": RULE_VERSION,
        "scope_version": SCOPE_VERSION,
        "designator_pattern": DESIGNATOR_PATTERN,
        "value_patterns": VALUE_PATTERNS,
        "nc_tolerance_units": NC_TOLERANCE_UNITS,
        "grid_units": GRID_UNITS,
        "pin_numbering_requirement": "pin1_dot_or_notch_readable",
        "term": "scope",
    }


def file_checks(pdf):
    info = inspect_pdf(pdf)
    hard = []
    if info["corrupt"]:
        hard.append("A3")
    if info["encrypted"]:
        hard.append("A3")
    pages = info["pages"]
    facts = info.get("page_facts") or []
    a1_parts = {
        "pages": pages,
        "max_pages": MAX_PAGES,
        "text_operators": info["text_operators"],
        "vector_operators": info["vector_operators"],
        "image_only": info["image_only"],
    }
    if facts:
        # Multi-page rule: every page must carry its own text layer and vector
        # drawing operators; a text-free or image-only page is a hard failure.
        no_text = [row["page"] for row in facts if int(row.get("text_chars", 0)) <= 0]
        no_vector = [row["page"] for row in facts if int(row.get("vector_items", 0)) <= 0]
        a1_parts.update({"per_page": len(facts), "pages_without_text": no_text,
                         "pages_without_vector": no_vector})
        a1_ok = 1 <= pages <= MAX_PAGES and len(facts) == pages and not no_text and not no_vector \
            and not info["image_only"]
    else:
        a1_ok = 1 <= pages <= MAX_PAGES and info["text_operators"] > 0 and info["vector_operators"] > 0 \
            and not info["image_only"]
    if not a1_ok:
        hard.append("A1")
    hard = sorted(set(hard))
    checks = [
        _check("A1", "fail" if "A1" in hard else "pass", str(a1_parts)),
        _check("A3", "fail" if "A3" in hard else "pass", "header_ok={0}, eof_ok={1}, encrypted={2}".format(info["header_ok"], info["eof_ok"], info["encrypted"])),
    ]
    for cid in ["A2", "B1", "B2", "B3", "B4", "B5", "C1", "C2", "C3", "C4", "D1"]:
        checks.append(_check(cid, "pending", "file stage only"))
    checks.sort(key=lambda item: item["id"])
    return info, checks, hard, a1_ok


def all_checks(pdf, raw, geometry, env, require_supplier_id):
    info, checks, hard, a1_ok = file_checks(pdf)
    by_id = {row["id"]: row for row in checks}
    components = geometry.get("components", [])
    wires = geometry.get("wires", [])
    failures = set(hard)

    # A2 - fonts, designators and parameter patterns.
    fonts = sorted({s.get("font", "") for s in raw.get("text_spans", [])})
    bad_fonts = [f for f in fonts if any(token in f.lower() for token in FONT_BLACKLIST)]
    bad_designators = [c["designator"] for c in components if not DESIGNATOR_RE.match(c.get("designator", ""))]
    bad_values = []
    for comp in components:
        cls = prefix_class(comp.get("designator", "")) or "resistor"
        pattern = VALUE_RES.get(cls)
        value = (comp.get("value") or "").strip()
        if pattern and value and not pattern.match(value):
            bad_values.append({"designator": comp["designator"], "value": value, "class": cls})
    a2_ok = not bad_fonts and not bad_designators and not bad_values
    if not a2_ok:
        failures.add("A2")
    by_id["A2"] = _check("A2", "pass" if a2_ok else "fail", "fonts={0}, bad_designators={1}, bad_values={2}".format(fonts, bad_designators, bad_values))

    # B1 - orthogonal wires on grid.
    off_grid = []
    non_orthogonal = []
    for wire in wires:
        pts = wire.get("points", [])
        if len(pts) < 2:
            continue
        a, b = pts[0], pts[-1]
        if not (abs(a[0] - b[0]) < 0.5 or abs(a[1] - b[1]) < 0.5):
            non_orthogonal.append(wire["id"])
        for point in (a, b):
            if min(abs(point[0] / GRID_UNITS - round(point[0] / GRID_UNITS)), abs(point[1] / GRID_UNITS - round(point[1] / GRID_UNITS))) > 0.05:
                off_grid.append({"wire": wire["id"], "point": point})
    b1_ok = not non_orthogonal and not off_grid
    if not b1_ok:
        failures.add("B1")
    by_id["B1"] = _check("B1", "pass" if b1_ok else "fail", "non_orthogonal={0}, off_grid={1}".format(non_orthogonal, off_grid))

    # B2 - crossings need a junction or coincident endpoint.
    junctions = geometry.get("junction_markers", [])
    jpoints = [j.get("position", []) for j in junctions if j.get("kind") == "junction"]
    crossings = []
    for i, left in enumerate(wires):
        for right in wires[i + 1 :]:
            point = _segment_intersection(left["points"][0], left["points"][-1], right["points"][0], right["points"][-1])
            if point is None:
                continue
            endpoint_coincident = any(_chebyshev(point, p) <= 1.0 for p in left["points"] + right["points"])
            junction_present = any(_chebyshev(point, jp) <= 1.0 for jp in jpoints if len(jp) == 2)
            if not endpoint_coincident and not junction_present:
                crossings.append({"wires": [left["id"], right["id"]], "point": point})
    b2_ok = not crossings
    if not b2_ok:
        failures.add("B2")
    by_id["B2"] = _check("B2", "pass" if b2_ok else "fail", "unresolved_crossings={0}".format(crossings))

    # B3 - global nets carry explicit labels bound to wires.
    netlabels = geometry.get("netlabels", [])
    unbound = [label["name"] for label in netlabels if not label.get("wire")]
    b3_ok = bool(netlabels) and not unbound
    if not b3_ok:
        failures.add("B3")
    by_id["B3"] = _check("B3", "pass" if b3_ok else "fail", "netlabels={0}, unbound={1}".format([n["name"] for n in netlabels], unbound))

    # B4 - no hierarchy, cross-page, bus or off-page constructs.
    texts = [s.get("text", "").upper() for s in raw.get("text_spans", [])]
    keyword_hits = sorted({word for word in B4_KEYWORDS if any(word in text for text in texts)})
    b4_ok = not keyword_hits
    if not b4_ok:
        failures.add("B4")
    by_id["B4"] = _check("B4", "pass" if b4_ok else "fail", "keyword_hits={0}".format(keyword_hits))

    # B5 - every pin is connected or has an NC marker within tolerance.
    nc_markers = geometry.get("nc_markers", [])
    dangling = []
    for comp in components:
        for pin in comp.get("pins", []):
            position = pin.get("position", [])
            if len(position) != 2:
                dangling.append({"ref": comp["designator"], "pin": pin.get("number"), "reason": "no_pin_position"})
                continue
            connected = any(_point_on_segment(position, w, tolerance=1.0) for w in wires)
            nc = any(_chebyshev(position, m.get("position", [1e9, 1e9])) <= NC_TOLERANCE_UNITS for m in nc_markers)
            if not connected and not nc:
                dangling.append({"ref": comp["designator"], "pin": pin.get("number"), "reason": "no_wire_and_no_nc_marker"})
    b5_ok = not dangling
    if not b5_ok:
        failures.add("B5")
    by_id["B5"] = _check("B5", "pass" if b5_ok else "fail", "dangling={0}, tolerance_units={1}, nc_markers={2}".format(dangling, NC_TOLERANCE_UNITS, nc_markers))

    # C1 - designator prefixes.
    bad_prefixes = [c["designator"] for c in components if not DESIGNATOR_RE.match(c.get("designator", ""))]
    c1_ok = bool(components) and not bad_prefixes
    if not c1_ok:
        failures.add("C1")
    by_id["C1"] = _check("C1", "pass" if c1_ok else "fail", "bad_prefixes={0}".format(bad_prefixes))

    # C2 - prefix matches outline and pin numbering is readable.
    conflicts = []
    unreadable = []
    for comp in components:
        expected = prefix_class(comp.get("designator", ""))
        outline_class = class_from_outline(comp.get("outline_signature", ""))
        if expected and outline_class and expected != outline_class:
            conflicts.append({"ref": comp["designator"], "prefix_class": expected, "outline_class": outline_class})
        if expected == "ic" and not comp.get("pin1_dot"):
            unreadable.append({"ref": comp["designator"], "reason": "pin1_dot_or_notch_not_readable"})
    c2_ok = not conflicts and not unreadable
    if not c2_ok:
        failures.add("C2")
    by_id["C2"] = _check("C2", "pass" if c2_ok else "fail", "conflicts={0}, unreadable_pin_numbering={1}".format(conflicts, unreadable))

    # C3 - symbol table coverage.
    uncovered = []
    for comp in components:
        cls = prefix_class(comp.get("designator", "")) or class_from_outline(comp.get("outline_signature", ""))
        if not symbol_table_lookup(cls, comp.get("pin_count", 0)):
            uncovered.append({"ref": comp["designator"], "class": cls, "pin_count": comp.get("pin_count", 0)})
    c3_ok = not uncovered
    if not c3_ok:
        failures.add("C3")
    by_id["C3"] = _check("C3", "pass" if c3_ok else "fail", "uncovered={0}".format(uncovered))

    c4_ok = not require_supplier_id
    if not c4_ok:
        failures.add("C4")
    by_id["C4"] = _check("C4", "pass" if c4_ok else "fail", "require_supplier_id={0}".format(bool(require_supplier_id)))

    cli_ok = env.get("cli") is True
    d1_ok = cli_ok
    if not d1_ok:
        failures.add("D1")
    by_id["D1"] = _check("D1", "pass" if d1_ok else "fail", "cli={0}, client_version={1}".format(cli_ok, env.get("client_version", "")))

    checks = sorted(by_id.values(), key=lambda item: item["id"])
    return info, checks, sorted(failures), a1_ok


def _write_report(out, report):
    target = dump_json(resolve_output(out), report)
    return target


def main():
    parser = argparse.ArgumentParser(description="Check the 13 scope items")
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--stage", choices=["file", "all"], default="all")
    parser.add_argument("--raw")
    parser.add_argument("--geometry")
    parser.add_argument("--env")
    parser.add_argument("--out", required=True)
    parser.add_argument("--require-supplier-id", action="store_true")
    args = parser.parse_args()

    pdf = resolve_input(args.pdf)
    if not pdf.is_file():
        fail("PDF file not found: " + str(pdf), 3)
    info, checks, hard, a1_ok = file_checks(pdf)
    env = {}
    if args.env:
        try:
            env = load_json(resolve_input(args.env))
        except (OSError, ValueError) as exc:
            fail("cannot read env: " + str(exc), 3)

    if args.stage == "file":
        report = {
            "schema_version": "1.0",
            "scope_version": SCOPE_VERSION,
            "stage": "file",
            "hard_fail": bool(hard),
            "scope_in": False,
            "mode": "hard_fail" if hard else "file_ok",
            "failed_ids": hard,
            "checks": checks,
            "env": {"cli": env.get("cli") is True},
            "evidence": _evidence_block(),
        }
        target = _write_report(args.out, report)
        if hard:
            emit({"ok": False, "out": str(target), "hard_fail": True, "failed_ids": hard})
            return 2
        emit({"ok": True, "out": str(target), "hard_fail": False, "stage": "file"})
        return 0

    if not args.raw or not args.geometry:
        fail("--raw and --geometry are required for stage all", 3)
    try:
        raw = load_json(resolve_input(args.raw))
        geometry = load_json(resolve_input(args.geometry))
    except (OSError, ValueError) as exc:
        fail("cannot read raw or geometry: " + str(exc), 3)

    info, checks, failures, a1_ok = all_checks(pdf, raw, geometry, env, args.require_supplier_id)
    hard = [fid for fid in failures if fid in ("A1", "A3")]
    report = {
        "schema_version": "1.0",
        "scope_version": SCOPE_VERSION,
        "stage": "all",
        "hard_fail": bool(hard),
        "scope_in": not failures,
        "mode": "hard_fail" if hard else ("full_auto" if not failures else "degraded"),
        "failed_ids": failures,
        "checks": checks,
        "env": {"cli": env.get("cli") is True, "client_version": env.get("client_version", "")},
        "evidence": _evidence_block(),
        "file_facts": {"pages": info["pages"], "encrypted": info["encrypted"], "corrupt": info["corrupt"]},
    }
    target = _write_report(args.out, report)
    if hard:
        emit({"ok": False, "out": str(target), "hard_fail": True, "failed_ids": hard})
        return 2
    emit({"ok": True, "out": str(target), "scope_in": report["scope_in"], "failed_ids": failures})
    return 0


if __name__ == "__main__":
    sys.exit(main())
