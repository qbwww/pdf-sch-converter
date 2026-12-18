"""Resolve components against the bundled hint table and (optionally) the library.

--mode table (default): offline, zero network, zero CLI. Produces symbol_class /
symbol_key references exactly as before.
--mode api: additionally binds every component to a real system-library device
through a headless CLI session (lib_Device.search) and builds the PDF->library
pin map (lib_Symbol.getGeometry). Unresolved or ambiguous parts are never
guessed: they are written to the review list with an explicit reason.
"""

from __future__ import annotations

import argparse
import os
import re
import sys

import cli_bridge
import sch_plan
from _common import (
    REFERENCES_DIR,
    class_from_outline,
    discover_cli_info,
    dump_json,
    emit,
    load_json,
    prefix_class,
    resolve_input,
    resolve_output,
    scrub_paths,
    symbol_table_lookup,
)

RESULT_SCHEMA = "1.0"
SEARCHABLE_CLASSES = ("resistor", "capacitor", "inductor", "diode", "led", "ic", "transistor", "connector")
SEARCH_BATCH = 20


# ---------------------------------------------------------------------------
# table mode (offline; semantics unchanged)
# ---------------------------------------------------------------------------


def resolve_table(geometry, scope, table):
    failed_ids = set(scope.get("failed_ids", [])) if scope else set()
    items = []
    degraded = False
    for comp in geometry.get("components", []):
        ref = comp.get("designator", "")
        symbol_class = prefix_class(ref) or class_from_outline(comp.get("outline_signature", ""))
        entry = symbol_table_lookup(symbol_class, comp.get("pin_count", 0)) if symbol_class else None
        needs_review = False
        reason = ""
        if entry is None:
            needs_review = True
            reason = "symbol_table_miss"
            degraded = True
        if "C2" in failed_ids:
            needs_review = True
            reason = (reason + "+c2_conflict").strip("+")
            degraded = True
        if "C3" in failed_ids:
            needs_review = True
            reason = (reason + "+c3_out_of_coverage").strip("+")
            degraded = True
        items.append(
            {
                "id": comp.get("id", ""),
                "ref": ref,
                "symbol_class": symbol_class,
                "pin_count": comp.get("pin_count", 0),
                "value": comp.get("value", ""),
                "package": comp.get("package", ""),
                "page": comp.get("page", 1),
                "pin_geometry": comp.get("pin_geometry", ""),
                "pdf_pins": [pin.get("number", "") for pin in comp.get("pins", [])],
                "symbol_ref": (
                    {
                        "table_version": table.get("table_version", ""),
                        "symbol_key": entry["symbol_key"],
                        "pin_count": entry["pin_count"],
                        "pin_numbering_rule": entry["pin_numbering_rule"],
                        "outline_signature": entry["outline_signature"],
                    }
                    if entry
                    else None
                ),
                "needs_review": needs_review,
                "reason": reason,
                "library_binding": None,
                "pin_map": None,
                "library_candidates": [],
                "chosen_candidate": None,
                "supplier_id": None,
                "search": None,
            }
        )
    return {
        "schema_version": RESULT_SCHEMA,
        "mode": "table",
        "table_version": table.get("table_version", ""),
        "table_kind": table.get("table_kind", ""),
        "degraded": degraded,
        "binding": {"attempted": False, "ok": False, "cli_command": "", "client_version": "", "bound": 0,
                    "total": len(items), "unresolved": [], "error": None},
        "items": items,
    }


# ---------------------------------------------------------------------------
# api mode: keyword generation + deterministic candidate selection
# ---------------------------------------------------------------------------


def _norm_k(text):
    return re.sub(r"(\d+)[kK](\d)", lambda m: m.group(1) + "." + m.group(2) + "K", str(text or ""))


def value_norm(text, symbol_class):
    """Normalise a PDF value string into a search value token (deterministic)."""
    raw = str(text or "").strip().replace("\u03bc", "u").replace("\u00b5", "u").replace("\u03a9", "").replace("\u6b27", "")
    raw = raw.replace(" ", "")
    if not raw:
        return ""
    if symbol_class == "resistor":
        match = re.match(r"^(\d+(?:\.\d+)?)([kKmMrR]?)$", raw)
        if match:
            unit = {"k": "k", "K": "k", "M": "M", "m": "M", "R": "R", "r": "R", "": ""}[match.group(2)]
            return match.group(1) + unit
        return raw
    if symbol_class == "capacitor":
        match = re.match(r"^(\d+(?:\.\d+)?)([pnumPNUM]?)([fF]?)$", raw)
        if match:
            return match.group(1) + match.group(2).lower() + "F"
        return raw
    return raw


