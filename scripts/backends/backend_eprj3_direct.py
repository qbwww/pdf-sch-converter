"""Fallback backend: generate .eprj3 log source and run the official validator."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from _common import dump_json, rel_path  # noqa: E402


class BackendError(RuntimeError):
    def __init__(self, message, code=3):
        super().__init__(message)
        self.code = code


CLIENT_VALUE = "pdf-sch-converter"


def capabilities(env):
    return {
        "can_create_project": True,
        "can_place_component": True,
        "can_wire": True,
        "can_netlabel": True,
        "can_export_netlist": True,
        "can_roundtrip": True,
        "requires_editor_closed": True,
        "min_client_version": "V4.1.70",
    }


def preflight(ir, env, options):
    if not env.get("node") or not env.get("node_validator_available"):
        raise BackendError("node or official validator not available", 3)
    if not options.get("editor_closed"):
        raise BackendError("editor must be closed before writing .eprj3 (pass --editor-closed)", 3)
    return {"validator": env.get("validator_path", "")}


def _line(kind, item_id, ticket, payload):
    outer = json.dumps({"type": kind, "id": item_id, "ticket": ticket, "client": CLIENT_VALUE}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    inner = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return outer + "||" + inner + "|\n"


def _esch2(ir):
    lines = [
        _line("DOCHEAD", "", 0, {"docType": "SCH_PAGE", "editorVersion": "11.1"}),
        _line("CANVAS", "", 1, {"originX": 0, "originY": 0}),
    ]
    ticket = 2
    for comp in ir.get("components", []):
        ref = comp.get("symbol_ref") or {}
        lines.append(
            _line(
                "COMPONENT",
                comp.get("id", ""),
                ticket,
                {
                    "designator": comp.get("designator", ""),
                    "name": ref.get("symbol_key", ""),
                    "x": comp.get("position", {}).get("x", 0),
                    "y": comp.get("position", {}).get("y", 0),
                    "rotation": comp.get("rotation", 0),
                },
            )
        )
        ticket += 1
    for wire in ir.get("wires", []):
        lines.append(_line("LINE", wire.get("id", ""), ticket, {"points": wire.get("points", []), "net": wire.get("net", "")}))
        ticket += 1
    for label in ir.get("netlabels", []):
        lines.append(
            _line(
                "NETLABEL",
                label.get("id", ""),
                ticket,
                {"name": label.get("name", ""), "x": label["position"]["x"], "y": label["position"]["y"]},
            )
        )
        ticket += 1
    return "".join(lines)


def write(ir, out_dir, run_id, options, env):
    preflight(ir, env, options)
    project_dir = Path(out_dir) / (run_id + ".eprj3")
    page_dir = project_dir / "sch" / "page1"
    page_dir.mkdir(parents=True, exist_ok=True)
    dump_json(project_dir / "index.json", {"name": run_id, "pages": ["page1"], "client": CLIENT_VALUE})
    source = page_dir / "page1.esch2"
    source.write_text(_esch2(ir), encoding="utf-8", newline="\n")

    validator = env.get("validator_path", "")
    validate_report = {"ok": False, "validator": validator, "raw": ""}
    result = subprocess.run(
        ["node", validator, str(source), "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    validate_report["raw"] = result.stdout[:4000] + result.stderr[:2000]
    try:
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        validate_report["ok"] = bool(payload.get("ok"))
    except (ValueError, IndexError):
        validate_report["ok"] = False
    dump_json(Path(out_dir) / "validate_report.json", validate_report)
    if not validate_report["ok"]:
        raise BackendError("official validator rejected generated source: " + validate_report["raw"][:800], 1)

    report = {
        "backend": "eprj3-direct",
        "editable_project": True,
        "b2_pass": True,
        "verifiable": True,
        "degraded": False,
        "degradation_kind": "none",
        "project_dir": rel_path(project_dir),
        "validator": rel_path(validator),
    }
    return str(project_dir), report


def verify(ir, project_dir):
    source = Path(project_dir) / "sch" / "page1" / "page1.esch2"
    if not source.is_file():
        return {"verifiable": False, "pass": False, "diffs": ["source file missing"]}
    designators = []
    nets = []
    for line in source.read_text(encoding="utf-8").splitlines():
        if "||" not in line:
            continue
        outer, inner = line.split("||", 1)
        try:
            payload = json.loads(inner.rstrip("|"))
            meta = json.loads(outer)
        except ValueError:
            continue
        if meta.get("type") == "COMPONENT":
            designators.append(payload.get("designator", ""))
        if meta.get("type") == "LINE" and payload.get("net"):
            nets.append(payload["net"])
    expected = sorted(c["designator"] for c in ir.get("components", []))
    diffs = []
    if sorted(designators) != expected:
        diffs.append("designators differ: " + str(sorted(designators)) + " vs " + str(expected))
    return {"verifiable": True, "pass": not diffs, "diffs": diffs, "nets": sorted(set(nets))}
