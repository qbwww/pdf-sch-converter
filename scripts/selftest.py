"""Self-test and fixture regression. Uses real fixtures, no simulated data.

Nothing is written inside the skill directory: every artifact goes under
--out (default: the system temp directory). report.json holds no timestamp and
no absolute path, so two consecutive runs with the same --out are byte-equal.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from _common import (
    DESIGNATOR_PATTERN,
    DESIGNATOR_RE,
    FIXTURES_DIR,
    IRContractError,
    NC_TOLERANCE_UNITS,
    RULE_VERSION,
    SKILL_DIR,
    VALUE_PATTERNS,
    VALUE_RES,
    dump_json,
    emit,
    load_json,
    position_xy,
    scrub_paths,
    symbol_table_coverage,
    validate_ir,
)

SCHEMA_VERSION = "1.1"


def _check_unit(errors):
    for good in ("R1", "led1", "J2", "P3", "U1", "Q1", "D1", "C1", "L1"):
        if not DESIGNATOR_RE.match(good):
            errors.append("designator regex should accept " + good)
    for bad in ("1R", "IC1", "R", "R-1", "XYZ1"):
        if DESIGNATOR_RE.match(bad):
            errors.append("designator regex should reject " + bad)
    value_cases = [
        ("resistor", "10k", True), ("resistor", "330R", True), ("resistor", "10F", False),
        ("capacitor", "100n", True), ("capacitor", "10uF", True), ("capacitor", "10H", False),
        ("inductor", "100nH", True), ("inductor", "2p2H", False), ("inductor", "10F", False),
    ]
    for cls, value, expected in value_cases:
        actual = bool(VALUE_RES[cls].match(value))
        if actual != expected:
            errors.append("value regex " + cls + " " + value + " expected " + str(expected))

    coverage = symbol_table_coverage()
    table = load_json(SKILL_DIR / "references" / "symbol-table.json")
    required = {("resistor", 2), ("capacitor", 2), ("inductor", 2), ("diode", 2), ("led", 2),
                ("ic", 6), ("ic", 8), ("ic", 14), ("ic", 16), ("transistor", 3),
                ("connector", 2), ("connector", 3), ("connector", 4)}
    actual = {(row["symbol_class"], row["pin_count"]) for row in coverage}
    if not required.issubset(actual):
        errors.append("symbol table missing pairs: " + str(sorted(required - actual)))
    for row in table.get("symbols", []):
        if not row.get("pin_numbering_rule"):
            errors.append("pin_numbering_rule missing: " + row.get("symbol_key", ""))
    if table.get("table_kind") != "search_hint_table":
        errors.append("symbol table must declare table_kind search_hint_table")
    if not table.get("search_templates") or not table.get("pin_name_aliases"):
        errors.append("symbol table must carry search_templates and pin_name_aliases")
    if NC_TOLERANCE_UNITS != 1.0:
        errors.append("NC tolerance must be 1.0 unit (10 mil)")

    from scope_check import _evidence_block  # local import keeps unit section explicit

    evidence = _evidence_block()
    if evidence.get("rule_version") != RULE_VERSION:
        errors.append("rule version missing from scope evidence")
    if evidence.get("designator_pattern") != DESIGNATOR_PATTERN:
        errors.append("designator pattern missing from scope evidence")
    if sorted(evidence.get("value_patterns", {})) != ["capacitor", "inductor", "resistor"]:
        errors.append("value patterns missing from scope evidence")

    skill_text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    frontmatter = skill_text.split("---", 2)[1] if skill_text.startswith("---") else ""
    for field in ("name", "description", "description_zh", "description_en", "version", "author"):
        if not re.search(r"^" + re.escape(field) + r":\s*\S", frontmatter, re.MULTILINE):
            errors.append("SKILL.md frontmatter missing " + field)
    if re.search(r"^tools:", frontmatter, re.MULTILINE):
        errors.append("SKILL.md contains forbidden tools field")

    # md budget covers declaration docs only; out/ and evidence/ are runtime artifacts.
    md_files = [p for p in SKILL_DIR.rglob("*.md") if "out" not in p.parts and "evidence" not in p.parts]
    if len(md_files) > 10:
        errors.append("md file count " + str(len(md_files)) + " exceeds 10")
    for path in SKILL_DIR.rglob("*"):
        if not path.is_file() or "out" in path.parts or "evidence" in path.parts or ".git" in path.parts:
            continue
        rel = path.relative_to(SKILL_DIR).as_posix()
        if not rel.endswith((".md", ".py", ".json", ".txt", ".yaml", ".yml")):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if "\u5951\u7ea6" in text:
            errors.append("forbidden terminology in " + rel)
        if rel.endswith((".py", ".json", ".yaml", ".yml")) and re.search(r"[\u201c\u201d\u2018\u2019]", text):
            errors.append("non-ASCII quote in " + rel)

    _check_ir_contract(errors)
    _check_scrub(errors)
    _check_planner(errors, table)
    _check_netlist(errors)
    return errors


def _check_ir_contract(errors):
    good = {
        "components": [
            {
                "id": "c1", "designator": "R1", "symbol_class": "resistor",
                "position": {"x": 10, "y": 20},
                "pins": [{"number": "1", "position": {"x": 0, "y": 0}}, {"number": "2", "position": {"x": 20, "y": 0}}],
            }
        ],
        "wires": [{"points": [[0, 0], [10, 0]]}],
        "netlabels": [{"name": "VCC", "position": {"x": 10, "y": 0}}],
        "nets": [{"name": "VCC", "members": [{"component_id": "c1", "pin": "1"}]}],
    }
    try:
        validate_ir(good)
    except IRContractError as exc:
        errors.append("validate_ir rejected a valid IR: " + str(exc))
    try:
        position_xy([10, 0], "probe")
        errors.append("position_xy must reject list coordinates")
    except IRContractError:
        pass

    bad_cases = []
    case = copy.deepcopy(good)
    case["netlabels"][0]["position"] = [10, 0]
    bad_cases.append(("list netlabel position", case))
    case = copy.deepcopy(good)
    case["components"][0]["symbol_class"] = "bogus"
    bad_cases.append(("invalid symbol_class", case))
    case = copy.deepcopy(good)
    case["components"][0]["pins"][0]["position"] = [0, 0]
    bad_cases.append(("list pin position", case))
    case = copy.deepcopy(good)
    case["wires"][0]["points"] = [[0, 0]]
    bad_cases.append(("wire with one point", case))
    case = copy.deepcopy(good)
    case["nets"][0]["members"] = [{"component_id": "c9", "pin": "1"}]
    bad_cases.append(("net member unknown component", case))
    case = copy.deepcopy(good)
    case["nets"][0]["members"] = [{"component_id": "c1", "pin": "9"}]
    bad_cases.append(("net member unknown pin", case))
    case = copy.deepcopy(good)
    case["components"].append(copy.deepcopy(case["components"][0]))
    bad_cases.append(("duplicate component id", case))
    for label, payload in bad_cases:
        try:
            validate_ir(payload)
            errors.append("validate_ir should reject: " + label)
        except IRContractError:
            pass


def _check_scrub(errors):
    sample = "at C:\\Users\\demo\\proj\\a.txt and https://example.com/x"
    cleaned = scrub_paths(sample)
    if "<path>" not in cleaned or "<url>" not in cleaned:
        errors.append("scrub_paths must replace drive paths and urls")
    if "C:\\Users" in cleaned or "example.com" in cleaned:
        errors.append("scrub_paths leaked a path or url")
    # Literal replacements must run before the drive-letter regex: the skill
    # directory can contain spaces, and the regex would stop at the first one.
    inside = "file " + str(SKILL_DIR / "scripts" / "x.py")
    scrubbed = scrub_paths(inside).replace("\\", "/")
    if scrubbed != "file <skill_dir>/scripts/x.py":
        errors.append("scrub_paths must replace the skill dir before the drive regex: " + scrubbed)


def _check_planner(errors, table):
    import sch_plan

    binding = {"library_uuid": "lib-1", "device_name": "R0603", "symbol_uuid": "sym-1", "supplier_id": "C1"}
    pin_map = {"map": {"1": "1", "2": "2"}, "basis": "number", "unresolved": []}
    components = []
    for designator, x in (("R1", 3), ("R2", 3)):
        components.append(
            {
                "id": designator.lower(), "designator": designator, "symbol_class": "resistor",
                "value": "10k", "position": {"x": x, "y": 7},
                "pins": [{"number": "1", "position": {"x": 0, "y": 0}}, {"number": "2", "position": {"x": 20, "y": 0}}],
                "library_binding": binding, "pin_map": pin_map,
            }
        )
    components.append({"id": "c1", "designator": "C1", "symbol_class": "capacitor", "position": {"x": 0, "y": 0},
                       "pins": [{"number": "1", "position": {"x": 0, "y": 0}}], "library_binding": None, "pin_map": None})
    ir = {
        "run_id": "run001",
        "components": components,
        "nets": [
            {"id": "n1", "name": "VCC", "members": [{"component_id": "r1", "pin": "1"}, {"component_id": "r2", "pin": "1"}]},
        ],
    }
    first = sch_plan.plan_placement(ir)
    second = sch_plan.plan_placement(ir)
    if json.dumps(first, sort_keys=True) != json.dumps(second, sort_keys=True):
        errors.append("plan_placement is not byte-stable")
    if len(first["components"]) != 2:
        errors.append("plan_placement placed " + str(len(first["components"])) + " of 2 bound components")
    if [row["designator"] for row in first["unplaceable"]] != ["C1"]:
        errors.append("plan_placement must report unbound C1 as unplaceable")
    for row in first["components"]:
        if row["x"] % 10 or row["y"] % 10:
            errors.append("plan_placement must snap to the 10-unit grid: " + row["designator"])
        if row["x"] < 100 or row["y"] < 100:
            errors.append("plan_placement must respect the margin: " + row["designator"])
    if first["components"][0]["x"] == first["components"][1]["x"] and first["components"][0]["y"] == first["components"][1]["y"]:
        errors.append("plan_placement must shift colliding components")
    if not any(note.get("note") == "position_collision_shifted" for note in first["notes"]):
        errors.append("plan_placement must record the collision shift as a note")
    if (first.get("layout") or {}).get("pages", [{}])[0].get("mode") != "cluster_fit":
        errors.append("plan_placement without page sizes must report cluster_fit layout")

    # PDF page fit: schematic Y points up, so PDF top maps to larger schematic Y.
    page_ir = {
        "run_id": "layouttest",
        "source": {"pages": 1, "page_sizes": [{"page": 1, "width": 842.0, "height": 595.0}]},
        "components": [
            {"id": "a", "designator": "R1", "symbol_class": "resistor", "position": {"x": 100, "y": 100},
             "library_binding": binding, "pin_map": pin_map,
             "symbol_bbox": {"x1": -10, "y1": -4, "x2": 10, "y2": 4}},
            {"id": "b", "designator": "R2", "symbol_class": "resistor", "position": {"x": 700, "y": 500},
             "library_binding": binding, "pin_map": pin_map,
             "symbol_bbox": {"x1": -10, "y1": -4, "x2": 10, "y2": 4}},
        ],
    }
    fitted = sch_plan.plan_placement(page_ir)
    rows = {row["designator"]: row for row in fitted["components"]}
    if rows["R1"]["x"] >= rows["R2"]["x"] or rows["R1"]["y"] <= rows["R2"]["y"]:
        errors.append("plan_placement must flip PDF Y into schematic Y-up page coordinates")
    if abs(rows["R1"]["x"] - 140) > 10 or abs(rows["R1"]["y"] - 690) > 10:
        errors.append("plan_placement page fit coordinates off: R1=" + str((rows["R1"]["x"], rows["R1"]["y"])))
    if abs(rows["R2"]["x"] - 970) > 10 or abs(rows["R2"]["y"] - 130) > 10:
        errors.append("plan_placement page fit coordinates off: R2=" + str((rows["R2"]["x"], rows["R2"]["y"])))
    layout = fitted.get("layout") or {}
    if layout.get("coordinate_system") != "schematic_x_right_y_up" or (layout.get("pages") or [{}])[0].get("mode") != "page_fit":
        errors.append("plan_placement must report page_fit layout metadata")

    # Overlap avoidance uses the symbol bounding box, keeping the gap.
    collide = {
        "run_id": "collisiontest",
        "source": {"pages": 1, "page_sizes": [{"page": 1, "width": 842.0, "height": 595.0}]},
        "components": [
            {"id": "c", "designator": "R1", "symbol_class": "resistor", "position": {"x": 100, "y": 100},
             "library_binding": binding, "pin_map": pin_map,
             "symbol_bbox": {"x1": -10, "y1": -4, "x2": 10, "y2": 4}},
            {"id": "d", "designator": "R2", "symbol_class": "resistor", "position": {"x": 100, "y": 100},
             "library_binding": binding, "pin_map": pin_map,
             "symbol_bbox": {"x1": -10, "y1": -4, "x2": 10, "y2": 4}},
        ],
    }
    moved = sch_plan.plan_placement(collide)
    boxes = []
    for row in moved["components"]:
        boxes.append((row["x"] - 10, row["y"] - 4, row["x"] + 10, row["y"] + 4))
    a, b = boxes
    if not (a[2] + sch_plan.COLLISION_GAP <= b[0] or b[2] + sch_plan.COLLISION_GAP <= a[0]
            or a[3] + sch_plan.COLLISION_GAP <= b[1] or b[3] + sch_plan.COLLISION_GAP <= a[1]):
        errors.append("plan_placement must keep COLLISION_GAP between symbol bounding boxes")
    if not any(note.get("note") == "position_collision_shifted" for note in moved["notes"]):
        errors.append("plan_placement must record bbox overlap shift")

    equal = sch_plan.build_pin_map(
        "resistor", "pin1_2", ["1", "2"],
        [{"pinNumber": "1", "pinName": "1"}, {"pinNumber": "2", "pinName": "2"}], table=table,
    )
    if equal.get("map") != {"1": "1", "2": "2"} or equal.get("basis") != "number":
        errors.append("build_pin_map must use number identity when counts match")
    swapped = sch_plan.build_pin_map(
        "diode", "anode_to_cathode_1_to_2", ["1", "2"],
        [{"pinNumber": "1", "pinName": "K"}, {"pinNumber": "2", "pinName": "A"}], table=table,
    )
    if swapped.get("map") != {"1": "2", "2": "1"} or swapped.get("basis") != "semantic_name":
        errors.append("build_pin_map must map diode pins by semantic names only")
    numeric = sch_plan.build_pin_map(
        "led", "anode_to_cathode_1_to_2", ["1", "2"],
        [{"pinNumber": "1", "pinName": "1"}, {"pinNumber": "2", "pinName": "2"}], table=table,
    )
    if numeric.get("map") != {"1": "1", "2": "2"}:
        errors.append("build_pin_map must accept numeric pin names on a polarised symbol")
    unknown = sch_plan.build_pin_map(
        "diode", "anode_to_cathode_1_to_2", ["1", "2"],
        [{"pinNumber": "1", "pinName": "X"}, {"pinNumber": "2", "pinName": "Y"}], table=table,
    )
    if unknown.get("map") or not unknown.get("unresolved"):
        errors.append("build_pin_map must not guess polarity when names are unknown")
    # A polarised class without a role table has no semantic basis: it must stay
    # unresolved instead of falling back to number identity (which would turn a
    # swapped K/A library symbol into a clean-looking 1->1, 2->2 match).
    no_rule = sch_plan.build_pin_map(
        "diode", None, ["1", "2"],
        [{"pinNumber": "1", "pinName": "K"}, {"pinNumber": "2", "pinName": "A"}], table=table,
    )
    if no_rule.get("map") or not no_rule.get("unresolved"):
        errors.append("build_pin_map must not fall back to number identity without a role table")
    unknown_rule = sch_plan.build_pin_map(
        "diode", "no_such_rule", ["1", "2"],
        [{"pinNumber": "1", "pinName": "K"}, {"pinNumber": "2", "pinName": "A"}], table=table,
    )
    if unknown_rule.get("map") or not unknown_rule.get("unresolved"):
        errors.append("build_pin_map must not fall back to number identity for an unknown rule")

    placed = {
        "R1": {"1": {"x": 0, "y": 0, "side": "left"}, "2": {"x": 40, "y": 0, "side": "right"}},
        "R2": {"1": {"x": 200, "y": 0, "side": "left"}, "2": {"x": 240, "y": 0, "side": "right"}},
    }
    maps = {"R1": pin_map, "R2": pin_map}
    wiring = sch_plan.plan_wiring(ir, placed, maps)
    wiring_again = sch_plan.plan_wiring(ir, placed, maps)
    if json.dumps(wiring, sort_keys=True) != json.dumps(wiring_again, sort_keys=True):
        errors.append("plan_wiring is not byte-stable")
    if len(wiring["wires"]) != 2 or len(wiring["labels"]) != 2:
        errors.append("plan_wiring must add one stub and one label per connected pin")
    for wire in wiring["wires"]:
        (ax, ay), (bx, by) = wire["line"]
        if abs(ax - bx) + abs(ay - by) != sch_plan.STUB:
            errors.append("plan_wiring stub length must be " + str(sch_plan.STUB))
    for label in wiring["labels"]:
        if label["rotation"] not in (0, 180):
            errors.append("plan_wiring label rotation must be 0 or 180")
    reasons = sorted(row["reason"] for row in wiring["unwired_pins"])
    if reasons != ["no_net", "no_net"]:
        errors.append("plan_wiring must report unconnected pins as no_net: " + str(reasons))
    if wiring["conflicts"]:
        errors.append("plan_wiring reported unexpected conflicts")

    # Footprint fallback: matches by package only, ignores value, filters class.
    import symbol_resolve

    ctx = {"table": table, "symbol_class": "resistor", "value_token": "",
           "package_token": "0402", "footprint_prefix": "r", "keyword": "R0402"}
    fp_candidates = [
        {"name": "GRM155R71C104KA88", "supplierId": "C100", "symbolUuid": "symC",
         "libraryUuid": "lib", "footprintName": "C0402"},
        {"name": "RES_47K", "supplierId": "C200", "symbolUuid": "symB",
         "libraryUuid": "lib", "footprintName": "R0402_L2.0"},
        {"name": "RES_100K", "supplierId": "C150", "symbolUuid": "symA",
         "libraryUuid": "lib", "footprintName": "R0402"},
    ]
    fp_out = symbol_resolve.select_footprint_candidate(fp_candidates, ctx)
    chosen = fp_out.get("choice") or {}
    if fp_out.get("basis") != "footprint_match" or chosen.get("supplierId") != "C150":
        errors.append("footprint fallback must pick the deterministic same-class R0402 winner: " + str(fp_out))
    custom = symbol_resolve.custom_symbol_spec(
        {"symbol_class": "resistor", "package": "", "pin_count": 2}, table,
    )
    if (custom or {}).get("device_name") != "PDF2SCH_CUSTOM_RESISTOR_2P" or "R" in custom.get("seed_keywords", []):
        errors.append("custom symbol spec must skip package templates and name deterministically")

    # Duplicate designators on one sheet: keep the first, list the rest.
    dup_ir = {
        "run_id": "duptest",
        "components": [
            {"id": "a", "designator": "R1", "symbol_class": "resistor", "position": {"x": 10, "y": 10},
             "library_binding": binding, "pin_map": pin_map},
            {"id": "b", "designator": "R1", "symbol_class": "resistor", "position": {"x": 50, "y": 10},
             "library_binding": binding, "pin_map": pin_map},
        ],
    }
    dup_plan = sch_plan.plan_placement(dup_ir)
    if len(dup_plan["components"]) != 1 or [row.get("reason") for row in dup_plan["unplaceable"]] != ["duplicate_designator_on_page"]:
        errors.append("plan_placement must keep the first same-page designator and list the duplicate")

    # Custom-symbol binding: placeable without an IR pin map, spec propagated.
    custom_binding = {
        "library_uuid": "@project", "device_name": "PDF2SCH_CUSTOM_CAPACITOR_2P",
        "symbol_uuid": "", "supplier_id": "", "source": "custom_symbol",
        "custom_symbol": {"device_name": "PDF2SCH_CUSTOM_CAPACITOR_2P", "symbol_class": "capacitor",
                          "pin_count": 2, "prefix": "C", "package": "", "seed_keywords": ["C0402"]},
    }
    custom_plan = sch_plan.plan_placement({
        "run_id": "customtest",
        "components": [
            {"id": "a", "designator": "C1", "symbol_class": "capacitor", "position": {"x": 10, "y": 10},
             "library_binding": custom_binding, "pin_map": None},
        ],
    })
    custom_rows = custom_plan["components"]
    if len(custom_rows) != 1 or (custom_rows[0].get("custom_symbol") or {}).get("device_name") != "PDF2SCH_CUSTOM_CAPACITOR_2P":
        errors.append("plan_placement must allow custom-symbol bindings and propagate their spec")


def _check_netlist(errors):
    import verify_roundtrip

    sample = (
        "[\nDESIGNATOR\nR1\nPARTTYPE\n10k\nFOOTPRINT\nR0603\n]\n"
        "(\nVCC\nR1-1 10k\nR2-1 10k\n)\n"
    )
    parsed = verify_roundtrip.parse_protel2(sample)
    if parsed["designators"] != ["R1"]:
        errors.append("parse_protel2 designators wrong: " + str(parsed["designators"]))
    if parsed["nets"].get("VCC") != [["R1", "1"], ["R2", "1"]]:
        errors.append("parse_protel2 nets wrong: " + str(parsed["nets"].get("VCC")))
    try:
        verify_roundtrip.parse_protel2("   ")
        errors.append("parse_protel2 must reject an empty netlist")
    except verify_roundtrip.NetlistFormatError:
        pass


def _offline_env():
    """Environment that can never discover a desktop client: LCEDA_PRO_CLI is an
    authoritative override pointing at a nonexistent file."""
    env = os.environ.copy()
    env["LCEDA_PRO_CLI"] = str(Path(tempfile.gettempdir()) / "pdf-sch-offline-no-client" / "lceda-pro.exe")
    env.pop("EASYEDA_PRO_CLI", None)
    return env


def _run(command, cwd=None, env=None):
    return subprocess.run(
        command, cwd=str(cwd or SKILL_DIR), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180, env=env,
    )


def _check_idempotency(errors, out_root):
    python = sys.executable
    pdf = str(FIXTURES_DIR / "case01_simple_rc" / "schematic.pdf")
    env = _offline_env()
    outputs = []
    for tag in ("a", "b"):
        out = out_root / "idempotency" / tag
        commands = [
            [python, str(SKILL_DIR / "scripts" / "pdf_extract.py"), "--pdf", pdf, "--out", str(out / "raw.json")],
            [python, str(SKILL_DIR / "scripts" / "geometry_normalize.py"), "--raw", str(out / "raw.json"), "--out", str(out / "geometry.json")],
            [python, str(SKILL_DIR / "scripts" / "scope_check.py"), "--pdf", pdf, "--raw", str(out / "raw.json"), "--geometry", str(out / "geometry.json"), "--stage", "all", "--out", str(out / "scope_report.json")],
        ]
        for command in commands:
            result = _run(command, cwd=SKILL_DIR.parent, env=env)
            if result.returncode != 0:
                errors.append("idempotency command failed: " + command[1] + " " + result.stderr[:200])
        outputs.append(out)
    for name in ("raw.json", "geometry.json", "scope_report.json"):
        if not (outputs[0] / name).is_file() or not (outputs[1] / name).is_file():
            errors.append("idempotency output missing: " + name)
            continue
        if (outputs[0] / name).read_bytes() != (outputs[1] / name).read_bytes():
            errors.append("non-deterministic output: " + name)


def _check_bad_pdf(errors, out_root):
    out = out_root / "bad"
    bad = str(FIXTURES_DIR / "bad_malformed.pdf")
    result = _run(
        [sys.executable, str(SKILL_DIR / "scripts" / "scope_check.py"), "--pdf", bad, "--stage", "file", "--out", str(out / "scope_report.json")],
        cwd=SKILL_DIR.parent,
        env=_offline_env(),
    )
    if result.returncode != 2:
        errors.append("bad PDF should exit 2, got " + str(result.returncode))
    report = load_json(out / "scope_report.json")
    if not report.get("hard_fail"):
        errors.append("bad PDF report must set hard_fail")
    for name in ("raw.json", "geometry.json", "design_ir.json"):
        if (out / name).exists():
            errors.append("hard failure must not write " + name)


def _fixtures(errors, out_root):
    python = sys.executable
    fixtures_root = out_root / "fixtures"
    env = _offline_env()
    for case in ("case01_simple_rc", "case02_led_series", "case03_ic_decouple", "case02b_prefix_conflict"):
        out = fixtures_root / case
        # Offline golden regression: pin standard-json, pass --offline and point
        # LCEDA_PRO_CLI at a nonexistent path, so the run never opens an editor
        # session and the output is byte-identical on a second run.
        result = _run(
            [
                python, str(SKILL_DIR / "scripts" / "run_case.py"), "--case", case,
                "--backend", "standard-json", "--decision-mode", "auto-first",
                "--offline", "--out", str(out),
            ],
            env=env,
        )
        if result.returncode != 0:
            errors.append(case + " runner failed: " + result.stderr[:300])
            continue
        env_report_path = out / "env.json"
        if env_report_path.is_file() and load_json(env_report_path).get("cli"):
            errors.append(case + " offline fixture must not report a live cli")
        if not (out / "summary.json").is_file():
            errors.append(case + " produced no summary.json")
            continue
        summary = load_json(out / "summary.json")
        golden = summary.get("golden", {})
        if not golden.get("designators", {}).get("match"):
            errors.append(case + " designators do not match golden")
        if not golden.get("nets", {}).get("match"):
            errors.append(case + " nets do not match golden")
        if case == "case02b_prefix_conflict":
            if "C2" not in summary.get("scope_failed_ids", []):
                errors.append("case02b must be out of scope by C2")
            if not summary.get("degraded"):
                errors.append("case02b must be degraded")
            if summary.get("full_auto_pass"):
                errors.append("case02b must not be full_auto_pass")
        else:
            if summary.get("llm_invoked"):
                errors.append(case + " must not invoke a model under auto-first")
            if golden.get("symbols", {}).get("total") != golden.get("symbols", {}).get("correct"):
                errors.append(case + " symbol classes must all be correct")
            if summary.get("b2_pass"):
                errors.append(case + " standard-json must never claim b2_pass")
    result = _run([python, str(SKILL_DIR / "scripts" / "run_case.py"), "--collect", "--out", str(fixtures_root)])
    if result.returncode != 0:
        errors.append("collect failed")
    else:
        summary = load_json(fixtures_root / "summary.json")
        if summary.get("symbol_accuracy", {}).get("total", 0) < 7:
            errors.append("B3 denominator too small: " + str(summary.get("symbol_accuracy")))


def main():
    parser = argparse.ArgumentParser(description="Self-test the skill package")
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--fixtures", action="store_true")
    parser.add_argument("--out", default="", help="artifact directory (default: system temp dir)")
    args = parser.parse_args()
    run_fixtures = bool(args.fixtures)
    if args.out:
        out_root = Path(args.out).expanduser().resolve()
    else:
        out_root = Path(tempfile.gettempdir()).resolve() / "pdf-sch-selftest"
    out_root.mkdir(parents=True, exist_ok=True)

    errors = _check_unit([])
    unit_ok = not errors
    before = len(errors)
    _check_idempotency(errors, out_root)
    idempotent_ok = len(errors) == before
    before = len(errors)
    _check_bad_pdf(errors, out_root)
    bad_pdf_ok = len(errors) == before
    if run_fixtures:
        before = len(errors)
        _fixtures(errors, out_root)
        fixtures_ok = len(errors) == before
    else:
        fixtures_ok = None
    report = {
        "schema_version": SCHEMA_VERSION,
        "ok": not errors,
        "errors": errors,
        "fixtures_run": run_fixtures,
        "checks": {"unit": unit_ok, "idempotency": idempotent_ok, "bad_pdf": bad_pdf_ok, "fixtures": fixtures_ok},
    }
    dump_json(out_root / "report.json", report)
    emit({"ok": not errors, "errors": len(errors), "report": "report.json"})
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
