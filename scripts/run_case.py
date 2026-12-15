"""Reproducible case runner and evidence aggregator (non-interactive)."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile

from _common import SKILL_DIR, TESTS_DIR, dump_json, emit, fail, load_json, resolve_output, scrub_paths

CASES = TESTS_DIR / "cases.json"
FULL_AUTO_CASES = ["case01_simple_rc", "case02_led_series", "case03_ic_decouple"]
SCHEMA_VERSION = "1.1"


def _script(name):
    return "scripts/" + name


def _sanitize(text):
    return scrub_paths(text)


def _run(command, cwd=SKILL_DIR, env=None, record=None, timeout=180):
    result = subprocess.run(
        command,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=timeout,
    )
    if record is not None:
        record.append(
            {
                "command": _sanitize(" ".join(command)),
                "exit_code": result.returncode,
                "stdout": _sanitize(result.stdout.strip())[-1200:],
                "stderr": _sanitize(result.stderr.strip())[-1200:],
            }
        )
    return result


def _compare(ir, golden):
    actual_designators = sorted(c["designator"] for c in ir.get("components", []))
    expected_designators = sorted(golden.get("designators", []))
    actual_nets = sorted(set(n["name"] for n in ir.get("nets", [])))
    expected_nets = sorted(set(golden.get("nets", [])))
    correct = 0
    total = len(golden.get("symbol_classes", {}))
    for ref, expected_class in golden.get("symbol_classes", {}).items():
        match = next((c for c in ir.get("components", []) if c["designator"] == ref), None)
        if match and match["symbol_class"] == expected_class:
            correct += 1
    symbol_accuracy = correct / total if total else 0.0
    return {
        "designators": {"expected": expected_designators, "actual": actual_designators, "match": actual_designators == expected_designators},
        "nets": {"expected": expected_nets, "actual": actual_nets, "match": actual_nets == expected_nets},
        "symbols": {"correct": correct, "total": total, "accuracy": round(symbol_accuracy, 4)},
        "golden_match": actual_designators == expected_designators and actual_nets == expected_nets and symbol_accuracy >= 0.95,
    }


def _pipeline(case, config, out_dir, backend, decision_mode, run_id, editor_closed, records, offline=False):
    """Run every stage. Exit 3 from the write stage is a degradation (continue to
    verify/review); exit 5 is fatal and stops the chain."""
    python = sys.executable
    pdf = config["pdf"]
    scope_file = "scope_report.json"
    file_stage = _run(
        [python, _script("scope_check.py"), "--pdf", pdf, "--stage", "file", "--out", str(out_dir / "scope_file.json")],
        record=records,
    )
    if file_stage.returncode == 2:
        return {"hard_fail": True, "failed_ids": ["file_stage"]}, file_stage.returncode

    pre_steps = [
        [python, _script("probe_env.py"), "--out", str(out_dir / "env.json")],
        [python, _script("pdf_extract.py"), "--pdf", pdf, "--out", str(out_dir / "raw.json"), "--run-id", run_id],
        [python, _script("geometry_normalize.py"), "--raw", str(out_dir / "raw.json"), "--out", str(out_dir / "geometry.json"), "--run-id", run_id],
        [
            python, _script("scope_check.py"), "--pdf", pdf, "--raw", str(out_dir / "raw.json"),
            "--geometry", str(out_dir / "geometry.json"), "--env", str(out_dir / "env.json"),
            "--stage", "all", "--out", str(out_dir / scope_file),
        ],
    ]
    for step in pre_steps:
        result = _run(step, record=records)
        if result.returncode != 0:
            return {"step_failed": step[1], "exit_code": result.returncode}, result.returncode

    env_path = out_dir / "env.json"
    env = load_json(env_path) if env_path.is_file() else {}

    symbol_table_step = [
        python, _script("symbol_resolve.py"), "--geometry", str(out_dir / "geometry.json"),
        "--scope", str(out_dir / scope_file), "--out", str(out_dir / "symbol_refs.json"), "--run-id", run_id,
    ]
    symbol_result = _run(symbol_table_step, record=records)
    if symbol_result.returncode != 0:
        return {"step_failed": symbol_table_step[1], "exit_code": symbol_result.returncode}, symbol_result.returncode

    # Library binding through the CLI is additive: exit 0 (bound), 3 (cli
    # unavailable / not bound) and 4 (interface) all leave the pipeline running
    # with the degraded table result in place.
    if env.get("cli") is True and not offline:
        symbol_api_step = [
            python, _script("symbol_resolve.py"), "--mode", "api",
            "--geometry", str(out_dir / "geometry.json"), "--scope", str(out_dir / scope_file),
            "--refs", str(out_dir / "symbol_refs.json"), "--env", str(env_path),
            "--evidence-dir", str(out_dir / "evidence" / "symbol_api"),
            "--out", str(out_dir / "symbol_refs.json"), "--run-id", run_id,
        ]
        result = _run(symbol_api_step, record=records, timeout=300)
        if result.returncode not in (0, 3, 4):
            return {"step_failed": symbol_api_step[1], "exit_code": result.returncode}, result.returncode

    steps = [
        [
            python, _script("net_build.py"), "--geometry", str(out_dir / "geometry.json"),
            "--scope", str(out_dir / scope_file), "--out", str(out_dir / "netlist_candidate.json"), "--run-id", run_id,
        ],
        [
            python, _script("llm_io.py"), "--geometry", str(out_dir / "geometry.json"),
            "--scope", str(out_dir / scope_file), "--out", str(out_dir / "llm_decisions.json"),
            "--evidence-dir", str(out_dir / "evidence" / "llm"),
            "--decision-mode", decision_mode, "--run-id", run_id,
        ],
        [
            python, _script("ir_build.py"), "--geometry", str(out_dir / "geometry.json"),
            "--scope", str(out_dir / scope_file), "--symbols", str(out_dir / "symbol_refs.json"),
            "--llm", str(out_dir / "llm_decisions.json"), "--netlist", str(out_dir / "netlist_candidate.json"),
            "--out", str(out_dir / "design_ir.json"), "--run-id", run_id,
        ],
    ]
    for step in steps:
        result = _run(step, record=records)
        if result.returncode != 0:
            return {"step_failed": step[1], "exit_code": result.returncode}, result.returncode

    write_command = [
        python, _script("write_backend.py"), "--ir", str(out_dir / "design_ir.json"),
        "--env", str(out_dir / "env.json"), "--backend", backend, "--out", str(out_dir), "--run-id", run_id,
    ]
    if editor_closed:
        write_command.append("--editor-closed")
    write_result = _run(write_command, record=records, timeout=600)
    write_note = {}
    if write_result.returncode == 5:
        return {"step_failed": write_command[1], "exit_code": 5, "fatal": True, "ir_invalid_or_program": True}, 5
    if write_result.returncode == 3:
        write_note = {"write_degraded": True, "write_exit_code": 3}
    elif write_result.returncode != 0:
        return {"step_failed": write_command[1], "exit_code": write_result.returncode}, write_result.returncode

    tail_steps = [
        [
            python, _script("verify_roundtrip.py"), "--ir", str(out_dir / "design_ir.json"),
            "--backend-report", str(out_dir / "backend_report.json"),
            "--out", str(out_dir / "verify_report.json"), "--run-id", run_id,
        ],
        [
            python, _script("review_sheet.py"), "--ir", str(out_dir / "design_ir.json"),
            "--verify", str(out_dir / "verify_report.json"), "--backend-report", str(out_dir / "backend_report.json"),
            "--scope", str(out_dir / scope_file), "--out", str(out_dir / "review"), "--run-id", run_id,
        ],
    ]
    for step in tail_steps:
        result = _run(step, record=records)
        if result.returncode != 0:
            note = dict(write_note)
            note.update({"step_failed": step[1], "exit_code": result.returncode})
            return note, result.returncode
    return write_note, 0


def _force_llm(config, out_dir, models, run_id, records):
    python = sys.executable
    base = out_dir / "a5"
    base.mkdir(parents=True, exist_ok=True)
    for model in models:
        model_dir = base / model.replace("/", "_")
        env = os.environ.copy()
        env["LLM_MODEL"] = model
        steps = [
            [python, _script("probe_env.py"), "--out", str(model_dir / "env.json")],
            [python, _script("pdf_extract.py"), "--pdf", config["pdf"], "--out", str(model_dir / "raw.json"), "--run-id", run_id],
            [python, _script("geometry_normalize.py"), "--raw", str(model_dir / "raw.json"), "--out", str(model_dir / "geometry.json"), "--run-id", run_id],
            [
                python, _script("scope_check.py"), "--pdf", config["pdf"], "--raw", str(model_dir / "raw.json"),
                "--geometry", str(model_dir / "geometry.json"), "--env", str(model_dir / "env.json"),
                "--stage", "all", "--out", str(model_dir / "scope_report.json"),
            ],
            [
                python, _script("llm_io.py"), "--geometry", str(model_dir / "geometry.json"),
                "--scope", str(model_dir / "scope_report.json"), "--out", str(model_dir / "llm_decisions.json"),
                "--evidence-dir", str(model_dir),
                "--decision-mode", "force-llm", "--run-id", run_id, "--model", model,
            ],
        ]
        for step in steps:
            result = _run(step, env=env, record=records)
            if result.returncode != 0:
                return {"step_failed": step[1], "model": model, "exit_code": result.returncode}
    return {}


def _pick_summaries(out_dir):
    """One summary per full-auto case. When several directories carry the same
    case, live evidence (`<case>_live` or the short `<caseNN>_live`, real client
    write + independent readback) outranks the plain offline `<case>` directory;
    anything else is ranked by directory name."""
    chosen = {}
    for summary in sorted(out_dir.glob("*/summary.json")):
        data = load_json(summary)
        case = data.get("case", "")
        if case not in FULL_AUTO_CASES:
            continue
        name = summary.parent.name
        live_names = (case + "_live", case.split("_")[0] + "_live")
        rank = 0 if name in live_names else (1 if name == case else 2)
        key = (rank, name)
        if case not in chosen or key < chosen[case][0]:
            chosen[case] = (key, name, data)
    return {case: (name, data) for case, (_key, name, data) in chosen.items()}


def _collect(out_dir):
    picked = _pick_summaries(out_dir)
    per_case = {}
    passed = 0
    total_components = 0
    correct_components = 0
    for case in FULL_AUTO_CASES:
        dirname, data = picked.get(case, ("", {}))
        full = bool(data.get("full_auto_pass"))
        passed += int(full)
        symbols = data.get("golden", {}).get("symbols", {})
        total_components += int(symbols.get("total", 0))
        correct_components += int(symbols.get("correct", 0))
        per_case[case] = {
            "evidence_path": "evidence/" + dirname,
            "full_auto_pass": full,
            "b2_pass": bool(data.get("b2_pass")),
            "llm_invoked": bool(data.get("llm_invoked")),
            "retries": int(data.get("retries", 0)),
            "human_actions": data.get("human_actions", []),
            "degraded": bool(data.get("degraded")),
        }
    summary = {
        "schema_version": SCHEMA_VERSION,
        "full_auto_success_rate": str(passed) + "/3",
        "per_case": per_case,
        "symbol_accuracy": {
            "correct": correct_components,
            "total": total_components,
            "accuracy": round(correct_components / total_components, 4) if total_components else 0.0,
            "denominator_note": "case01-case03 cumulative components; n≈8-10 means >=95% requires all correct",
        },
        "b2_pass_authority": "verify_report.json",
        "definition": "无需人工、无需模型兜底、无需重试即达到人工标注的比例",
    }
    target = dump_json(out_dir / "summary.json", summary)
    emit({"ok": True, "out": str(target), "full_auto_success_rate": summary["full_auto_success_rate"]})
    return 0


def main():
    parser = argparse.ArgumentParser(description="Run a case and write reproducible evidence")
    parser.add_argument("--case")
    parser.add_argument("--backend", default="auto")
    parser.add_argument("--decision-mode", choices=["auto-first", "force-llm"], default="auto-first")
    parser.add_argument("--models", default="")
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-id", default="run001")
    parser.add_argument("--editor-closed", action="store_true")
    parser.add_argument("--offline", action="store_true",
                        help="never launch the desktop client: LCEDA_PRO_CLI is pointed at a nonexistent path")
    parser.add_argument("--collect", action="store_true")
    args = parser.parse_args()

    if args.offline:
        # Authoritative override: the CLI is reported as not found and the
        # library-binding step is skipped, so no editor session can be opened.
        os.environ["LCEDA_PRO_CLI"] = os.path.join(
            tempfile.gettempdir(), "pdf-sch-offline-no-client", "lceda-pro.exe"
        )
        os.environ.pop("EASYEDA_PRO_CLI", None)

    out_dir = resolve_output(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.collect:
        return _collect(out_dir)
    if not args.case:
        fail("--case is required unless --collect is used", 2)
    cases = load_json(CASES)
    if args.case not in cases:
        fail("unknown case: " + args.case, 2)
    config = cases[args.case]
    golden = load_json(resolve_output(config["golden"]))
    records = []

    if args.decision_mode == "force-llm":
        models = [m for m in args.models.split(",") if m] or ["default-model"]
        error = _force_llm(config, out_dir, models, args.run_id, records)
        summary = {
            "schema_version": SCHEMA_VERSION,
            "case": args.case,
            "run_id": args.run_id,
            "decision_mode": "force-llm",
            "requested_models": models,
            "response_model_names": [],
            "production_ir_written": False,
            "counted_in_full_auto": False,
            "full_auto_pass": False,
            "error": error,
        }
    else:
        error, return_code = _pipeline(config["case"] if "case" in config else args.case, config, out_dir, args.backend, args.decision_mode, args.run_id, args.editor_closed, records, offline=args.offline)
        scope = load_json(out_dir / "scope_report.json") if (out_dir / "scope_report.json").is_file() else {}
        ir = load_json(out_dir / "design_ir.json") if (out_dir / "design_ir.json").is_file() else {}
        review = load_json(out_dir / "review" / "review.json") if (out_dir / "review" / "review.json").is_file() else {"items": []}
        backend_report = load_json(out_dir / "backend_report.json") if (out_dir / "backend_report.json").is_file() else {}
        verify = load_json(out_dir / "verify_report.json") if (out_dir / "verify_report.json").is_file() else {}
        llm = load_json(out_dir / "llm_decisions.json") if (out_dir / "llm_decisions.json").is_file() else {}
        comparison = _compare(ir, golden) if ir else {"golden_match": False}
        provenance = ir.get("provenance", {})
        failure_reasons = []
        if not scope.get("scope_in"):
            failure_reasons.append("scope_not_in")
        if review.get("items"):
            failure_reasons.append("review_not_empty")
        if not (verify.get("verifiable") and verify.get("pass")):
            failure_reasons.append("roundtrip_not_pass")
        if not comparison.get("golden_match"):
            failure_reasons.append("golden_mismatch")
        if provenance.get("degraded") or backend_report.get("degraded"):
            failure_reasons.append("degraded")
        if llm.get("llm_invoked") or int(llm.get("retries", 0)) > 0:
            failure_reasons.append("model_or_retry")
        full_auto_pass = not failure_reasons and args.case in FULL_AUTO_CASES
        summary = {
            "schema_version": SCHEMA_VERSION,
            "case": args.case,
            "run_id": args.run_id,
            "decision_mode": args.decision_mode,
            "requested_backend": args.backend,
            "hard_fail": bool(error.get("hard_fail")),
            "error": error,
            "scope_in": bool(scope.get("scope_in")),
            "scope_failed_ids": scope.get("failed_ids", []),
            "golden": comparison,
            "backend": backend_report.get("backend", ""),
            "write_ok": bool(backend_report.get("write_ok")),
            "b2_pass": bool(verify.get("b2_pass")),
            "b2_pass_authority": "verify_report.json",
            "verify": {
                "verifiable": bool(verify.get("verifiable")),
                "pass": bool(verify.get("pass")),
                "write_ok": bool(verify.get("write_ok")),
                "diffs": len(verify.get("diffs", [])),
            },
            "full_auto_pass": full_auto_pass,
            "llm_invoked": bool(llm.get("llm_invoked")),
            "retries": int(llm.get("retries", 0)),
            "human_actions": [],
            "degraded": bool(provenance.get("degraded") or backend_report.get("degraded")),
            "failure_reasons": failure_reasons,
            "exit_code": return_code,
        }

    artifact_dir = out_dir / "a5" if args.decision_mode == "force-llm" else out_dir
    artifact_dir.mkdir(parents=True, exist_ok=True)
    dump_json(artifact_dir / "commands.json", records)
    target = dump_json(artifact_dir / "summary.json", summary)
    emit({"ok": True, "out": str(target), "case": args.case, "full_auto_pass": summary.get("full_auto_pass", False)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
