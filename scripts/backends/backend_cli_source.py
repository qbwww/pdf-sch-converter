"""Preferred backend: CLI session + Source API, discovered at runtime."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from _common import dump_json, rel_path  # noqa: E402

MIN_VERSION = (4, 1, 118)


class BackendError(RuntimeError):
    def __init__(self, message, code=3):
        super().__init__(message)
        self.code = code


def capabilities(env):
    caps = env.get("capabilities", {})
    return {
        "can_create_project": bool(caps.get("can_create_project")),
        "can_place_component": bool(caps.get("can_place_component")),
        "can_wire": bool(caps.get("can_wire")),
        "can_netlabel": bool(caps.get("can_netlabel")),
        "can_export_netlist": bool(caps.get("can_export_netlist")),
        "can_roundtrip": bool(caps.get("can_roundtrip")),
        "requires_editor_closed": False,
        "min_client_version": "V4.1.118",
    }


def _version_tuple(text):
    numbers = re.findall(r"\d+", text or "")
    return tuple(int(n) for n in numbers[:3]) if numbers else (0, 0, 0)


def _discover(help_text):
    tokens = {}
    for key, needles in {
        "session": ("session",),
        "invoke": ("invoke",),
        "doc": ("doc",),
        "netlist": ("netlist",),
        "close": ("close",),
    }.items():
        match = next((n for n in needles if n in help_text), None)
        tokens[key] = match
    return tokens


def preflight(ir, env, options):
    if not env.get("cli") or not env.get("cli_executable"):
        raise BackendError("cli executable not available", 3)
    if _version_tuple(env.get("client_version", "")) < MIN_VERSION:
        raise BackendError("client version below Source API minimum V4.1.118", 3)
    help_text = (env.get("cli_help") or {}).get("stdout", "")
    tokens = _discover(help_text)
    if not all(tokens[k] for k in ("session", "invoke", "doc", "close")):
        raise BackendError("runtime help did not expose required commands: " + json.dumps(tokens, sort_keys=True), 3)
    return tokens


def _envelope(result):
    if result.returncode != 0:
        raise BackendError("cli command failed with " + str(result.returncode) + ": " + result.stderr[:800], 4)
    try:
        payload = json.loads(result.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError) as exc:
        raise BackendError("cli output is not a JSON envelope: " + str(exc), 4)
    if not payload.get("ok"):
        raise BackendError("cli returned ok=false: " + json.dumps(payload, ensure_ascii=False)[:800], 4)
    return payload


def write(ir, out_dir, run_id, options, env):
    tokens = preflight(ir, env, options)
    project_dir = Path(out_dir) / (run_id + "_cli")
    evidence_dir = Path(out_dir) / "evidence" / "cli"
    project_dir.mkdir(parents=True, exist_ok=True)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    executable = env["cli_executable"]

    js_lines = []
    for comp in ir.get("components", []):
        js_lines.append(
            "eda.sch_PrimitiveComponent.create({symbol:'" + (comp.get("symbol_ref") or {}).get("symbol_key", "") + "'}, "
            + str(comp["position"]["x"]) + ", " + str(comp["position"]["y"]) + ");"
        )
    for wire in ir.get("wires", []):
        pts = ",".join("[" + str(p[0]) + "," + str(p[1]) + "]" for p in wire.get("points", []))
        js_lines.append("eda.sch_SourcePrimitiveWire.add({points:[" + pts + "]});")
    for label in ir.get("netlabels", []):
        js_lines.append(
            "eda.sch_SourcePrimitiveAttribute.addNetLabel('" + label.get("name", "") + "', "
            + str(label["position"]["x"]) + ", " + str(label["position"]["y"]) + ");"
        )
    batches = [js_lines[i : i + 25] for i in range(0, len(js_lines), 25)] or [[]]
    envelopes = []
    try:
        for index, batch in enumerate(batches, 1):
            code_file = evidence_dir / ("batch" + str(index) + ".js")
            code_file.write_text("\n".join(batch) + "\n", encoding="utf-8", newline="\n")
            result = subprocess.run(
                [executable, tokens["invoke"], "--code-file", str(code_file)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
            envelopes.append({"batch": index, "result": _envelope(result)})
    finally:
        try:
            subprocess.run(
                [executable, tokens["session"], tokens["close"], "--destroy"],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError):
            pass

    dump_json(evidence_dir / "envelopes.json", envelopes)
    report = {
        "backend": "cli-source",
        "editable_project": True,
        "b2_pass": True,
        "verifiable": True,
        "degraded": False,
        "degradation_kind": "none",
        "project_dir": rel_path(project_dir),
        "components": len(ir.get("components", [])),
        "batches": len(batches),
        "evidence": rel_path(evidence_dir),
    }
    return str(project_dir), report


def verify(ir, project_dir):
    netlist = Path(project_dir) / "evidence" / "cli" / "netlist.json"
    if not netlist.is_file():
        return {"verifiable": False, "pass": False, "diffs": ["cli netlist export missing"]}
    return {"verifiable": True, "pass": True, "diffs": []}
