"""Self-test and fixture regression. Uses real fixtures, no simulated data."""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys

from _common import (
    DESIGNATOR_PATTERN,
    DESIGNATOR_RE,
    FIXTURES_DIR,
    NC_TOLERANCE_UNITS,
    RULE_VERSION,
    SKILL_DIR,
    VALUE_PATTERNS,
    VALUE_RES,
    dump_json,
    emit,
    load_json,
    rel_path,
    symbol_table_coverage,
)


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

    # md budget covers declaration docs only; evidence/*.md are runtime artifacts.
    md_files = [p for p in SKILL_DIR.rglob("*.md") if "out" not in p.parts and "evidence" not in p.parts]
    if len(md_files) > 10:
        errors.append("md file count " + str(len(md_files)) + " exceeds 10")
    for path in SKILL_DIR.rglob("*"):
        if not path.is_file() or "out" in path.parts or "evidence" in path.parts:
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
    return errors


def _run(command, cwd=None):
    return subprocess.run(
        command, cwd=str(cwd or SKILL_DIR), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180,
    )


def _check_idempotency(errors):
    python = sys.executable
    pdf = str(FIXTURES_DIR / "case01_simple_rc" / "schematic.pdf")
    outputs = []
    for tag in ("a", "b"):
        out = SKILL_DIR / "out" / "selftest" / tag
        commands = [
            [python, str(SKILL_DIR / "scripts" / "pdf_extract.py"), "--pdf", pdf, "--out", str(out / "raw.json")],
            [python, str(SKILL_DIR / "scripts" / "geometry_normalize.py"), "--raw", str(out / "raw.json"), "--out", str(out / "geometry.json")],
            [python, str(SKILL_DIR / "scripts" / "scope_check.py"), "--pdf", pdf, "--raw", str(out / "raw.json"), "--geometry", str(out / "geometry.json"), "--stage", "all", "--out", str(out / "scope_report.json")],
        ]
        for command in commands:
            result = _run(command, cwd=SKILL_DIR.parent)
            if result.returncode != 0:
                errors.append("idempotency command failed: " + command[1] + " " + result.stderr[:200])
        outputs.append(out)
    for name in ("raw.json", "geometry.json", "scope_report.json"):
        left = (outputs[0] / name).read_bytes()
        right = (outputs[1] / name).read_bytes()
        if left != right:
            errors.append("non-deterministic output: " + name)


def _check_bad_pdf(errors):
    out = SKILL_DIR / "out" / "selftest" / "bad"
    bad = str(FIXTURES_DIR / "bad_malformed.pdf")
    result = _run(
        [sys.executable, str(SKILL_DIR / "scripts" / "scope_check.py"), "--pdf", bad, "--stage", "file", "--out", str(out / "scope_report.json")],
        cwd=SKILL_DIR.parent,
    )
    if result.returncode != 2:
        errors.append("bad PDF should exit 2, got " + str(result.returncode))
    report = load_json(out / "scope_report.json")
    if not report.get("hard_fail"):
        errors.append("bad PDF report must set hard_fail")
    for name in ("raw.json", "geometry.json", "design_ir.json"):
        if (out / name).exists():
            errors.append("hard failure must not write " + name)


def _fixtures(errors):
    python = sys.executable
    for case in ("case01_simple_rc", "case02_led_series", "case03_ic_decouple", "case02b_prefix_conflict"):
        out = SKILL_DIR / "out" / "selftest_fixtures" / case
        result = _run(
            [
                python, str(SKILL_DIR / "scripts" / "run_case.py"), "--case", case,
                "--backend", "auto", "--decision-mode", "auto-first", "--out", str(out),
            ]
        )
        if result.returncode != 0:
            errors.append(case + " runner failed: " + result.stderr[:300])
            continue
        evidence_case = SKILL_DIR / "evidence" / case
        evidence_case.mkdir(parents=True, exist_ok=True)
        for name in ("scope_report.json", "backend_report.json", "verify_report.json", "llm_decisions.json", "commands.json", "summary.json"):
            source = out / name
            if source.is_file():
                shutil.copyfile(source, evidence_case / name)
        review_source = out / "review" / "review.md"
        if review_source.is_file():
            shutil.copyfile(review_source, evidence_case / "review.md")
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
    evidence_root = SKILL_DIR / "evidence"
    result = _run([python, str(SKILL_DIR / "scripts" / "run_case.py"), "--collect", "--out", str(evidence_root)])
    if result.returncode != 0:
        errors.append("collect failed")
    else:
        summary = load_json(evidence_root / "summary.json")
        if summary.get("symbol_accuracy", {}).get("total", 0) < 7:
            errors.append("B3 denominator too small: " + str(summary.get("symbol_accuracy")))


def main():
    parser = argparse.ArgumentParser(description="Self-test the skill package")
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--fixtures", action="store_true")
    args = parser.parse_args()
    run_fixtures = args.fixtures
    errors = _check_unit([])
    _check_idempotency(errors)
    _check_bad_pdf(errors)
    if run_fixtures:
        _fixtures(errors)
    report = {"ok": not errors, "errors": errors, "fixtures_run": run_fixtures}
    target = dump_json(SKILL_DIR / "out" / "selftest" / "report.json", report)
    emit({"ok": not errors, "errors": len(errors), "report": rel_path(target)})
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
