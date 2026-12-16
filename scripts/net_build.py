"""Build net candidates with union-find. Ambiguities are marked, never guessed."""

from __future__ import annotations

import argparse
import sys

from _common import NC_TOLERANCE_UNITS, dump_json, emit, fail, load_json, resolve_input, resolve_output


class UnionFind:
    def __init__(self):
        self.parent = {}

    def find(self, item):
        self.parent.setdefault(item, item)
        if self.parent[item] != item:
            self.parent[item] = self.find(self.parent[item])
        return self.parent[item]

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _key(point, page=1):
    if isinstance(point, str):
        return ("id", point)
    return ("pt", int(page), round(point[0], 1), round(point[1], 1))


def _near(point, segment, tolerance=NC_TOLERANCE_UNITS):
    a, b = segment["points"][0], segment["points"][1]
    if abs(a[0] - b[0]) < 1e-9:
        return abs(point[0] - a[0]) <= tolerance and min(a[1], b[1]) - tolerance <= point[1] <= max(a[1], b[1]) + tolerance
    if abs(a[1] - b[1]) < 1e-9:
        return abs(point[1] - a[1]) <= tolerance and min(a[0], b[0]) - tolerance <= point[0] <= max(a[0], b[0]) + tolerance
    return False


def build(geometry, scope):
    wires = geometry.get("wires", [])
    components = geometry.get("components", [])
    labels = geometry.get("netlabels", [])
    failed = set(scope.get("failed_ids", [])) if scope else set()
    uf = UnionFind()

    for wire in wires:
        page = wire.get("page", 1)
        for point in wire.get("points", []):
            uf.union(_key(wire["id"]), _key(point, page))

    pin_members = []
    for comp in components:
        page = comp.get("page", 1)
        for pin in comp.get("pins", []):
            position = pin.get("position", [])
            if len(position) != 2:
                continue
            node = _key(position, page)
            for wire in wires:
                if wire.get("page", 1) != page:
                    continue
                if _near(position, wire):
                    uf.union(node, _key(wire["id"]))
            pin_members.append({"node": node, "component_id": comp["id"], "pin": pin["number"], "ref": comp["designator"]})

    label_names = {}
    for label in labels:
        wire = label.get("wire")
        if wire:
            label_names[uf.find(_key(wire))] = label.get("name", "")

    groups = {}
    for member in pin_members:
        root = uf.find(member["node"])
        groups.setdefault(root, []).append({"component_id": member["component_id"], "pin": member["pin"]})

    net_by_root = {}
    result_nets = []
    for root, members in sorted(groups.items(), key=lambda item: str(item[0])):
        name = label_names.get(root) or "N" + str(len(result_nets) + 1)
        net_by_root[root] = name
        needs_review = bool({"B1", "B2", "B3", "B5"} & failed)
        result_nets.append(
            {
                "name": name,
                "members": sorted(members, key=lambda m: (m["component_id"], m["pin"])),
                "needs_review": needs_review,
                "decision": "review" if needs_review else "auto",
            }
        )
    nets_by_page = {}
    for comp in components:
        nets_by_page.setdefault(int(comp.get("page", 1)), []).append(comp.get("id", ""))

    for label in labels:
        if label.get("wire"):
            root = uf.find(_key(label["wire"]))
            if root not in groups:
                result_nets.append(
                    {
                        "name": label.get("name", ""),
                        "members": [],
                        "needs_review": True,
                        "decision": "review",
                    }
                )

    wire_nets = []
    for wire in wires:
        root = uf.find(_key(wire["id"]))
        wire_nets.append({"id": wire["id"], "net": net_by_root.get(root, "")})

    dense_pages = [int(p) for p in geometry.get("dense_pages", [])]
    return {
        "schema_version": "1.0",
        "nets": result_nets,
        "wire_nets": wire_nets,
        "netlabels": labels,
        "dense_pages": dense_pages,
        "pins_unresolved": bool(dense_pages),
        "needs_review": bool({"B1", "B2", "B3", "B5"} & failed) or bool(dense_pages),
    }


def main():
    parser = argparse.ArgumentParser(description="Build net candidates")
    parser.add_argument("--geometry", required=True)
    parser.add_argument("--scope", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-id", default="run001")
    args = parser.parse_args()
    geometry = load_json(resolve_input(args.geometry))
    scope = load_json(resolve_input(args.scope))
    result = build(geometry, scope)
    result["run_id"] = args.run_id
    target = dump_json(resolve_output(args.out), result)
    emit({"ok": True, "out": str(target), "nets": len(result["nets"]), "needs_review": result["needs_review"]})
    return 0


if __name__ == "__main__":
    sys.exit(main())
