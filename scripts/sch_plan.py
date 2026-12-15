"""Pure planning functions for the cli-source backend.

No subprocess, no network, no timestamps: the same inputs always produce
byte-identical output. Three entry points:

    plan_placement(ir)                     -> placement plan (grid-snapped x/y)
    build_pin_map(...)                     -> pdf pin -> library pin mapping
    plan_wiring(ir, placed_pins, pin_maps) -> stub wires + net labels

Wire endpoints come only from sch_SourcePin.getGeometry results (placed_pins);
PDF geometry is used for the initial component position only.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from _common import REFERENCES_DIR, dump_json, emit, fail, load_json, resolve_input, resolve_output

GRID = 10
STUB = 30
MARGIN = 100
COLLISION_SHIFT = 40
SIDE_DIRECTION = {"left": (-1, 0), "right": (1, 0), "top": (0, 1), "bottom": (0, -1)}
SEMANTIC_CLASSES = ("diode", "led", "transistor")
SCHEMA_VERSION = "1.0"
SCHEMATIC_TITLE = "PDF2SCH"


def _num(value):
    """Normalise integral floats to ints so JSON stays stable and readable."""
    if isinstance(value, bool):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def snap(value, grid=GRID):
    return _num(round(float(value) / grid) * grid)


def project_name(run_id):
    """Project name accepted by dmt_Project.createProject (a-zA-Z0-9- only)."""
    cleaned = "".join(ch if (ch.isalnum() and ch.isascii()) or ch == "-" else "-" for ch in str(run_id or ""))
    cleaned = cleaned.strip("-") or "run001"
    return "pdf-sch-" + cleaned


def _binding_of(component):
    binding = component.get("library_binding")
    return binding if isinstance(binding, dict) else None


def _pin_map_ready(component):
    pin_map = component.get("pin_map")
    if not isinstance(pin_map, dict):
        return False
    if not pin_map.get("map"):
        return False
    return not pin_map.get("unresolved")


def plan_placement(ir, opts=None):
    """Place bound components on the 10-unit grid, anchored near (100, 100)."""
    opts = opts or {}
    margin = opts.get("margin", MARGIN)
    notes = []
    placeable = []
    unplaceable = []
    for comp in ir.get("components", []):
        designator = comp.get("designator", "")
        binding = _binding_of(comp)
        if binding is None or not binding.get("library_uuid") or not binding.get("device_name"):
            unplaceable.append({"designator": designator, "reason": "no_library_binding"})
            continue
        if not _pin_map_ready(comp):
            unplaceable.append({"designator": designator, "reason": "pin_map_unresolved"})
            continue
        placeable.append((comp, binding))

    raw = []
    for comp, _binding in placeable:
        position = comp.get("position") or {}
        raw.append((snap(position.get("x", 0)), snap(position.get("y", 0))))
    if raw:
        offset_x = margin - min(point[0] for point in raw)
        offset_y = margin - min(point[1] for point in raw)
    else:
        offset_x = offset_y = 0

    used = set()
    components = []
    for (comp, binding), (raw_x, raw_y) in zip(placeable, raw):
        x = raw_x + offset_x
        y = raw_y + offset_y
        designator = comp.get("designator", "")
        while (x, y) in used:
            x += COLLISION_SHIFT
            notes.append({"note": "position_collision_shifted", "designator": designator, "x": _num(x), "y": _num(y)})
        used.add((x, y))
        if comp.get("rotation"):
            notes.append({"note": "rotation_ignored", "designator": designator, "rotation": comp.get("rotation")})
        value = comp.get("value", "")
        properties = {}
        if str(value).strip():
            properties = {"Value": str(value), "Comment": str(value)}
        else:
            notes.append({"note": "value_empty", "designator": designator})
        components.append(
            {
                "designator": designator,
                "x": _num(x),
                "y": _num(y),
                "library_uuid": binding.get("library_uuid", ""),
                "device_name": binding.get("device_name", ""),
                "symbol_uuid": binding.get("symbol_uuid", ""),
                "properties": properties,
            }
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": ir.get("run_id", ""),
        "project_name": project_name(ir.get("run_id", "")),
        "schematic_title": SCHEMATIC_TITLE,
        "description": "pdf-sch-converter generated schematic",
        "components": components,
        "unplaceable": unplaceable,
        "notes": notes,
    }


def _load_table(table=None):
    if table is not None:
        return table
    return load_json(REFERENCES_DIR / "symbol-table.json")


def _pin_number(pin):
    return str(pin.get("pinNumber", pin.get("number", "")))


def _pin_name(pin):
    return str(pin.get("pinName", pin.get("name", "")))


def build_pin_map(symbol_class, numbering_rule, pdf_pin_numbers, lib_pins, table=None):
    """Map PDF pin numbers to library pin numbers. Deterministic, never guesses
    polarity from geometry: number identity or semantic pin names only.

    Generic classes (resistor/capacitor/inductor/ic/connector): identical number
    sets -> identity; otherwise numeric pin names equal to the PDF numbers ->
    identity by pin name.

    Polarised classes (diode/led/transistor): semantic pin names first, because
    a library symbol may number its pins the other way round. Without a role
    table (numbering rule missing or unknown) there is no semantic basis at all,
    so the result is unresolved - number identity is NEVER used as a fallback
    for a polarised class (it could silently reverse polarity). With a role
    table present, number identity is accepted only when the library pin names
    are numeric (nothing to contradict).
    """
    data = _load_table(table)
    aliases = data.get("pin_name_aliases", {})
    rule_roles = (data.get("rule_semantic_roles") or {}).get(numbering_rule or "", {})
    pdf_pins = [str(number) for number in pdf_pin_numbers]
    lib_numbers = [_pin_number(pin) for pin in lib_pins]
    lib_set = sorted(lib_numbers)
    pdf_set = sorted(pdf_pins)
    lib_names = [_pin_name(pin) for pin in lib_pins]
    numeric_names = bool(lib_names) and all(name.strip().isdigit() for name in lib_names)

    # (1) semantic pin names, only for classes whose numbering rule carries roles.
    if symbol_class in SEMANTIC_CLASSES:
        if not rule_roles:
            # No semantic basis: never fall through to number identity for a
            # polarised class (a swapped K/A would look like a clean match).
            return _unresolved(pdf_set)
        alias_to_role = {}
        for role, names in aliases.items():
            for alias in names:
                alias_to_role[str(alias).upper()] = role
        role_to_pdf = {}
        roles_ok = True
        for pdf_pin in pdf_set:
            role = rule_roles.get(pdf_pin)
            if not role or role in role_to_pdf:
                roles_ok = False
                break
            role_to_pdf[role] = pdf_pin
        if roles_ok and len(role_to_pdf) == len(pdf_set):
            role_to_lib = {}
            duplicate = False
            for pin in lib_pins:
                role = alias_to_role.get(_pin_name(pin).strip().upper())
                if not role:
                    continue
                if role in role_to_lib:
                    duplicate = True
                    break
                role_to_lib[role] = _pin_number(pin)
            if not duplicate and set(role_to_lib) == set(role_to_pdf):
                mapping = {role_to_pdf[role]: role_to_lib[role] for role in sorted(role_to_pdf)}
                if len(set(mapping.values())) == len(pdf_set):
                    return {"map": mapping, "basis": "semantic_name", "unresolved": []}
        # A polarised symbol whose names cannot be matched is never mapped by
        # position or by number: that would silently reverse polarity.
        if not numeric_names:
            return _unresolved(pdf_set)

    # (2) identical number sets -> identity.
    if lib_set and lib_set == pdf_set:
        return {"map": {number: number for number in pdf_set}, "basis": "number", "unresolved": []}

    # (3) numeric pin names equal to the PDF numbers.
    if numeric_names and sorted(lib_names) == pdf_set:
        mapping = {_pin_number(pin): _pin_name(pin) for pin in lib_pins}
        return {"map": mapping, "basis": "number", "unresolved": []}

    # (4) unresolved: never guess.
    return _unresolved(pdf_set)


def _unresolved(pdf_set):
    return {
        "map": {},
        "basis": None,
        "unresolved": [{"pdf_pin": pdf_pin, "reason": "pin_unmatched"} for pdf_pin in pdf_set],
    }


def _pin_lookup(placed_pins, designator, lib_pin):
    pins = (placed_pins or {}).get(designator) or {}
    if lib_pin in pins:
        return pins[lib_pin]
    return pins.get(str(lib_pin))


def plan_wiring(ir, placed_pins, pin_maps):
    """Plan one 30-unit stub + net label per connected pin (net-label method)."""
    components = {comp.get("id", ""): comp for comp in ir.get("components", [])}
    pin_maps = pin_maps or {}
    wires = []
    labels = []
    unwired = []
    conflicts = []
    endpoint_net = {}
    labelled = set()
    covered = set()

    def map_for(designator):
        entry = pin_maps.get(designator) or {}
        mapping = entry.get("map") if isinstance(entry, dict) else None
        return mapping or {}

    nets = sorted(ir.get("nets", []), key=lambda net: (str(net.get("name", "")), str(net.get("id", ""))))
    for net in nets:
        name = str(net.get("name", ""))
        members = sorted(
            net.get("members", []),
            key=lambda member: (str(member.get("component_id", "")), str(member.get("pin", ""))),
        )
        if not name.strip() or any(ch.isspace() for ch in name):
            for member in members:
                component = components.get(member.get("component_id", ""), {})
                unwired.append(
                    {
                        "designator": component.get("designator", ""),
                        "pin": str(member.get("pin", "")),
                        "lib_pin": None,
                        "reason": "invalid_net_name",
                    }
                )
            continue
        for member in members:
            component = components.get(member.get("component_id", ""), {})
            designator = component.get("designator", "")
            pdf_pin = str(member.get("pin", ""))
            mapping = map_for(designator)
            lib_pin = mapping.get(pdf_pin)
            if lib_pin is None:
                unwired.append(
                    {"designator": designator, "pin": pdf_pin, "lib_pin": None, "reason": "pin_unmapped"}
                )
                continue
            lib_pin = str(lib_pin)
            placed = _pin_lookup(placed_pins, designator, lib_pin)
            if placed is None:
                unwired.append(
                    {"designator": designator, "pin": pdf_pin, "lib_pin": lib_pin, "reason": "pin_geometry_missing"}
                )
                continue
            side = placed.get("side")
            direction = SIDE_DIRECTION.get(side)
            if direction is None:
                unwired.append(
                    {
                        "designator": designator,
                        "pin": pdf_pin,
                        "lib_pin": lib_pin,
                        "reason": "pin_side_unknown:" + str(side),
                    }
                )
                continue
            start = (_num(placed.get("x")), _num(placed.get("y")))
            end = (_num(start[0] + direction[0] * STUB), _num(start[1] + direction[1] * STUB))
            own_pins = {
                (_num(pin.get("x")), _num(pin.get("y")))
                for pin in ((placed_pins or {}).get(designator) or {}).values()
            }
            if end in own_pins:
                unwired.append(
                    {"designator": designator, "pin": pdf_pin, "lib_pin": lib_pin, "reason": "stub_hits_pin"}
                )
                continue
            previous = endpoint_net.get(end)
            if previous is not None and previous != name:
                conflicts.append(
                    {
                        "endpoint": {"x": end[0], "y": end[1]},
                        "kept_net": previous,
                        "dropped_net": name,
                        "designator": designator,
                        "lib_pin": lib_pin,
                    }
                )
                unwired.append(
                    {"designator": designator, "pin": pdf_pin, "lib_pin": lib_pin, "reason": "stub_collision"}
                )
                continue
            endpoint_net[end] = name
            covered.add((designator, lib_pin))
            wires.append(
                {
                    "net": name,
                    "line": [[start[0], start[1]], [end[0], end[1]]],
                    "designator": designator,
                    "pin": lib_pin,
                }
            )
            if end not in labelled:
                labelled.add(end)
                labels.append(
                    {
                        "net": name,
                        "x": end[0],
                        "y": end[1],
                        "rotation": 180 if side == "left" else 0,
                    }
                )

    # Pins that are placed but carry no net: reported, never connected to NC.
    for designator in sorted((placed_pins or {}).keys()):
        mapping = map_for(designator)
        inverse = {str(lib): pdf for pdf, lib in mapping.items()}
        for lib_pin in sorted(((placed_pins or {}).get(designator) or {}).keys(), key=str):
            if (designator, str(lib_pin)) in covered:
                continue
            unwired.append(
                {
                    "designator": designator,
                    "pin": inverse.get(str(lib_pin), ""),
                    "lib_pin": str(lib_pin),
                    "reason": "no_net",
                }
            )

    unwired.sort(key=lambda row: (row.get("designator", ""), str(row.get("lib_pin") or ""), row.get("reason", "")))
    return {"wires": wires, "labels": labels, "unwired_pins": unwired, "conflicts": conflicts}


def _pin_maps_from_ir(ir):
    maps = {}
    for comp in ir.get("components", []):
        pin_map = comp.get("pin_map")
        if isinstance(pin_map, dict):
            maps[comp.get("designator", "")] = pin_map
    return maps


def main():
    parser = argparse.ArgumentParser(description="Pure placement/wiring planner for the cli-source backend")
    parser.add_argument("--ir", required=True)
    parser.add_argument("--placed-pins", help="JSON of {designator: {libPin: {x, y, side, pinName}}} from getGeometry")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    ir = load_json(resolve_input(args.ir))
    if args.placed_pins:
        placed = load_json(resolve_input(args.placed_pins))
        if isinstance(placed, dict) and "placed_pins" in placed:
            placed = placed["placed_pins"]
        wiring = plan_wiring(ir, placed, _pin_maps_from_ir(ir))
        wiring.update({"schema_version": SCHEMA_VERSION, "run_id": ir.get("run_id", ""), "pin_map_source": "ir"})
        target = dump_json(resolve_output(args.out), wiring)
        emit({"ok": True, "out": str(target), "wires": len(wiring["wires"]), "labels": len(wiring["labels"])})
        return 0
    placement = plan_placement(ir)
    target = dump_json(resolve_output(args.out), placement)
    emit(
        {
            "ok": True,
            "out": str(target),
            "components": len(placement["components"]),
            "unplaceable": len(placement["unplaceable"]),
        }
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