def keywords_for(symbol_class, value_token, table, package):
    templates = (table.get("search_templates") or {}).get(symbol_class) or []
    keywords = []
    for template in templates:
        keyword = template.format(value=value_token, package=package).strip()
        keyword = re.sub(r"\s+", " ", keyword)
        if keyword and keyword not in keywords:
            keywords.append(keyword)
    return keywords


def filter_candidates(candidates, ctx):
    """Return the candidates that pass every deterministic filter.

    ctx: symbol_class, value_token, package_token, keyword
    Filters: (1) usable identifiers (symbolUuid + libraryUuid + supplierId),
    (2) class include/exclude regex, (3) footprint carries the package token,
    (4) name/footprint carries the value token, (5) when the keyword carries the
    package token the device name must carry it too.
    """
    table = ctx["table"]
    class_filter = (table.get("class_filter") or {}).get(ctx["symbol_class"]) or {}
    include = re.compile(class_filter.get("include", r"."), re.IGNORECASE)
    exclude = re.compile(class_filter.get("exclude", r"(?!x)x"), re.IGNORECASE)
    value_token = _norm_k(ctx.get("value_token") or "").lower()
    package_token = (ctx.get("package_token") or "").lower()
    keyword_has_package = bool(package_token) and package_token in (ctx.get("keyword") or "").lower()
    kept = []
    for cand in candidates or []:
        if not isinstance(cand, dict):
            continue
        name = str(cand.get("name", ""))
        footprint = str(cand.get("footprintName", ""))
        symbol_uuid = str(cand.get("symbolUuid", ""))
        library_uuid = str(cand.get("libraryUuid", ""))
        supplier_id = str(cand.get("supplierId", ""))
        if not symbol_uuid or not library_uuid or not supplier_id:
            continue
        haystack = name + " " + footprint
        # Include/exclude patterns are matched against the device name and the
        # footprint separately: footprints such as R0603 / C0603 carry the
        # package series while the name carries the manufacturer part number.
        if not (include.search(name) or include.search(footprint)):
            continue
        if exclude.search(name) or exclude.search(footprint):
            continue
        if package_token and package_token not in footprint.lower():
            continue
        if value_token and value_token not in _norm_k(haystack).lower():
            continue
        if keyword_has_package and package_token not in name.lower():
            continue
        kept.append(cand)
    kept.sort(key=lambda item: (str(item.get("supplierId", "")), str(item.get("name", ""))))
    return kept


def select_candidate(candidates, ctx):
    """Deterministic decision over the filtered candidates of one keyword."""
    kept = filter_candidates(candidates, ctx)
    if len(kept) == 1:
        return {"kept": kept, "choice": kept[0], "basis": "single_winner", "reason": ""}
    if len(kept) >= 2:
        symbols = {str(item.get("symbolUuid", "")) for item in kept}
        if len(symbols) == 1:
            return {"kept": kept, "choice": kept[0], "basis": "same_symbol", "reason": ""}
        return {"kept": kept, "choice": None, "basis": None, "reason": "library_ambiguous"}
    return {"kept": [], "choice": None, "basis": None, "reason": "no_candidates"}


def normalize_package_token(text):
    return re.sub(r"[^0-9a-z]", "", str(text or "").lower())


def prefix_for_class(table, symbol_class):
    for prefix, cls in (table.get("prefix_class_map") or {}).items():
        if cls == symbol_class:
            return prefix
    return ""


def footprint_keywords_for(symbol_class, package, table):
    """Keywords used by the footprint-only fallback (package matched, value ignored)."""
    token = str(package or "").strip()
    if not token:
        return []
    keywords = []
    prefix = prefix_for_class(table, symbol_class)
    if symbol_class in ("resistor", "capacitor", "inductor", "led") and prefix:
        keywords.append(prefix + token)
    keywords.append(token)
    out = []
    for keyword in keywords:
        keyword = re.sub(r"\s+", " ", keyword).strip()
        if keyword and keyword not in out:
            out.append(keyword)
    return out


