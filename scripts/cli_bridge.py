"""The only layer that talks to the JLCEDA Pro CLI.

Session lifecycle: open (headless) -> invoke (--session --code-file --timeout)
-> session close --destroy. Every session opened here is always closed here;
a session this module did not open is never touched.

Evidence: <evidence>/<name>.js (the exact code sent) and
<evidence>/envelopes.jsonl (one scrubbed summary line per call). No absolute
path is ever written into evidence.
"""

from __future__ import annotations

import json
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

from _common import MIN_CLIENT_VERSION, scrub_paths

MIN = MIN_CLIENT_VERSION
ERROR_KINDS = ("unavailable", "interface", "timeout")
ENVELOPES_FILE = "envelopes.jsonl"
LIFECYCLE_FILE = "session_events.jsonl"

# JS preamble shared by every invoke that touches the device library: right
# after a headless session opens the library index can still be warming up
# (SYS_ApiError). Wait for it (up to ~12 s) instead of failing the write.
LIB_READY_JS = (
    "let __libState = { ok: false, tries: 0, error: '' };\n"
    "for (let __i = 0; __i < 12; __i++) {\n"
    "  try {\n"
    "    await eda.lib_Device.search('0603', undefined, undefined, undefined, 1, 1);\n"
    "    __libState = { ok: true, tries: __i + 1, error: '' };\n"
    "    break;\n"
    "  } catch (__e) {\n"
    "    __libState = { ok: false, tries: __i + 1, error: String(__e).slice(0, 120) };\n"
    "    await new Promise(__r => setTimeout(__r, 1000));\n"
    "  }\n"
    "}\n"
)


# typeof probes: every Source API method is checked for existence at runtime
# BEFORE it is called, so a method missing from the running client is reported
# as EDA_SURFACE_MISSING and classified as unavailable (code 3), never as a
# generic interface error (code 4). Method signatures themselves are NOT
# discovered at runtime: they are fixed by the 4.1.128 measurements listed in
# references/write-backends.md. Only CLI commands/options come from --help.
NEED_JS = (
    "const need = (obj, path, fn) => {\n"
    "  if (!obj || typeof obj[fn] !== 'function') throw new Error('EDA_SURFACE_MISSING: ' + path + '.' + fn);\n"
    "};\n"
)
SURFACE_SEARCH_JS = (
    "if (!eda.lib_Device || typeof eda.lib_Device.search !== 'function') "
    "return { __surface: 'EDA_SURFACE_MISSING: lib_Device.search' };\n"
)
SURFACE_GEOMETRY_JS = (
    "if (!eda.lib_Symbol || typeof eda.lib_Symbol.getGeometry !== 'function') "
    "return { __surface: 'EDA_SURFACE_MISSING: lib_Symbol.getGeometry' };\n"
)


class CliError(RuntimeError):
    """Backend-level failure talking to the CLI.

    code 3 = unavailable (no executable / command surface missing)
    code 4 = interface or timeout (envelope said ok:false, bad JSON, timeout)
    """

    def __init__(self, message, code=4, kind="interface", detail=None, phase="cli"):
        super().__init__(message)
        self.code = code
        self.kind = kind
        self.detail = detail if detail is not None else scrub_paths(str(message))[:600]
        self.phase = phase


