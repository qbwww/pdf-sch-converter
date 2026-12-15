"""Dispatch write backends. Every backend consumes only design_ir.json.

The design_ir contract is validated here as well as at the end of ir_build:
a violation is a fatal program error (exit 5), never a degradation.

Failure classification (see references/write-backends.md):
  code 3 unavailable / binding_unresolved -> auto chain tries the next backend
  code 4 interface / timeout              -> auto chain tries the next backend
  code 5 ir_invalid / program             -> fatal, chain stops, exit 5
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
import traceback
from pathlib import Path

from _common import (
    IRContractError,
    dump_json,
    emit,
    fail,
    load_json,
    resolve_input,
    resolve_output,
    scrub_paths,
    validate_ir,
)

BACKEND_DIR = Path(__file__).resolve().parent / "backends"
ORDER = ["cli-source", "standard-json", "ir-only"]
MODULE_NAMES = {
    "cli-source": "backend_cli_source.py",
    "standard-json": "backend_standard_json.py",
    "ir-only": "backend_ir_only.py",
}
SCHEMA_VERSION = "1.1"


def load_backend(name):
    path = BACKEND_DIR / MODULE_NAMES[name]
    if not path.is_file():
        fail("backend module missing: " + name, 3)
    spec = importlib.util.spec_from_file_location("backend_" + name.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _base_report(requested, skipped):
    return {
        "schema_version": SCHEMA_VERSION,
        "backend": "none",
        "requested_backend": requested,
        "write_ok": False,
        "editable_project": False,
        "b2_pass": None,
        "b2_pass_authority": "verify_report.json",
        "verifiable": False,
        "degraded": True,
        "degradation_kind": "backend",
        "relative_to": "out_dir",
        "skipped": skipped,
    }


def main():
    parser = argparse.ArgumentParser(description="Write an editable project candidate")
    parser.add_argument("--ir", required=True)
    parser.add_argument("--env", required=True)
    parser.add_argument("--backend", choices=ORDER + ["auto"], default="auto")
    parser.add_argument("--out", required=True)
    parser.add_argument("--editor-closed", action="store_true")
    parser.add_argument("--no-format-validate", action="store_true")
    parser.add_argument("--run-id", default="run001")
    args = parser.parse_args()

    ir = load_json(resolve_input(args.ir))
    env = load_json(resolve_input(args.env))
    out_dir = resolve_output(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    options = {
        "editor_closed": args.editor_closed,
        "format_validate": not args.no_format_validate,
    }
    candidates = ORDER if args.backend == "auto" else [args.backend]
    skipped = []
    project_dir, report = None, None
    fatal_code = 0

    try:
        validate_ir(ir)
    except IRContractError as exc:
        report = _base_report(args.backend, skipped)
        report["degradation_kind"] = "ir_invalid"
        report["error"] = {"code": 5, "kind": "ir_invalid", "reason": scrub_paths(str(exc))[:300]}
        dump_json(out_dir / "backend_report.json", report)
        emit({"ok": False, "out": str(out_dir / "backend_report.json"), "backend": "none",
              "skipped": 0, "fatal": 5, "kind": "ir_invalid", "reason": scrub_paths(str(exc))[:300]})
        return 5

    for name in candidates:
        module = load_backend(name)
        error_cls = getattr(module, "BackendError", None)
        try:
            module.preflight(ir, env, options)
            project_dir, report = module.write(ir, out_dir, args.run_id, options, env)
            break
        except Exception as exc:  # noqa: BLE001 - classification below decides
            if error_cls is not None and isinstance(exc, error_cls):
                code = int(getattr(exc, "code", 3))
                skipped.append(
                    {
                        "backend": name,
                        "code": code,
                        "kind": getattr(exc, "kind", "unavailable"),
                        "phase": getattr(exc, "phase", "preflight"),
                        "reason": scrub_paths(str(exc))[:300],
                        "detail": scrub_paths(getattr(exc, "detail", ""))[:300],
                    }
                )
                if code == 5:
                    fatal_code = 5
                    break
            else:
                skipped.append(
                    {
                        "backend": name,
                        "code": 5,
                        "kind": "program",
                        "phase": "write",
                        "exception": type(exc).__name__,
                        "reason": scrub_paths(str(exc))[:300],
                        "trace_tail": scrub_paths(traceback.format_exc())[-600:],
                    }
                )
                fatal_code = 5
                break

    if project_dir is None:
        report = _base_report(args.backend, skipped)
        if fatal_code == 5:
            report["degradation_kind"] = "program"
        dump_json(out_dir / "backend_report.json", report)
        emit({"ok": False, "out": str(out_dir / "backend_report.json"), "backend": "none",
              "skipped": len(skipped), "fatal": fatal_code})
        return fatal_code or 3

    report["skipped"] = skipped
    report["requested_backend"] = args.backend
    report["degraded"] = bool(skipped) or bool(report.get("degraded"))
    if skipped:
        report["degradation_kind"] = "backend"
    dump_json(out_dir / "backend_report.json", report)
    emit({"ok": True, "out": str(out_dir / "backend_report.json"), "backend": report["backend"],
          "degraded": report["degraded"], "write_ok": report.get("write_ok"),
          "b2_pass_authority": report.get("b2_pass_authority"), "skipped": len(skipped)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