def filter_footprint_candidates(candidates, ctx):
    """Candidates whose real footprint carries the schematic package token.

    Value is deliberately NOT required here: the footprint match binds a
    system-library symbol for that package and the placed Value property is
    filled from the schematic. Multiple same-package devices are ordered
    deterministically (exact prefixed footprint first, then supplierId/name).
    """
    table = ctx["table"]
    class_filter = (table.get("class_filter") or {}).get(ctx["symbol_class"]) or {}
    include = re.compile(class_filter.get("include", r"."), re.IGNORECASE)
    exclude = re.compile(class_filter.get("exclude", r"(?!x)x"), re.IGNORECASE)
    package_token = normalize_package_token(ctx.get("package_token"))
    if not package_token:
        return []
    prefix = normalize_package_token(ctx.get("footprint_prefix") or "")
    kept = []
    for cand in candidates or []:
        if not isinstance(cand, dict):
            continue
        name = str(cand.get("name", ""))
        footprint = str(cand.get("footprintName", ""))
        if not (str(cand.get("symbolUuid", "")) and str(cand.get("libraryUuid", ""))
                and str(cand.get("supplierId", ""))):
            continue
        if not (include.search(name) or include.search(footprint)):
            continue
        if exclude.search(name) or exclude.search(footprint):
            continue
        norm_fp = normalize_package_token(footprint)
        if package_token not in norm_fp:
            continue
        kept.append(cand)
    kept.sort(
        key=lambda item: (
            0 if normalize_package_token(item.get("footprintName", "")) == prefix + package_token else 1,
            len(normalize_package_token(item.get("footprintName", ""))),
            str(item.get("supplierId", "")),
            str(item.get("name", "")),
            str(item.get("symbolUuid", "")),
        )
    )
    return kept


def select_footprint_candidate(candidates, ctx):
    kept = filter_footprint_candidates(candidates, ctx)
    if not kept:
        return {"kept": [], "choice": None, "basis": None, "reason": "no_candidates"}
    return {"kept": kept, "choice": kept[0], "basis": "footprint_match", "reason": ""}


def custom_symbol_spec(item, table):
    """Specification of a project-library generic symbol for an unmatched part.

    Drawn by copying a real generic system symbol into the project library at
    write time (lib_Symbol.copy -> lib_Device.create) and placing it with the
    schematic Value. No pin polarity or connection is invented here.
    """
    symbol_class = item.get("symbol_class")
    spec_def = (table.get("custom_symbols") or {}).get(symbol_class)
    if not isinstance(spec_def, dict):
        return None
    try:
        hint = int(spec_def.get("pin_count", 0) or 0)
    except (TypeError, ValueError):
        hint = 0
    try:
        pdf_pin_count = int(item.get("pin_count", 0) or 0)
    except (TypeError, ValueError):
        pdf_pin_count = 0
    pin_count = pdf_pin_count if pdf_pin_count > 0 else hint
    if pin_count <= 0:
        return None
    package = str(item.get("package") or "").strip()
    prefix = str(spec_def.get("prefix") or prefix_for_class(table, symbol_class) or "U")
    seeds = []
    for template in spec_def.get("seed_keywords") or []:
        template = str(template)
        if "{package}" in template and not package:
            continue
        keyword = template.format(package=package, pin_count=pin_count).strip()
        keyword = re.sub(r"\s+", " ", keyword)
        if keyword and keyword not in seeds:
            seeds.append(keyword)
    device_name = "PDF2SCH_CUSTOM_%s_%dP" % (symbol_class.upper(), pin_count)
    return {
        "device_name": device_name,
        "symbol_name": device_name,
        "symbol_class": symbol_class,
        "pin_count": pin_count,
        "prefix": prefix,
        "package": package,
        "seed_keywords": seeds,
    }


# ---------------------------------------------------------------------------
# api mode: CLI probes
# ---------------------------------------------------------------------------

