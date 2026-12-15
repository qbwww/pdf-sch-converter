"""Rule-first decisions with an OpenAI-compatible model fallback.

auto-first: no HTTP request when rules already resolved every item.
force-llm: diagnostic mode, evidence only, never writes production IR.
No credential is stored; failures become candidate_only and enter review.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

from _common import (
    REFERENCES_DIR,
    RULE_VERSION,
    class_from_outline,
    dump_json,
    emit,
    fail,
    load_json,
    prefix_class,
    scrub_paths,
    resolve_input,
    resolve_output,
    sha256_text,
)

VALID_CLASSES = {
    "resistor", "capacitor", "inductor", "diode", "led", "ic", "transistor", "connector", "unknown"
}
SYSTEM_PROMPT_FILE = REFERENCES_DIR / "symbol-prompts.md"
DEFAULT_BASE_URL = "https://api.openai.com/v1"


def rule_decisions(geometry, scope):
    failed = set(scope.get("failed_ids", []))
    decisions = []
    for comp in geometry.get("components", []):
        ref = comp.get("designator", "")
        expected = prefix_class(ref)
        outline = class_from_outline(comp.get("outline_signature", ""))
        resolved = bool(expected and outline and expected == outline and "C2" not in failed and "A2" not in failed)
        if expected == "ic" and not comp.get("pin1_dot"):
            resolved = False
        decisions.append(
            {
                "ref": ref,
                "component_id": comp.get("id", ""),
                "rule_class": expected or "unknown",
                "outline_class": outline or "unknown",
                "designator": ref,
                "value": comp.get("value", ""),
                "pin_count": comp.get("pin_count", 0),
                "outline_signature": comp.get("outline_signature", ""),
                "symbol_class": expected or outline or "unknown",
                "confidence": 1.0 if resolved else 0.0,
                "confidence_source": "rule" if resolved else "none",
                "decision": "auto" if resolved else "review",
                "needs_review": not resolved,
                "rule_id": "A2+C2" if resolved else "C2_CONFLICT",
            }
        )
    return decisions


def _credential():
    return os.environ.get("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY") or ""


def _validate_model_output(payload):
    if not isinstance(payload, dict):
        return False, "top level is not an object"
    cls = payload.get("symbol_class")
    if cls not in VALID_CLASSES:
        return False, "symbol_class outside enum"
    confidence = payload.get("confidence")
    if not isinstance(confidence, (int, float)) or not 0.0 <= float(confidence) <= 1.0:
        return False, "confidence outside 0..1"
    if not isinstance(payload.get("alternatives", []), list):
        return False, "alternatives is not a list"
    reason = payload.get("reason")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 200:
        return False, "reason empty or too long"
    return True, ""


def _slug(text):
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", text or "model")[:60]


def _scrubbed(record):
    """Return a copy of the evidence record with URLs and absolute paths scrubbed."""
    try:
        return json.loads(scrub_paths(json.dumps(record, ensure_ascii=False)))
    except ValueError:
        return record


def _call_model(items, prompt_text, prompt_hash, model, base_url, evidence_dir, run_id):
    api_key = _credential()
    record = {
        "schema_version": "1.0",
        "run_id": run_id,
        "requested_model": model,
        "base_url": base_url,
        "prompt_hash": prompt_hash,
        "credential_present": bool(api_key),
        "status": "no_credentials",
        "attempts": [],
        "response_model": "",
        "response_version": "",
        "response_text": "",
    }
    if not api_key:
        target = evidence_dir / (run_id + "_" + _slug(model) + "_raw.json")
        dump_json(target, _scrubbed(record))
        return {
            "llm_invoked": False,
            "status": "no_credentials",
            "retries": 0,
            "payloads": [],
            "evidence_file": target.name,
            "credential_present": False,
            "model_name": "",
            "model_version": "",
            "model_response_present": False,
        }

    endpoint = base_url.rstrip("/") + "/chat/completions"
    user_payload = json.dumps(
        {"rule_version": RULE_VERSION, "items": items}, ensure_ascii=False, sort_keys=True
    )
    system_prompt = prompt_text + "\n\nOutput one JSON object only."
    retries = 0
    attempts = []
    payloads = []
    parsed_ok = False
    for attempt in range(2):
        extra = ""
        if attempt == 1:
            retries = 1
            extra = "\nPrevious response failed validation: " + str(attempts[-1].get("validation_error", "unknown"))
        body = {
            "model": model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_payload + extra},
            ],
        }
        request = urllib.request.Request(
            endpoint,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + api_key},
            method="POST",
        )
        attempt_record = {"attempt": attempt + 1, "status": "error", "error": ""}
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                raw = response.read().decode("utf-8", errors="replace")
            response_json = json.loads(raw)
            response_text = response_json["choices"][0]["message"]["content"]
            attempt_record["raw"] = response_json
            attempt_record["status"] = "http_ok"
            parsed = json.loads(response_text)
            valid, error = _validate_model_output(parsed)
            if valid:
                attempt_record["status"] = "valid"
                record["response_model"] = response_json.get("model", "")
                record["response_version"] = response_json.get("model", "")
                record["response_text"] = response_text
                payloads.append(parsed)
                parsed_ok = True
            else:
                attempt_record["validation_error"] = error
        except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError) as exc:
            attempt_record["error"] = str(exc)[:1000]
        attempts.append(attempt_record)
        if parsed_ok:
            break

    record["status"] = "ok" if parsed_ok else "failed"
    record["attempts"] = attempts
    target = evidence_dir / (run_id + "_" + _slug(model) + "_raw.json")
    dump_json(target, _scrubbed(record))
    return {
        "llm_invoked": True,
        "status": "ok" if parsed_ok else "failed",
        "retries": retries,
        "payloads": payloads,
        "evidence_file": target.name,
        "credential_present": True,
        "model_name": record["response_model"],
        "model_version": record["response_version"],
        "model_response_present": bool(payloads),
    }


def main():
    parser = argparse.ArgumentParser(description="Rule-first decisions with model fallback")
    parser.add_argument("--geometry", required=True)
    parser.add_argument("--scope", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--evidence-dir", required=True)
    parser.add_argument("--decision-mode", choices=["auto-first", "force-llm"], default="auto-first")
    parser.add_argument("--prompt-file", default=str(SYSTEM_PROMPT_FILE))
    parser.add_argument("--model", default=os.environ.get("LLM_MODEL", "gpt-4o-mini"))
    parser.add_argument("--base-url", default=os.environ.get("LLM_BASE_URL", DEFAULT_BASE_URL))
    parser.add_argument("--run-id", default="run001")
    args = parser.parse_args()

    geometry = load_json(resolve_input(args.geometry))
    scope = load_json(resolve_input(args.scope))
    prompt_path = resolve_input(args.prompt_file)
    if not prompt_path.is_file():
        fail("prompt file not found: " + str(prompt_path), 3)
    prompt_text = prompt_path.read_text(encoding="utf-8")
    prompt_hash = sha256_text(prompt_text)
    decisions = rule_decisions(geometry, scope)
    final = [dict(row, model_adjudicated=False) for row in decisions]
    ambiguous = [row for row in final if row["needs_review"]]
    force = args.decision_mode == "force-llm"
    relevant_failures = [fid for fid in scope.get("failed_ids", []) if fid != "D1"]
    rule_resolved = not ambiguous and not relevant_failures

    evidence_dir = resolve_output(args.evidence_dir)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    model_calls = []
    llm_invoked = False
    llm_status = "not_called"
    retries = 0
    candidate_only = False
    call_info = {}

    if force:
        targets = final
    elif not rule_resolved:
        targets = ambiguous
    else:
        targets = []

    if targets:
        items = [
            {
                "ref": row["ref"],
                "rule_class": row["rule_class"],
                "outline_class": row["outline_class"],
                "pin_count": row["pin_count"],
                "outline_signature": row["outline_signature"],
                "value": row["value"],
            }
            for row in targets
        ]
        call = _call_model(items, prompt_text, prompt_hash, args.model, args.base_url, evidence_dir, args.run_id)
        call_info = call
        model_calls.append(
            {
                "status": call["status"],
                "model": call.get("model_name", ""),
                "model_version": call.get("model_version", ""),
                "credential_present": call.get("credential_present", False),
                "model_response_present": call.get("model_response_present", False),
                "prompt_hash": prompt_hash,
                "evidence_file": call["evidence_file"],
            }
        )
        llm_invoked = call["llm_invoked"]
        llm_status = call["status"]
        retries = call["retries"]
        if call["status"] == "ok":
            payload = call["payloads"][0]
            for row in targets:
                row["symbol_class"] = payload["symbol_class"]
                row["confidence"] = float(payload["confidence"])
                row["confidence_source"] = "llm"
                row["decision"] = "review"
                row["needs_review"] = True
                row["reason"] = payload["reason"]
                row["rule_id"] = row["rule_id"] + "+LLM"
                row["model_adjudicated"] = True
        else:
            candidate_only = True
            for row in targets:
                row["decision"] = "candidate_only"
                row["needs_review"] = True
                row["reason"] = "model_unavailable_or_invalid_response"
    elif force:
        llm_status = "no_targets"

    result = {
        "schema_version": "1.0",
        "run_id": args.run_id,
        "decision_mode": args.decision_mode,
        "rule_resolved": rule_resolved,
        "ambiguous_refs": [row["ref"] for row in ambiguous],
        "model_calls": model_calls,
        "decisions": final,
        "candidate_only": candidate_only,
        "llm_invoked": llm_invoked,
        "llm_status": llm_status,
        "retries": retries,
        "prompt_hash": prompt_hash,
        "rule_version": RULE_VERSION,
        "production_ir_written": False,
        "counted_in_full_auto": not force,
    }
    target = dump_json(resolve_output(args.out), result)

    if force:
        real_model_result = bool(llm_invoked and llm_status == "ok")
        credential_present = bool(call_info.get("credential_present", False))
        model_response_present = bool(call_info.get("model_response_present", False))
        comparison = {
            "schema_version": "1.0",
            "run_id": args.run_id,
            "llm_status": llm_status,
            "llm_invoked": llm_invoked,
            "credential_present": credential_present,
            "model_name": call_info.get("model_name", "") if real_model_result else "",
            "model_version": call_info.get("model_version", "") if real_model_result else "",
            "model_response_present": model_response_present,
            "prompt_hash": prompt_hash,
            "items": [],
        }
        for row in final:
            adjudicated = real_model_result and bool(row.get("model_adjudicated"))
            rule_class = row.get("rule_class", "")
            model_class = row.get("symbol_class") if adjudicated else None
            comparison["items"].append(
                {
                    "ref": row.get("ref", ""),
                    "rule_class": rule_class,
                    "model_class": model_class,
                    "agreement": (rule_class == model_class) if adjudicated else "unavailable",
                    "model_adjudicated": adjudicated,
                    "llm_status": llm_status,
                    "credential_present": credential_present,
                    "model_response_present": model_response_present,
                }
            )
        dump_json(Path(target).parent / "model_vs_rule.json", comparison)

    emit(
        {
            "ok": True,
            "out": str(target),
            "decision_mode": args.decision_mode,
            "rule_resolved": rule_resolved,
            "llm_invoked": llm_invoked,
            "llm_status": llm_status,
            "candidate_only": candidate_only,
            "retries": retries,
        }
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
