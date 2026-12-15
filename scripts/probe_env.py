"""Probe local capabilities and emit env.json (schema 1.1).

Read-only: the only external call is a single `--help` (plus `--version` only
when the help banner carries no version). No session is opened or listed, no
project is touched, and no absolute path is stored: cli_command is a basename
and cli_source is a fixed classification label.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys

from _common import MIN_CLIENT_VERSION, discover_cli_info, dump_json, emit, resolve_output, scrub_paths

CAPABILITY_KEYS = (
    "can_create_project", "can_place_component", "can_wire", "can_netlabel",
    "can_export_netlist", "can_roundtrip",
)
_HELP_LINE = re.compile(r"^  ([A-Za-z][A-Za-z0-9_-]*)/?\s{2,}")
_SUB_LINE = re.compile(r"^    ([A-Za-z][A-Za-z0-9_-]*)\s{2,}")


def _run_probe(executable, args, timeout=20):
    try:
        result = subprocess.run(
            [executable] + args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return {"exit_code": result.returncode, "stdout": result.stdout or "", "stderr": result.stderr or ""}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"exit_code": None, "stdout": "", "stderr": str(exc)[:500]}


def parse_commands(help_text):
    """Parse the Commands: block into {"open": True, "session/close": True, ...}."""
    commands = {}
    in_block = False
    namespace = None
    for raw in (help_text or "").splitlines():
        if not in_block:
            if raw.strip() == "Commands:":
                in_block = True
            continue
        if not raw.strip():
            if commands:
                break
            continue
        top = _HELP_LINE.match(raw)
        if top:
            namespace = top.group(1)
            commands[namespace] = True
            continue
        sub = _SUB_LINE.match(raw)
        if sub and namespace:
            commands[namespace + "/" + sub.group(1)] = True
            continue
        if raw.startswith(" "):
            continue
        break
    return commands


def _version_tuple(text):
    parts = []
    for token in str(text or "").replace("V", " ").replace("v", " ").split("."):
        digits = "".join(ch for ch in token if ch.isdigit())
        if digits:
            parts.append(int(digits))
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def _capabilities(env):
    caps = {key: False for key in CAPABILITY_KEYS}
    caps["min_client_version"] = env["min_client_version"]
    caps["api_surface"] = "probed_at_write"
    caps["requires_editor_closed"] = False
    commands = env.get("cli_commands") or {}
    if not env["cli"] or not commands:
        caps["probed"] = False
        return caps
    ok = bool(
        env.get("client_version_ok")
        and commands.get("open")
        and commands.get("invoke")
        and commands.get("session")
    )
    caps["probed"] = True
    for key in CAPABILITY_KEYS:
        caps[key] = ok
    caps["can_format_validate"] = bool(commands.get("format") or commands.get("format/validate"))
    return caps


def probe():
    info = discover_cli_info()
    executable = info.get("executable") or ""
    env = {
        "schema_version": "1.1",
        "cli": bool(executable),
        "cli_command": info.get("command", ""),
        "cli_source": info.get("source", "not_found"),
        "client_version": "",
        "min_client_version": ".".join(str(n) for n in MIN_CLIENT_VERSION),
        "client_version_ok": False,
        "cli_commands": {},
        "cli_help": None,
        "version_probe": None,
        "capabilities": {},
        "notes": [],
    }
    if executable:
        help_probe = _run_probe(executable, ["--help"], timeout=20)
        help_text = help_probe.get("stdout") or ""
        env["cli_help"] = {
            "exit_code": help_probe.get("exit_code"),
            "chars": len(help_text),
            "stderr_excerpt": scrub_paths(help_probe.get("stderr") or "")[:200],
        }
        version = re.search(r"\d+\.\d+\.\d+", help_text)
        if not version:
            # Only when the help banner has no version do we fall back to --version.
            version_probe = _run_probe(executable, ["--version"], timeout=10)
            env["version_probe"] = {
                "attempted": True,
                "exit_code": version_probe.get("exit_code"),
                "stdout_excerpt": scrub_paths(version_probe.get("stdout") or "")[:200],
            }
            version = re.search(r"\d+\.\d+\.\d+", version_probe.get("stdout") or "")
        env["client_version"] = version.group(0) if version else ""
        env["cli_commands"] = parse_commands(help_text)

    env["client_version_ok"] = bool(env["client_version"]) and _version_tuple(env["client_version"]) >= MIN_CLIENT_VERSION
    env["capabilities"] = _capabilities(env)

    if not env["cli"]:
        env["notes"].append("cli not found; cli-source backend unavailable")
    else:
        if not env["client_version_ok"]:
            env["notes"].append("client version below " + env["min_client_version"] + "; cli-source backend unavailable")
        if not env["cli_commands"]:
            env["notes"].append("cli help listed no commands; cli-source backend unavailable")
        if env.get("version_probe"):
            env["notes"].append("help banner had no version; --version fallback attempted")
    return env


def main():
    parser = argparse.ArgumentParser(description="Probe local EDA capabilities")
    parser.add_argument("--out", default="out/env.json")
    args = parser.parse_args()
    env = probe()
    target = dump_json(resolve_output(args.out), env)
    emit({"ok": True, "out": str(target), "cli": env["cli"], "cli_command": env["cli_command"],
          "client_version": env["client_version"], "commands": len(env["cli_commands"])})
    return 0


if __name__ == "__main__":
    sys.exit(main())