SEARCH_JS_HEAD = cli_bridge.SURFACE_SEARCH_JS + cli_bridge.LIB_READY_JS + "const kws = __CLI__.args.keywords;\nconst limit = __CLI__.args.limit;\nconst page = __CLI__.args.page;\nconst out = {};\n" \
    "if (!__libState.ok) return { __lib: __libState };\n" \
    "for (const kw of kws) {\n  try {\n    const r = await eda.lib_Device.search(kw, undefined, undefined, undefined, limit, page);\n    out[kw] = { ok: true, items: (r || []).map(x => ({ name: x.name || '', supplierId: x.supplierId || '', symbolUuid: x.symbolUuid || '', footprintName: x.footprintName || '', libraryUuid: x.libraryUuid || '' })) };\n  } catch (e) {\n    out[kw] = { ok: false, error: String(e) };\n  }\n}\nreturn out;\n"

GEOMETRY_JS_HEAD = cli_bridge.SURFACE_GEOMETRY_JS + cli_bridge.LIB_READY_JS + "const syms = __CLI__.args.symbols;\nconst out = {};\n" \
    "if (!__libState.ok) return { __lib: __libState };\n" \
    "for (const s of syms) {\n  try {\n    const g = await eda.lib_Symbol.getGeometry(s.symbolUuid, s.libraryUuid);\n    const pins = (g && g.pins) || [];\n    const bb = g && (g.fullBBox || g.bodyBBox);\n    const bbox = bb && [bb.minX, bb.minY, bb.maxX, bb.maxY].every(v => typeof v === 'number' && isFinite(v))\n      ? { x1: bb.minX, y1: bb.minY, x2: bb.maxX, y2: bb.maxY } : null;\n    out[s.key] = { ok: true, pins: pins.map(p => ({ pinNumber: String(p.pinNumber === undefined ? '' : p.pinNumber), pinName: String(p.pinName === undefined ? '' : p.pinName), side: p.side || '' })), bbox: bbox };\n  } catch (e) {\n    out[s.key] = { ok: false, error: String(e) };\n  }\n}\nreturn out;\n"


