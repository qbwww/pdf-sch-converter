"""Probe local capabilities and emit env.json. Exit 0 (always) or 3 on bad args."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys

from _common import SKILL_DIR, discover_cli, dump_json, emit, rel_path, resolve_output


def _run_probe(executable, args, timeout=5):
    try:
        result = subprocess.run(
            [executable] + args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return {
            "exit_code": result.returncode,
            "stdout": result.stdout[:2000],
            "stderr": result.stderr[:2000],
        }
    except (OSError, subprocess.SubprocessError) as exc:
        return {"exit_code": None, "stdout": "", "stderr": str(exc)[:500]}


def probe():
    cli_executable = discover_cli() or None
    cli_probe = _run_probe(cli_executable, ["--version"]) if cli_executable else None
    help_probe = _run_probe(cli_executable, ["--help"]) if cli_executable else None
    # The current client rejects --version (UNKNOWN_FLAG); its --help banner is
    # authoritative and always prints "JLCEDA Pro 4.1.128....". Prefer the banner,
    # then fall back to --version output for older clients that support it.
    version_match = re.search(r"V?\d+\.\d+\.\d+", (help_probe or {}).get("stdout", ""))
    if not version_match:
        version_match = re.search(r"V?\d+\.\d+\.\d+", (cli_probe or {}).get("stdout", ""))
    client_version = version_match.group(0) if version_match else ""

    node = shutil.which("node")
    node_version = ""
    if node:
        node_probe = _run_probe(node, ["--version"])
        node_version = node_probe["stdout"].strip().splitlines()[0] if node_probe["stdout"].strip() else ""

    validator = os.environ.get("EASYEDA_VALIDATOR", "")
    validator_path = ""
    if validator:
        candidate = resolve_output(validator)
        if candidate.is_file():
            validator_path = str(candidate)
    local_validator = SKILL_DIR / "third_party" / "validate-source.js"
    if not validator_path and local_validator.is_file():
        validator_path = str(local_validator)

    supports_source = False
    supports_invoke = False
    supports_doc = False
    help_text = (help_probe or {}).get("stdout", "")
    if help_text:
        supports_invoke = "invoke" in help_text
        supports_doc = "doc" in help_text
        supports_source = "source" in help_text.lower()

    env = {
        "schema_version": "1.0",
        "cli": bool(cli_executable),
        "cli_executable": cli_executable or "",
        "client_version": client_version,
        "cli_probe": cli_probe,
        "cli_help": help_probe,
        "node": bool(node),
        "node_version": node_version,
        "node_validator_available": bool(validator_path),
        "validator_path": rel_path(validator_path) if validator_path else "",
        "editor_sessions": [],
        "capabilities": {
            "can_create_project": bool(cli_executable),
            "can_place_component": bool(cli_executable and supports_invoke),
            "can_wire": bool(cli_executable and supports_invoke),
            "can_netlabel": bool(cli_executable and supports_invoke),
            "can_export_netlist": bool(cli_executable and supports_invoke),
            "can_roundtrip": bool(cli_executable and supports_invoke),
            "source_api": bool(supports_source),
            "doc_api": bool(supports_doc),
            "requires_editor_closed": not bool(cli_executable),
        },
        "notes": [],
    }
    if not env["cli"]:
        env["notes"].append("CLI not found; cli-source backend unavailable")
    if not validator_path:
        env["notes"].append("official validator not configured; eprj3-direct unavailable")
    return env


def main():
    parser = argparse.ArgumentParser(description="Probe local EDA capabilities")
    parser.add_argument("--out", default="out/env.json")
    args = parser.parse_args()
    env = probe()
    target = dump_json(resolve_output(args.out), env)
    emit({"ok": True, "out": str(target), "cli": env["cli"], "node": env["node"], "validator": env["node_validator_available"]})
    return 0


if __name__ == "__main__":
    sys.exit(main())
