"""Dispatch write backends. Every backend consumes only design_ir.json."""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

from _common import dump_json, emit, fail, load_json, rel_path, resolve_input, resolve_output

BACKEND_DIR = Path(__file__).resolve().parent / "backends"
ORDER = ["cli-source", "eprj3-direct", "standard-json", "ir-only"]
MODULE_NAMES = {
    "cli-source": "backend_cli_source.py",
    "eprj3-direct": "backend_eprj3_direct.py",
    "standard-json": "backend_standard_json.py",
    "ir-only": "backend_ir_only.py",
}


def load_backend(name):
    path = BACKEND_DIR / MODULE_NAMES[name]
    if not path.is_file():
        fail("backend module missing: " + name, 3)
    spec = importlib.util.spec_from_file_location("backend_" + name.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _attempt(name, ir, env, options, out_dir, run_id):
    module = load_backend(name)
    module.preflight(ir, env, options)
    return module.write(ir, out_dir, run_id, options, env)


def main():
    parser = argparse.ArgumentParser(description="Write an editable project candidate")
    parser.add_argument("--ir", required=True)
    parser.add_argument("--env", required=True)
    parser.add_argument("--backend", choices=ORDER + ["auto"], default="auto")
    parser.add_argument("--out", required=True)
    parser.add_argument("--editor-closed", action="store_true")
    parser.add_argument("--run-id", default="run001")
    args = parser.parse_args()

    ir = load_json(resolve_input(args.ir))
    env = load_json(resolve_input(args.env))
    out_dir = resolve_output(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    options = {"editor_closed": args.editor_closed}
    candidates = ORDER if args.backend == "auto" else [args.backend]
    skipped = []
    project_dir, report = None, None

    for name in candidates:
        try:
            project_dir, report = _attempt(name, ir, env, options, out_dir, args.run_id)
            break
        except Exception as exc:
            code = getattr(exc, "code", 3)
            skipped.append({"backend": name, "code": code, "reason": str(exc)[:500]})

    if project_dir is None:
        dump_json(
            out_dir / "backend_report.json",
            {
                "backend": "none",
                "editable_project": False,
                "b2_pass": False,
                "verifiable": False,
                "degraded": True,
                "degradation_kind": "backend",
                "skipped": skipped,
            },
        )
        fail("no backend available: " + str(skipped), 3)

    for key in ("project_dir", "file", "evidence", "validator"):
        if key in report:
            report[key] = rel_path(report[key])
    report["skipped"] = skipped
    report["requested_backend"] = args.backend
    report["degraded"] = bool(skipped) or bool(report.get("degraded"))
    if skipped:
        report["degradation_kind"] = "backend"
    dump_json(out_dir / "backend_report.json", report)
    emit(
        {
            "ok": True,
            "out": str(out_dir / "backend_report.json"),
            "backend": report["backend"],
            "degraded": report["degraded"],
            "b2_pass": report["b2_pass"],
            "skipped": len(skipped),
        }
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