def bind_items(result, table, env, evidence_dir, client_version, package):
    """Fill library_binding / pin_map on the table-mode items via a CLI session."""
    package = package or "0603"
    limit = int(table.get("search_limit", 5))
    page = int(table.get("search_page", 1))
    items = result["items"]
    info = discover_cli_info()
    executable = info["executable"]
    binding = {
        "attempted": False,
        "ok": False,
        "cli_command": info.get("command", "") or env.get("cli_command", ""),
        "client_version": client_version,
        "bound": 0,
        "total": len(items),
        "unresolved": [],
        "error": None,
    }
    result["binding"] = binding
    if not env.get("cli"):
        binding["error"] = "cli_not_available"
        for item in items:
            binding["unresolved"].append({"ref": item["ref"], "reason": "cli_not_available"})
        return 3
    if not executable:
        binding["error"] = "cli_not_found"
        for item in items:
            binding["unresolved"].append({"ref": item["ref"], "reason": "cli_not_found"})
        return 3
    binding["attempted"] = True

    # Plan searches per item.
    plan = {}
    keyword_owner = {}
    for item in items:
        symbol_class = item.get("symbol_class")
        if symbol_class not in SEARCHABLE_CLASSES or symbol_class not in (table.get("search_templates") or {}):
            item["needs_review"] = True
            item["reason"] = (item.get("reason", "") + "+search_not_supported").strip("+")
            result["degraded"] = True
            continue
        token = value_norm(item.get("value", ""), symbol_class)
        item_package = item.get("package") or ""
        keywords = keywords_for(symbol_class, token, table, item_package or package) if token else []
        footprint_keywords = footprint_keywords_for(symbol_class, item_package, table)
        item_key = item.get("id") or item["ref"]
        plan[item_key] = {"token": token, "keywords": keywords,
                          "footprint_keywords": footprint_keywords, "tried": []}
        for keyword in keywords + footprint_keywords:
            keyword_owner.setdefault(keyword, []).append(item_key)

    keyword_list = sorted(keyword_owner)
    surface_error = ""
    try:
        with cli_bridge.session(executable, evidence_dir) as handle:
            session_id = handle["session_id"]
            responses = {}
            if keyword_list:
                # Search in bounded batches: one invoke with hundreds of
                # keywords can exceed the single request timeout.
                for batch_index, start in enumerate(range(0, len(keyword_list), SEARCH_BATCH), 1):
                    chunk = keyword_list[start:start + SEARCH_BATCH]
                    payload = cli_bridge.invoke(
                        executable, session_id, "search_%02d" % batch_index, SEARCH_JS_HEAD, evidence_dir,
                        args={"keywords": chunk, "limit": limit, "page": page}, timeout_ms=120000,
                    )
                    chunk_responses = payload.get("value") or {}
                    if isinstance(chunk_responses, dict) and "__surface" in chunk_responses:
                        # typeof probe failed: lib_Device.search is not on this client.
                        binding["error"] = str(chunk_responses["__surface"])
                        for item in items:
                            binding["unresolved"].append({"ref": item["ref"], "reason": "surface_missing"})
                        return 3
                    if isinstance(chunk_responses, dict) and "__lib" in chunk_responses:
                        binding["error"] = "library_not_ready"
                    if isinstance(chunk_responses, dict):
                        responses.update(chunk_responses)
            # Decide per item.
            bound_symbols = []
            custom_count = 0
            for item in items:
                entry = plan.get(item.get("id") or item["ref"])
                if not entry:
                    continue
                symbol_class = item["symbol_class"]
                ctx_base = {"table": table, "symbol_class": symbol_class, "value_token": entry["token"],
                            "package_token": item.get("package") or package}
                search_info = {"keyword": "", "attempted": True, "returned": 0, "candidates": [], "attempts": [],
                               "footprint_keyword": "", "footprint_attempts": []}
                outcome = None
                for keyword in entry["keywords"]:
                    response = responses.get(keyword) or {}
                    if isinstance(response, dict) and response.get("ok"):
                        candidates = response.get("items", [])
                    else:
                        candidates = []
                    ctx = dict(ctx_base)
                    ctx["keyword"] = keyword
                    outcome = select_candidate(candidates, ctx)
                    search_info["attempts"].append(
                        {"keyword": keyword, "returned": len(candidates), "kept": len(outcome["kept"])}
                    )
                    search_info["keyword"] = keyword
                    search_info["returned"] = len(candidates)
                    search_info["candidates"] = candidates
                    if outcome["reason"] == "library_ambiguous":
                        break
                    if outcome["choice"] is not None:
                        break
                    if isinstance(response, dict) and not response.get("ok"):
                        break
                # Footprint fallback: the value search missed or was ambiguous.
                # Match the schematic package against real footprintName only,
                # then fill Value from the schematic at placement time.
                if (outcome is None or outcome.get("choice") is None) and entry["footprint_keywords"]:
                    ctx_fp = dict(ctx_base)
                    ctx_fp["value_token"] = ""
                    ctx_fp["package_token"] = item.get("package") or ""
                    ctx_fp["footprint_prefix"] = prefix_for_class(table, symbol_class).lower()
                    for keyword in entry["footprint_keywords"]:
                        response = responses.get(keyword) or {}
                        if isinstance(response, dict) and response.get("ok"):
                            candidates = response.get("items", [])
                        else:
                            candidates = []
                        ctx_fp["keyword"] = keyword
                        outcome_fp = select_footprint_candidate(candidates, ctx_fp)
                        search_info["footprint_attempts"].append(
                            {"keyword": keyword, "returned": len(candidates), "kept": len(outcome_fp["kept"])}
                        )
                        search_info["footprint_keyword"] = keyword
                        if outcome_fp["choice"] is not None:
                            outcome = outcome_fp
                            break
                        if isinstance(response, dict) and not response.get("ok"):
                            break
                search_info["attempted"] = bool(search_info["attempts"] or search_info["footprint_attempts"])
                item["search"] = search_info
                if outcome is not None and outcome.get("choice") is not None:
                    chosen = outcome["choice"]
                    item["chosen_candidate"] = {
                        "name": chosen.get("name", ""),
                        "supplierId": chosen.get("supplierId", ""),
                        "symbolUuid": chosen.get("symbolUuid", ""),
                        "footprintName": chosen.get("footprintName", ""),
                        "libraryUuid": chosen.get("libraryUuid", ""),
                    }
                    item["library_candidates"] = outcome["kept"]
                    item["supplier_id"] = chosen.get("supplierId", "")
                    keyword_used = search_info["footprint_keyword"] if outcome.get("basis") == "footprint_match" else search_info["keyword"]
                    item["library_binding"] = {
                        "library_uuid": chosen.get("libraryUuid", ""),
                        "device_name": chosen.get("name", ""),
                        "symbol_uuid": chosen.get("symbolUuid", ""),
                        "supplier_id": chosen.get("supplierId", ""),
                        "footprint": chosen.get("footprintName", ""),
                        "keyword": keyword_used,
                        "selection_basis": outcome["basis"],
                        "candidates_count": len(outcome["kept"]),
                        "source": "system_library",
                    }
                    bound_symbols.append({"key": item.get("id") or item["ref"], "symbolUuid": chosen.get("symbolUuid", ""),
                                          "libraryUuid": chosen.get("libraryUuid", "")})
                    continue
                # Neither value nor footprint matched a system device: draw a
                # project-library symbol from the class seed and place it with
                # the schematic Value. Still listed for manual review.
                custom = custom_symbol_spec(item, table)
                if custom is not None:
                    item["chosen_candidate"] = None
                    item["library_candidates"] = []
                    item["custom_symbol"] = custom
                    item["library_binding"] = {
                        "library_uuid": "@project",
                        "device_name": custom["device_name"],
                        "symbol_uuid": "",
                        "supplier_id": "",
                        "footprint": item.get("package", ""),
                        "keyword": "",
                        "selection_basis": "custom_symbol",
                        "candidates_count": 0,
                        "source": "custom_symbol",
                        "custom_symbol": custom,
                    }
                    item["needs_review"] = True
                    item["reason"] = (item.get("reason", "") + "+custom_symbol").strip("+")
                    result["degraded"] = True
                    custom_count += 1
                    continue
                item["needs_review"] = True
                if outcome is not None and outcome.get("reason"):
                    reason = outcome["reason"]
                elif not entry["token"] and not entry["footprint_keywords"]:
                    reason = "value_missing"
                elif not entry["token"]:
                    reason = "footprint_no_match"
                else:
                    reason = "library_no_match"
                item["reason"] = (item.get("reason", "") + "+" + reason).strip("+")
                result["degraded"] = True

            # Pin maps from library symbol geometry.
            geometry_responses = {}
            if bound_symbols:
                payload = cli_bridge.invoke(
                    executable, session_id, "symbol_geometry_01", GEOMETRY_JS_HEAD, evidence_dir,
                    args={"symbols": bound_symbols}, timeout_ms=120000,
                )
                geometry_responses = payload.get("value") or {}
                if isinstance(geometry_responses, dict) and "__surface" in geometry_responses:
                    surface_error = str(geometry_responses["__surface"])
                    geometry_responses = {}
    except cli_bridge.CliError as exc:
        binding["error"] = exc.kind + ":" + scrub_paths(str(exc.detail))[:200]
        for item in items:
            binding["unresolved"].append({"ref": item["ref"], "reason": "cli_" + exc.kind})
        return exc.code

    pin_map_source = {}
    for item in items:
        binding_row = item.get("library_binding")
        if not binding_row:
            continue
        ref = item.get("id") or item["ref"]
        response = geometry_responses.get(ref) or {}
        bbox = response.get("bbox") if isinstance(response, dict) else None
        if isinstance(bbox, dict):
            item["symbol_bbox"] = {
                "x1": round(float(bbox["x1"]), 3), "y1": round(float(bbox["y1"]), 3),
                "x2": round(float(bbox["x2"]), 3), "y2": round(float(bbox["y2"]), 3),
            }
        if not response.get("ok") or not response.get("pins"):
            item["pin_map"] = None
            pin_map_source[ref] = "placed_geometry"
            continue
        pin_map = sch_plan.build_pin_map(
            item.get("symbol_class"),
            (item.get("symbol_ref") or {}).get("pin_numbering_rule"),
            item.get("pdf_pins") or [],
            response.get("pins", []),
            table=table,
        )
        item["pin_map"] = pin_map
        pin_map_source[ref] = "symbol_resolve"
        if pin_map.get("unresolved"):
            item["needs_review"] = True
            item["reason"] = (item.get("reason", "") + "+pin_map_unresolved").strip("+")
            result["degraded"] = True

    bound = 0
    custom_bound = 0
    for item in items:
        binding_row = item.get("library_binding")
        pin_map = item.get("pin_map")
        if isinstance(binding_row, dict) and binding_row.get("source") == "custom_symbol":
            # Placed with a project-library generic symbol; counted separately
            # so system-library binding numbers stay honest.
            custom_bound += 1
            continue
        if (binding_row and item.get("pin_geometry") == "unresolved_dense"
                and not item.get("pdf_pins")):
            # Dense page: the component is placed as a symbol-only inventory
            # item; no pin map or connectivity is claimed.
            bound += 1
            continue
        if binding_row and isinstance(pin_map, dict) and pin_map.get("map") and not pin_map.get("unresolved"):
            bound += 1
        else:
            reason = "pin_map_unresolved" if binding_row else (item.get("reason") or "library_no_match")
            binding["unresolved"].append({"ref": item["ref"], "reason": reason})
    binding["bound"] = bound
    binding["custom"] = custom_bound
    binding["resolved"] = bound + custom_bound
    binding["ok"] = bound == len(items) and bool(items)
    result["pin_map_source"] = pin_map_source
    if surface_error:
        # typeof probe failed: lib_Symbol.getGeometry is not on this client.
        binding["error"] = surface_error
        binding["ok"] = False
        return 3
    # System-library-only binding exits 0. When only the footprint fallback /
    # custom-symbol fallback could cover the rest, the write may proceed but
    # the run is reported as degraded (exit 3) instead of full binding.
    return 3 if custom_bound else 0


