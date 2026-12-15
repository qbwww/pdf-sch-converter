"""Final fallback: export IR and a manual import checklist. Never claims B2."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from _common import dump_json  # noqa: E402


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
    return {"always_available": True}


def write(ir, out_dir, run_id, options, env):
    preflight(ir, env, options)
    project_dir = Path(out_dir) / (run_id + "_ir_only")
    project_dir.mkdir(parents=True, exist_ok=True)
    dump_json(project_dir / "design_ir.json", ir)
    dump_json(
        project_dir / "manual_import.json",
        {
            "components": [
                {"designator": c.get("designator", ""), "symbol": (c.get("symbol_ref") or {}).get("symbol_key", "")}
                for c in ir.get("components", [])
            ],
            "nets": ir.get("nets", []),
            "note": "No editable project was generated. B2 is NOT PASS.",
        },
    )
    report = {
        "schema_version": "1.1",
        "backend": "ir-only",
        "editable_project": False,
        "write_ok": True,
        "b2_pass": None,
        "b2_pass_authority": "verify_report.json",
        "verifiable": False,
        "degraded": True,
        "degradation_kind": "backend",
        "relative_to": "out_dir",
        "project_dir": run_id + "_ir_only",
        "skipped": [],
    }
    return str(project_dir), report
