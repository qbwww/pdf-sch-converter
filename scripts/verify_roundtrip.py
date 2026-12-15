"""Roundtrip verification: deterministic set and membership comparison."""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

from _common import dump_json, emit, fail, load_json, resolve_input, resolve_output

BACKEND_DIR = Path(__file__).resolve().parent / "backends"
MODULE_NAMES = {
    "cli-source": "backend_cli_source.py",
    "eprj3-direct": "backend_eprj3_direct.py",
    "standard-json": "backend_standard_json.py",
    "ir-only": "backend_ir_only.py",
}


def _verify(name, ir, project_dir):
    path = BACKEND_DIR / MODULE_NAMES[name]
    spec = importlib.util.spec_from_file_location("verify_" + name.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.verify(ir, project_dir)


def main():
    parser = argparse.ArgumentParser(description="Verify generated project against IR")
    parser.add_argument("--ir", required=True)
    parser.add_argument("--backend-report", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-id", default="run001")
    args = parser.parse_args()
    ir = load_json(resolve_input(args.ir))
    backend_report = load_json(resolve_input(args.backend_report))
    backend = backend_report.get("backend", "ir-only")
    project_dir = backend_report.get("project_dir", "")
    if project_dir and not Path(project_dir).is_absolute():
        project_dir = str(resolve_output(project_dir))
    diffs = []
    try:
        if backend in MODULE_NAMES and project_dir:
            result = _verify(backend, ir, project_dir)
            diffs = list(result.get("diffs", []))
            verifiable = bool(result.get("verifiable"))
        else:
            verifiable = False
    except Exception as exc:
        verifiable = False
        diffs = ["verification failed: " + str(exc)[:500]]

    expected_designators = sorted(c.get("designator", "") for c in ir.get("components", []))
    expected_nets = sorted(n.get("name", "") for n in ir.get("nets", []))
    report = {
        "schema_version": "1.0",
        "run_id": args.run_id,
        "backend": backend,
        "verifiable": verifiable,
        "pass": bool(verifiable and not diffs),
        "diffs": diffs,
        "expected_designators": expected_designators,
        "expected_nets": expected_nets,
        "b2_pass": bool(backend_report.get("b2_pass")) and bool(verifiable and not diffs),
    }
    target = dump_json(resolve_output(args.out), report)
    emit({"ok": True, "out": str(target), "verifiable": verifiable, "pass": report["pass"], "diffs": len(diffs)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
