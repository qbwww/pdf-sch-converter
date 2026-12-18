"""Roundtrip verification against an independently exported netlist.

Only the cli-source backend is verifiable: it writes a real project and reads
back the netlist the editor itself exported (Protel2). The other backends do
not re-read their own output files; they report verifiable=false.

b2_pass is computed here and nowhere else:
    b2_pass = backend_report.write_ok and verifiable and pass
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

from _common import dump_json, emit, load_json, resolve_input, resolve_output

BACKEND_DIR = Path(__file__).resolve().parent / "backends"
MODULE_NAMES = {
    "cli-source": "backend_cli_source.py",
    "standard-json": "backend_standard_json.py",
    "ir-only": "backend_ir_only.py",
}
SCHEMA_VERSION = "1.1"


class NetlistFormatError(ValueError):
    """Raised when the exported netlist is empty or not parseable."""


def parse_protel2(text):
    """Parse a Protel2 netlist text into designators / parts / nets."""
    if not isinstance(text, str):
        raise NetlistFormatError("netlist_empty")
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if len("".join(normalized.split())) < 16:
        raise NetlistFormatError("netlist_empty")
    lines = normalized.split("\n")
    count = len(lines)
    designators = []
    parts = {}
    nets = {}
    index = 0

    def next_non_empty(start):
        while start < count and not lines[start].strip():
            start += 1
        return start

    while index < count:
        line = lines[index].strip()
        if line == "[":
            index += 1
            current = {"designator": "", "parttype": "", "footprint": ""}
            closed = False
            while index < count:
                row = lines[index].strip()
                index += 1
                if row == "]":
                    closed = True
                    break
                if row in ("DESIGNATOR", "PARTTYPE", "FOOTPRINT"):
                    index = next_non_empty(index)
                    if index < count:
                        current[row.lower()] = lines[index].strip()
                        index += 1
            if not closed:
                raise NetlistFormatError("netlist_unreadable: unterminated component block")
            if not current["designator"]:
                raise NetlistFormatError("netlist_unreadable: component block without DESIGNATOR")
            designators.append(current["designator"])
            parts[current["designator"]] = {
                "parttype": current["parttype"],
                "footprint": current["footprint"],
            }
            continue
        if line == "(":
            index += 1
            index = next_non_empty(index)
            if index >= count:
                raise NetlistFormatError("netlist_unreadable: net block without a name")
            net_name = lines[index].strip()
            index += 1
            members = []
            closed = False
            while index < count:
                row = lines[index].strip()
                index += 1
                if row == ")":
                    closed = True
                    break
                if not row:
                    continue
                token = row.split()[0]
                if "-" not in token:
                    raise NetlistFormatError("netlist_unreadable: net member without '-'")
                ref, pin = token.split("-", 1)
                members.append([ref, pin])
            if not closed:
                raise NetlistFormatError("netlist_unreadable: unterminated net block")
            nets.setdefault(net_name, []).extend(members)
            continue
        index += 1

    for name in list(nets):
        nets[name] = sorted({(ref, pin) for ref, pin in nets[name]})
        nets[name] = [[ref, pin] for ref, pin in nets[name]]
    designators = sorted(designators)
    return {"designators": designators, "parts": parts, "nets": nets}


def expected_from_ir(ir):
    """Expected designators and nets (nets mapped through each pin_map)."""
    components = {comp.get("id", ""): comp for comp in ir.get("components", [])}
    designators = sorted(str(comp.get("designator", "")) for comp in ir.get("components", []))
    nets = {}
    unmapped = []
    for net in ir.get("nets", []):
        name = str(net.get("name", ""))
        bucket = nets.setdefault(name, [])
        for member in net.get("members", []):
            comp = components.get(member.get("component_id", ""), {})
            designator = str(comp.get("designator", ""))
            pin_map = comp.get("pin_map") if isinstance(comp.get("pin_map"), dict) else {}
            mapping = (pin_map or {}).get("map") or {}
            lib_pin = mapping.get(str(member.get("pin", "")))
            if lib_pin is None:
                unmapped.append({"net": name, "ref": designator, "pin": str(member.get("pin", ""))})
                continue
            bucket.append((designator, str(lib_pin)))
    result = {}
    for name, members in sorted(nets.items()):
        result[name] = [[ref, pin] for ref, pin in sorted(set(members))]
    return {"designators": designators, "nets": result}, unmapped


def compare(expected, actual, unmapped=None):
    """Deterministic set/membership diff between expected and actual netlists."""
    diffs = []
    expected_designators = set(expected.get("designators", []))
    actual_designators = set(actual.get("designators", []))
    for ref in sorted(expected_designators - actual_designators):
        diffs.append({"kind": "designator_missing", "ref": ref})
    for ref in sorted(actual_designators - expected_designators):
        diffs.append({"kind": "designator_extra", "ref": ref})

    expected_nets = expected.get("nets", {})
    actual_nets = actual.get("nets", {})
    for name in sorted(set(expected_nets) | set(actual_nets)):
        if name not in actual_nets:
            diffs.append({"kind": "net_missing", "net": name,
                          "expected": expected_nets.get(name, []), "actual": []})
            continue
        if name not in expected_nets:
            diffs.append({"kind": "net_extra", "net": name, "expected": [], "actual": actual_nets.get(name, [])})
            continue
        expected_members = {(ref, pin) for ref, pin in expected_nets.get(name, [])}
        actual_members = {(ref, pin) for ref, pin in actual_nets.get(name, [])}
        for ref, pin in sorted(expected_members - actual_members):
            diffs.append({"kind": "pin_missing", "net": name, "ref": ref, "pin": pin})
        for ref, pin in sorted(actual_members - expected_members):
            diffs.append({"kind": "pin_extra", "net": name, "ref": ref, "pin": pin})
    for row in unmapped or []:
        diffs.append({"kind": "pin_missing", "net": row["net"], "ref": row["ref"], "pin": row["pin"],
                      "note": "pin_unmapped"})
    return diffs


def _load_backend_module(name):
    path = BACKEND_DIR / MODULE_NAMES[name]
    spec = importlib.util.spec_from_file_location("verify_" + name.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    parser = argparse.ArgumentParser(description="Verify the written project against design_ir")
    parser.add_argument("--ir", required=True)
    parser.add_argument("--backend-report", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-id", default="run001")
    args = parser.parse_args()

    ir = load_json(resolve_input(args.ir))
    backend_report_path = resolve_input(args.backend_report)
    backend_report = load_json(backend_report_path)
    out_dir = backend_report_path.parent
    backend = backend_report.get("backend", "none")
    write_ok = bool(backend_report.get("write_ok"))
    verifiable = False
    checks = {"format_validate": bool((backend_report.get("format_validate") or {}).get("ok", False))
              if (backend_report.get("format_validate") or {}).get("attempted") else None}
    source = None
    diffs = []
    expected, unmapped = expected_from_ir(ir)
    actual = {"designators": [], "nets": {}}

    if backend in MODULE_NAMES and backend == "cli-source" and (backend_report.get("project_dir") or backend_report.get("netlist_file")):
        module = _load_backend_module(backend)
        result = module.verify(ir, out_dir, backend_report)
        verifiable = bool(result.get("verifiable"))
        diffs = list(result.get("diffs", []))
        source = result.get("source")
        actual = result.get("actual", actual)
        if verifiable:
            diffs = diffs + compare(expected, actual, unmapped)
            # Honest boundaries: components left out of the project (duplicate
            # same-page designators, unbound parts) and dense-page components
            # whose pin geometry was never extracted cannot be certified by the
            # netlist readback even when the exported designator set matches.
            for row in (backend_report.get("placement") or {}).get("unplaceable", []):
                diffs.append({
                    "kind": "component_unplaced",
                    "ref": row.get("designator", ""),
                    "page": row.get("page"),
                    "reason": row.get("reason", ""),
                })
            dense_count = sum(
                1 for comp in ir.get("components", [])
                if comp.get("pin_geometry") == "unresolved_dense"
            )
            if dense_count:
                diffs.append({
                    "kind": "pin_geometry_unresolved",
                    "ref": "unresolved_dense",
                    "detail": str(dense_count) + " dense-page components have no extracted pin geometry; "
                              "their connectivity is not verified by the netlist readback",
                })
        if isinstance(result.get("checks"), dict):
            checks.update(result["checks"])
        format_gate = backend_report.get("format_validate") or {}
        if format_gate.get("attempted"):
            checks["format_validate"] = bool(format_gate.get("ok"))
            if not checks["format_validate"]:
                diffs.append({"kind": "format_validate_failed", "detail": format_gate.get("summary", "")})
    else:
        diffs = [{"kind": "backend_unverifiable", "reason": "backend " + str(backend) + " has no independent readback"}]

    passed = bool(verifiable and not diffs)
    b2_pass = bool(write_ok and verifiable and passed)
    report = {
        "schema_version": SCHEMA_VERSION,
        "run_id": args.run_id,
        "backend": backend,
        "verifiable": verifiable,
        "pass": passed,
        "b2_pass": b2_pass,
        "write_ok": write_ok,
        "source": source,
        "checks": checks,
        "expected": expected,
        "actual": actual,
        "diffs": diffs,
    }
    target = dump_json(resolve_output(args.out), report)
    emit({"ok": True, "out": str(target), "verifiable": verifiable, "pass": passed, "b2_pass": b2_pass,
          "diffs": len(diffs)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