def run_cli(executable, args, timeout_s=60):
    """Run the CLI and return (exit_code, stdout, stderr). Raises CliError."""
    if not executable:
        raise CliError("cli executable not configured", 3, "unavailable")
    try:
        result = subprocess.run(
            [str(executable)] + [str(arg) for arg in args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired as exc:
        raise CliError("cli call timed out after " + str(timeout_s) + "s", 4, "timeout", detail=str(exc)[:300])
    except OSError as exc:
        raise CliError("cli executable not runnable", 3, "unavailable", detail=str(exc)[:300])
    return result.returncode, result.stdout or "", result.stderr or ""


def envelope(stdout):
    """Return the JSON envelope (last JSON object line with an 'ok' key)."""
    lines = [line.strip() for line in (stdout or "").splitlines() if line.strip()]
    for line in reversed(lines):
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except ValueError:
            continue
        if isinstance(payload, dict) and "ok" in payload:
            return payload
    raise CliError("cli output has no JSON envelope with an ok field", 4, "interface", detail=(stdout or "")[-300:])


def _evidence_dir(evidence):
    path = Path(evidence)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _append_envelope(evidence, record, filename="envelopes.jsonl"):
    path = _evidence_dir(evidence) / filename
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")


def _error_summary(payload):
    error = (payload or {}).get("error")
    if isinstance(error, dict):
        return {"code": error.get("code", ""), "message": scrub_paths(str(error.get("message", ""))[:300])}
    return {}


def open_session(executable, evidence, *, path=None, headless=True, timeout_s=60):
    """Open our own CLI session. Returns {"session_id", "render_id", "path_basename"}."""
    args = ["open", "--headless", "true" if headless else "false"]
    if path:
        args = ["open", "--path", str(path), "--headless", "true" if headless else "false"]
    started = time.time()
    exit_code, stdout, stderr = run_cli(executable, args, timeout_s=timeout_s)
    try:
        payload = envelope(stdout)
    except CliError:
        _append_envelope(
            evidence,
            {
                "name": "open",
                "ok": False,
                "exit_code": exit_code,
                "duration_ms": int((time.time() - started) * 1000),
                "error_code": "NO_ENVELOPE",
                "stderr_excerpt": scrub_paths(stderr.strip())[:200],
            },
            filename=LIFECYCLE_FILE,
        )
        raise
    value = payload.get("value") or {}
    session_id = value.get("sessionId", "")
    ok = bool(payload.get("ok")) and bool(session_id)
    _append_envelope(
        evidence,
        {
            "name": "open",
            "ok": ok,
            "exit_code": exit_code,
            "duration_ms": int((time.time() - started) * 1000),
            "error_code": "" if ok else str((_error_summary(payload) or {}).get("code", "")),
            "session_prefix": session_id[:8],
            "headless": bool(value.get("headless", headless)),
            "path_basename": Path(str(value.get("path") or "")).name if value.get("path") else "",
            "value_chars": len(json.dumps(value, ensure_ascii=False)),
        },
        filename=LIFECYCLE_FILE,
    )
    if not ok:
        summary = _error_summary(payload)
        kind = "timeout" if summary.get("code") == "REQUEST_TIMEOUT" else "interface"
        raise CliError("open session failed", 4, kind, detail=summary or scrub_paths(stdout)[-300:])
    return {
        "session_id": session_id,
        "render_id": value.get("renderId"),
        "path_basename": Path(str(value.get("path") or "")).name if value.get("path") else "",
    }


def invoke(executable, session_id, name, code_text, evidence, *, args=None, timeout_ms=120000):
    """Run one JS snippet in our session. Returns the CLI envelope dict."""
    folder = _evidence_dir(evidence)
    code_file = folder / (str(name) + ".js")
    code_file.write_text(str(code_text).replace("\r\n", "\n"), encoding="utf-8", newline="\n")
    command = [
        "invoke",
        "--session", str(session_id),
        "--code-file", str(code_file),
        "--timeout", str(int(timeout_ms)),
    ]
    if args is not None:
        command += ["--args", json.dumps(args, ensure_ascii=False, sort_keys=True)]
    started = time.time()
    exit_code, stdout, stderr = run_cli(executable, command, timeout_s=max(30, int(timeout_ms / 1000) + 30))
    duration_ms = int((time.time() - started) * 1000)
    record = {
        "name": str(name),
        "code_file": code_file.name,
        "session_prefix": str(session_id)[:8],
        "ok": False,
        "exit_code": exit_code,
        "duration_ms": duration_ms,
        "error_code": "",
        "value_chars": 0,
    }
    try:
        payload = envelope(stdout)
    except CliError:
        record["error_code"] = "NO_ENVELOPE"
        record["stderr_excerpt"] = scrub_paths(stderr.strip())[:200]
        _append_envelope(evidence, record)
        raise
    value = payload.get("value")
    try:
        value_chars = len(json.dumps(value, ensure_ascii=False))
    except (TypeError, ValueError):
        value_chars = 0
    record["ok"] = bool(payload.get("ok"))
    record["value_chars"] = value_chars
    summary = _error_summary(payload)
    record["error_code"] = summary.get("code", "") if not record["ok"] else ""
    if not record["ok"]:
        record["error_message"] = summary.get("message", "")
    _append_envelope(evidence, record)
    if not record["ok"]:
        kind = "timeout" if record["error_code"] == "REQUEST_TIMEOUT" else "interface"
        raise CliError(
            "invoke " + str(name) + " failed: " + str(record["error_code"]),
            4,
            kind,
            detail=summary or scrub_paths(stdout)[-300:],
        )
    return payload


def close_session(executable, session_id, evidence, *, destroy=True, timeout_s=30):
    """Close the session we opened. Never raises; returns an outcome dict."""
    args = ["session", "close", "--session", str(session_id)]
    if destroy:
        args += ["--destroy"]
    result = {"ok": False, "exit_code": None, "error": "", "destroyed": False}
    try:
        exit_code, stdout, stderr = run_cli(executable, args, timeout_s=timeout_s)
        result["exit_code"] = exit_code
        try:
            payload = envelope(stdout)
        except CliError:
            result["error"] = "no_envelope"
            payload = {}
        result["ok"] = bool(payload.get("ok"))
        result["destroyed"] = bool(result["ok"] and destroy)
        if not result["ok"]:
            result["error"] = str((_error_summary(payload) or {}).get("code", "") or "close_failed")
    except CliError as exc:
        result["error"] = exc.kind + ":" + str(exc.detail)[:120]
    _append_envelope(
        evidence,
        {
            "name": "session_close",
            "session_prefix": str(session_id)[:8],
            "ok": bool(result["ok"]),
            "exit_code": result["exit_code"],
            "destroyed": bool(result["destroyed"]),
            "error_code": result["error"],
        },
        filename=LIFECYCLE_FILE,
    )
    return result


@contextmanager
def session(executable, evidence, **kw):
    """Open a session and always close + destroy it; only our own session."""
    info = open_session(executable, evidence, **kw)
    handle = {
        "session_id": info["session_id"],
        "render_id": info.get("render_id"),
        "close": None,
        "closed": False,
        "destroyed": False,
    }
    try:
        yield handle
    finally:
        outcome = close_session(executable, handle["session_id"], evidence, destroy=True)
        handle["close"] = outcome
        handle["closed"] = bool(outcome.get("ok"))
        handle["destroyed"] = bool(outcome.get("destroyed"))
        handle["close_error"] = outcome.get("error", "")


def command_exists(executable, subcmd, timeout_s=8):
    """Read-only `--help` probe of a subcommand. Never raises."""
    try:
        exit_code, stdout, _stderr = run_cli(executable, [str(subcmd), "--help"], timeout_s=timeout_s)
    except CliError as exc:
        return {"attempted": True, "ok": False, "exit_code": None, "error": exc.kind}
    return {"attempted": True, "ok": bool(exit_code == 0 and stdout.strip()), "exit_code": exit_code}