def main():
    parser = argparse.ArgumentParser(description="Resolve symbols with the bundled hint table or the library")
    parser.add_argument("--geometry", required=True)
    parser.add_argument("--scope")
    parser.add_argument("--mode", choices=["table", "api"], default="table")
    parser.add_argument("--refs", help="symbol_refs.json from --mode table (required for --mode api)")
    parser.add_argument("--env", help="env.json (required for --mode api)")
    parser.add_argument("--package", default="")
    parser.add_argument("--evidence-dir", default="")
    parser.add_argument("--table", default=str(REFERENCES_DIR / "symbol-table.json"))
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-id", default="run001")
    args = parser.parse_args()

    table_path = resolve_input(args.table)
    table = load_json(table_path)
    out_path = resolve_output(args.out)

    if args.mode == "table":
        geometry = load_json(resolve_input(args.geometry))
        scope = load_json(resolve_input(args.scope)) if args.scope else {}
        result = resolve_table(geometry, scope, table)
        result["run_id"] = args.run_id
        target = dump_json(out_path, result)
        emit({"ok": True, "out": str(target), "mode": "table", "degraded": result["degraded"],
              "items": len(result["items"])})
        return 0

    # ----- api mode -----
    if not args.refs:
        fail("--refs is required for --mode api", 5)
    refs_path = resolve_input(args.refs)
    if not refs_path.is_file():
        fail("refs file not found: " + refs_path.name, 5)
    result = load_json(refs_path)
    if not isinstance(result.get("items"), list):
        fail("refs file has no items list", 5)
    geometry = load_json(resolve_input(args.geometry))
    env = load_json(resolve_input(args.env)) if args.env else {}
    result["mode"] = "api"
    client_version = str(env.get("client_version", ""))
    evidence_dir = args.evidence_dir or str(out_path.parent / "symbol_api_evidence")
    package = (args.package or os.environ.get("PDF2SCH_PACKAGE") or table.get("search_package_default") or "0603").strip()
    exit_code = bind_items(result, table, env, evidence_dir, client_version, package)
    result["run_id"] = args.run_id
    result["client_version"] = client_version
    target = dump_json(out_path, result)
    binding = result.get("binding", {})
    emit({"ok": exit_code == 0, "out": str(target), "mode": "api", "bound": binding.get("bound", 0),
          "total": binding.get("total", len(result.get("items", []))), "degraded": result.get("degraded", False),
          "error": binding.get("error")})
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
