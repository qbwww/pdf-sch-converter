"""Degraded backend: standard schematic JSON text plus manual import steps.

This backend never re-reads its own output and never claims B2: write_ok is
True (the text file was produced), verifiable is False, and b2_pass is left to
verify_report.json.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class BackendError(RuntimeError):
    def __init__(self, message, code=3, kind="unavailable", phase="preflight", detail=None):
        super().__init__(message)
        self.code = code
        self.kind = kind
        self.phase = phase
        self.detail = detail


def capabilities(env):
    return {
        "can_create_project": False,
        "can_place_component": False,
        "can_wire": False,
        "can_netlabel": False,
        "can_export_netlist": False,
        "can_roundtrip": False,
        "requires_editor_closed": False,
        "min_client_version": "",
    }


def preflight(ir, env, options):
    return {"standard_json": True}


def _shape_lines(ir):
    shapes = []
    for comp in ir.get("components", []):
        shapes.append("COMPONENT~" + comp.get("designator", "") + "~" + (comp.get("symbol_ref") or {}).get("symbol_key", ""))
        for pin in comp.get("pins", []):
            shapes.append("PIN~" + comp.get("designator", "") + "~" + pin.get("number", ""))
    for wire in ir.get("wires", []):
        shapes.append("WIRE~" + wire.get("net", "") + "~" + ",".join(str(v) for p in wire.get("points", []) for v in p))
    for label in ir.get("netlabels", []):
        shapes.append("NETLABEL~" + label.get("name", ""))
    return shapes


def write(ir, out_dir, run_id, options, env):
    preflight(ir, env, options)
    project_dir = Path(out_dir) / (run_id + "_standard")
    project_dir.mkdir(parents=True, exist_ok=True)
    target = project_dir / (run_id + ".sch.json")
    payload = {"head": {"docType": "SCH"}, "shape": _shape_lines(ir)}
    target.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8", newline="\n")
    (project_dir / "IMPORT_STEPS.txt").write_text(
        "Open JLCEDA Pro, choose File > Import > Standard Schematic JSON, select the .sch.json file, then save as .eprj3.\n"
        "This backend produces importable text only. It does not create an editable project and is not verifiable.\n",
        encoding="utf-8",
        newline="\n",
    )
    report = {
        "schema_version": "1.1",
        "backend": "standard-json",
        "editable_project": False,
        "write_ok": True,
        "b2_pass": None,
        "b2_pass_authority": "verify_report.json",
        "verifiable": False,
        "degraded": True,
        "degradation_kind": "backend",
        "relative_to": "out_dir",
        "project_dir": run_id + "_standard",
        "file": run_id + "_standard/" + run_id + ".sch.json",
        "skipped": [],
    }
    return str(project_dir), report
