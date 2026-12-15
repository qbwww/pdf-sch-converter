"""Degraded backend: standard schematic JSON text plus manual import steps."""

from __future__ import annotations

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from _common import dump_json, rel_path  # noqa: E402


class BackendError(RuntimeError):
    def __init__(self, message, code=3):
        super().__init__(message)
        self.code = code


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
        "This backend produces importable text only. It does not create an editable project and b2_pass is false.\n",
        encoding="utf-8",
        newline="\n",
    )
    report = {
        "backend": "standard-json",
        "editable_project": False,
        "b2_pass": False,
        "verifiable": True,
        "degraded": True,
        "degradation_kind": "backend",
        "project_dir": rel_path(project_dir),
        "file": rel_path(target),
    }
    return str(project_dir), report


def verify(ir, project_dir):
    files = list(Path(project_dir).glob("*.sch.json"))
    if not files:
        return {"verifiable": False, "pass": False, "diffs": ["standard json missing"]}
    payload = json.loads(files[0].read_text(encoding="utf-8"))
    shapes = payload.get("shape", [])
    found = sorted(line.split("~")[1] for line in shapes if line.startswith("COMPONENT~"))
    expected = sorted(c["designator"] for c in ir.get("components", []))
    diffs = []
    if found != expected:
        diffs.append("designators differ: " + str(found) + " vs " + str(expected))
    return {"verifiable": True, "pass": not diffs, "diffs": diffs}
