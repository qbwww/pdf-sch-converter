"""cli-source backend: writes design_ir.json as a real JLCEDA Pro project.

Path: CLI session (headless) -> createProject -> openProject -> ensure one
schematic/page per PDF page (createSchematic) -> sch_SourcePrimitiveComponent.add
(per component page) -> waitForPersistReady -> sch_SourcePin.getGeometry ->
sch_SourcePrimitiveWire.add + sch_SourcePrimitiveAttribute.addNetLabel (by page)
-> open/activate every page -> waitForAllDocsConsistent ->
sch_Netlist.getNetlist('Protel2'). The exported netlist text is written to disk
by Python and is the only input of the roundtrip verification.

b2_pass is NOT decided here: backend_report.b2_pass is always null and points
at verify_report.json (b2_pass_authority).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cli_bridge  # noqa: E402
import sch_plan  # noqa: E402
from _common import (  # noqa: E402
    IRContractError,
    MIN_CLIENT_VERSION,
    discover_cli_info,
    dump_json,
    load_json,
    scrub_paths,
    sha256_text,
    validate_ir,
)

PLACE_BATCH = 25
WIRE_BATCH = 60
CAPABILITY_KEYS = (
    "can_create_project", "can_place_component", "can_wire", "can_netlabel",
    "can_export_netlist", "can_roundtrip",
)


class BackendError(RuntimeError):
    """Failure classified by (code, kind) so the dispatcher can act on it.

    code 3 = unavailable / binding_unresolved (auto chain moves on)
    code 4 = interface / timeout           (auto chain moves on)
    code 5 = ir_invalid / program          (fatal: never degrade, never retry)
    """

    def __init__(self, message, code=3, kind="unavailable", phase="preflight", detail=None):
        super().__init__(message)
        self.code = code
        self.kind = kind
        self.phase = phase
        self.detail = scrub_paths(detail if detail is not None else str(message))[:600]


# ---------------------------------------------------------------------------
# capability description (no invented values: unknown is None)
# ---------------------------------------------------------------------------


def _version_tuple(text):
    parts = []
    for token in str(text or "").replace("V", " ").replace("v", " ").split("."):
        digits = "".join(ch for ch in token if ch.isdigit())
        if digits:
            parts.append(int(digits))
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def capabilities(env):
    env = env or {}
    commands = env.get("cli_commands") or {}
    result = {
        "min_client_version": ".".join(str(n) for n in MIN_CLIENT_VERSION),
        "api_surface": "probed_at_write",
        "requires_editor_closed": False,
        "probed": bool(commands),
    }
    if not env.get("cli"):
        for key in CAPABILITY_KEYS:
            result[key] = False
        return result
    if not commands:
        for key in CAPABILITY_KEYS:
            result[key] = None
        return result
    version_ok = _version_tuple(env.get("client_version", "")) >= MIN_CLIENT_VERSION
    commands_ok = bool(commands.get("open")) and bool(commands.get("invoke")) and bool(commands.get("session"))
    value = bool(version_ok and commands_ok)
    for key in CAPABILITY_KEYS:
        result[key] = value
    return result


# ---------------------------------------------------------------------------
# preflight (no session, no project)
# ---------------------------------------------------------------------------


def preflight(ir, env, options):
    env = env or {}
    if not env.get("cli"):
        raise BackendError("cli not found", 3, "unavailable", "preflight")
    info = discover_cli_info()
    if not info.get("executable"):
        raise BackendError("cli executable not discoverable", 3, "unavailable", "preflight",
                           detail="cli_command=" + str(env.get("cli_command", "")))
    if _version_tuple(env.get("client_version", "")) < MIN_CLIENT_VERSION:
        raise BackendError(
            "client below " + ".".join(str(n) for n in MIN_CLIENT_VERSION),
            3, "unavailable", "preflight", detail="client_version=" + str(env.get("client_version", "")),
        )
    commands = env.get("cli_commands") or {}
    missing = [name for name in ("open", "invoke", "session") if not commands.get(name)]
    if missing:
        raise BackendError("cli commands missing: " + ",".join(missing), 3, "unavailable", "preflight")
    try:
        validate_ir(ir)
    except IRContractError as exc:
        raise BackendError("IRContractError: " + str(exc), 5, "ir_invalid", "preflight")
    problems = []
    placeable = 0
    dense_present = False
    for comp in ir.get("components", []):
        designator = comp.get("designator", "")
        page = int(comp.get("page", 1) or 1)
        dense = comp.get("pin_geometry") == "unresolved_dense"
        dense_present = dense_present or dense
        binding = comp.get("library_binding")
        pin_map = comp.get("pin_map")
        bound = isinstance(binding, dict) and binding.get("library_uuid") and binding.get("device_name")
        custom = isinstance(binding, dict) and binding.get("source") == "custom_symbol"
        mapped = isinstance(pin_map, dict) and pin_map.get("map") and not pin_map.get("unresolved")
        if dense:
            # Dense pages have no extracted pin geometry: a bound component is
            # placed (symbol only); an unbound one stays out and is listed for
            # manual review by the review sheet.
            if bound:
                placeable += 1
            continue
        if not bound:
            problems.append(designator + "@p" + str(page) + ": library_binding_missing")
            continue
        if not mapped and not custom:
            problems.append(designator + "@p" + str(page) + ": pin_map_unresolved")
            continue
        placeable += 1
    if dense_present:
        # Partial-write mode: dense pages degrade truthfully, but at least one
        # component must still be placeable for the project to be worth writing.
        if placeable == 0:
            raise BackendError("binding unresolved: no component on dense pages could be bound",
                               3, "binding_unresolved", "preflight")
    elif problems or placeable == 0:
        raise BackendError("binding unresolved: " + "; ".join(problems)[:300], 3, "binding_unresolved", "preflight")
    return {"project_name": sch_plan.project_name(ir.get("run_id", "")), "executable": info["executable"],
            "cli_command": info.get("command", "") or env.get("cli_command", ""),
            "pages": max(1, int((ir.get("source") or {}).get("pages", 1) or 1))}


# ---------------------------------------------------------------------------
# JS payloads (data injected through --args; no path or secret is embedded)
# ---------------------------------------------------------------------------

PLACE_JS = cli_bridge.LIB_READY_JS + cli_bridge.NEED_JS + """const a = __CLI__.args;
const out = { steps: [], errors: [], placed: [], pins: {}, pages: [] };
out.library = __libState;
if (!__libState.ok) throw new Error('EDA_LIBRARY_NOT_READY: ' + (__libState.error || ''));
need(eda.dmt_Project, 'dmt_Project', 'createProject');
need(eda.dmt_Project, 'dmt_Project', 'openProject');
need(eda.dmt_Project, 'dmt_Project', 'waitForReady');
need(eda.dmt_Schematic, 'dmt_Schematic', 'getAllSchematicsInfo');
need(eda.dmt_Schematic, 'dmt_Schematic', 'createSchematic');
need(eda.sch_SourcePrimitiveComponent, 'sch_SourcePrimitiveComponent', 'add');
need(eda.sch_SourcePin, 'sch_SourcePin', 'getGeometry');
need(eda.sch_SourceDocument, 'sch_SourceDocument', 'waitForPersistReady');
need(eda.lib_Symbol, 'lib_Symbol', 'copy');
need(eda.lib_Symbol, 'lib_Symbol', 'getGeometry');
need(eda.lib_Device, 'lib_Device', 'search');
need(eda.lib_Device, 'lib_Device', 'create');
out.surface = 'ok';
let identity = a.identity || null;
const needPages = Math.max(1, parseInt(a.pagesNeeded || 1, 10) || 1);
if (!identity) {
  // createProject refuses a duplicate project name (returns empty): walk a
  // deterministic suffix list so repeated runs never fail on the same name.
  const suffixes = ['', '-b', '-c', '-d', '-e', '-f'];
  let uuid = '';
  let usedSuffix = '';
  for (const sfx of suffixes) {
    uuid = await eda.dmt_Project.createProject(a.projectFriendlyName + sfx, a.projectName + sfx, undefined, undefined, a.description);
    if (uuid) { usedSuffix = sfx; break; }
  }
  if (!uuid) throw new Error('EDA_CREATE_PROJECT_FAILED');
  out.projectId = uuid;
  out.projectNameCollision = usedSuffix !== '';
  out.createdProjectName = a.projectName + usedSuffix;
  out.waitReadyAfterCreate = await eda.dmt_Project.waitForReady(uuid);
  const opened = await eda.dmt_Project.openProject(uuid);
  if (!opened) throw new Error('EDA_OPEN_PROJECT_FAILED');
  out.waitReadyAfterOpen = await eda.dmt_Project.waitForReady(uuid);
  const listSchematics = async () => {
    const all = (await eda.dmt_Schematic.getAllSchematicsInfo()) || [];
    return all.filter(s => (s.page || []).length);
  };
  let withPages = await listSchematics();
  if (!withPages.length) {
    await eda.dmt_Project.waitForReady(uuid);
    withPages = await listSchematics();
  }
  if (!withPages.length) {
    const created = await eda.dmt_Schematic.createSchematic();
    out.createdSchematic = !!created;
    if (!created) throw new Error('EDA_CREATE_SCHEMATIC_FAILED');
    await eda.dmt_Project.waitForReady(uuid);
    withPages = await listSchematics();
  }
  // One schematic (one page) per PDF page; the client creates each new
  // schematic with a single page P1.
  let guard = 0;
  while (withPages.length < needPages && guard < 32) {
    guard++;
    const created = await eda.dmt_Schematic.createSchematic();
    if (!created) throw new Error('EDA_CREATE_SCHEMATIC_FAILED');
    await eda.dmt_Project.waitForReady(uuid);
    withPages = await listSchematics();
  }
  withPages.sort((x, y) => String(x.name || '').localeCompare(String(y.name || ''), 'en', { numeric: true }));
  const pages = withPages.slice(0, needPages).map((s, i) => {
    const pg = (s.page || [])[0] || {};
    return { page: i + 1, schematicUuid: s.uuid || '', schematicName: s.name || '',
             pageName: pg.name || '', pageUuid: pg.uuid || '' };
  });
  if (!pages.length) throw new Error('EDA_NO_SCHEMATIC_PAGE');
  identity = { projectId: uuid, pages: pages };
  out.pageUuid = pages[0].pageUuid || '';
  out.schematicUuid = pages[0].schematicUuid || '';
  out.schematicsInProject = withPages.length;
  out.pages = pages.map(p => ({ page: p.page, schematicName: p.schematicName, pageName: p.pageName }));
}
out.identity = identity;
// Custom symbols for parts that neither value nor footprint could bind in the
// system library: copy a real generic system symbol into the project library
// (lib_Symbol.copy -> returns the new symbol uuid), create a device for it,
// and place that device with the schematic Value property.
if (a.customSymbols && a.customSymbols.length) {
  const custom = {};
  for (const cs of a.customSymbols) {
    const name = cs.device_name;
    try {
      let seed = null;
      let seedKeyword = '';
      const wanted = parseInt(cs.pin_count || 0, 10) || 0;
      for (const kw of (cs.seed_keywords || [])) {
        let list = [];
        try { list = (await eda.lib_Device.search(kw, undefined, undefined, undefined, 10, 1)) || []; }
        catch (e) { list = []; }
        for (const cand of list) {
          if (!(cand && cand.symbolUuid && cand.libraryUuid && cand.supplierId)) continue;
          if (wanted > 0) {
            let np = -1;
            try {
              const g = await eda.lib_Symbol.getGeometry(cand.symbolUuid, cand.libraryUuid);
              np = ((g && g.pins) || []).length;
            } catch (e) { np = -1; }
            // Only copy a generic symbol whose real pin count matches the
            // requested class/part count; never present a 16-pin symbol as 2P.
            if (np !== wanted) continue;
          }
          seed = cand;
          break;
        }
        if (seed) { seedKeyword = kw; break; }
      }
      if (!seed) { custom[name] = { ok: false, error: 'seed_not_found' }; continue; }
      const copyUuid = await eda.lib_Symbol.copy(seed.symbolUuid, seed.libraryUuid, identity.projectId, [], cs.symbol_name);
      if (!copyUuid) { custom[name] = { ok: false, error: 'symbol_copy_failed' }; continue; }
      const dev = await eda.lib_Device.create(
        identity.projectId, name, [], { symbolUuid: copyUuid, symbolType: 2 }, cs.symbol_name,
        { designator: cs.prefix || 'U', addIntoBom: true, addIntoPcb: true }
      );
      if (!dev) { custom[name] = { ok: false, error: 'device_create_failed', symbol_uuid: copyUuid }; continue; }
      custom[name] = { ok: true, device_name: name, symbol_uuid: copyUuid, device_uuid: dev,
                       library_uuid: identity.projectId, seed: seed.name || '', seed_keyword: seedKeyword };
    } catch (e) {
      custom[name] = { ok: false, error: String(e).slice(0, 200) };
    }
  }
  identity.custom = custom;
  out.custom = custom;
}
const pmFor = (page) => {
  const pages = identity.pages || [];
  const want = parseInt(page || 1, 10) || 1;
  const hit = pages.find(p => p.page === want) || pages[0];
  if (!hit) throw new Error('EDA_NO_SCHEMATIC_PAGE');
  return hit;
};
out.pages = (identity.pages || []).map(p => ({ page: p.page, schematicName: p.schematicName, pageName: p.pageName }));
for (const c of (a.components || [])) {
  const page = parseInt(c.page || 1, 10) || 1;
  const pm = pmFor(page);
  let placeLib = c.library_uuid;
  let placeName = c.device_name;
  if (c.custom_symbol) {
    const cs = (identity.custom || {})[c.custom_symbol.device_name];
    if (!cs || !cs.ok) {
      out.errors.push({ designator: c.designator, page: page, stage: 'custom_symbol',
                        error: (cs && cs.error) || 'custom_symbol_unavailable' });
      continue;
    }
    placeLib = cs.library_uuid;
    placeName = cs.device_name;
  }
  const res = await eda.sch_SourcePrimitiveComponent.add({
    projectId: identity.projectId, schematicName: pm.schematicName, pageName: pm.pageName,
    libraryUuid: placeLib, name: placeName, x: c.x, y: c.y, designator: c.designator,
    properties: c.properties || {}
  });
  if (!res || !res.ok) {
    out.errors.push({ designator: c.designator, page: page, stage: 'add', error: (res && res.error) || null });
    continue;
  }
  out.placed.push({ designator: c.designator, page: page, primitiveId: (res.value || {}).primitiveId || '',
                    designatorBack: (res.value || {}).designator || '' });
}
const persisted = await eda.sch_SourceDocument.waitForPersistReady({ projectId: identity.projectId });
out.persist = (persisted && persisted.ok)
  ? { ok: true, waitedMs: (persisted.value || {}).waitedMs || 0, pendingDocs: (persisted.value || {}).pendingDocs || [] }
  : { ok: false, error: (persisted && persisted.error) || null };
for (const p of out.placed) {
  const pm = pmFor(p.page || 1);
  const g = await eda.sch_SourcePin.getGeometry({
    projectId: identity.projectId, schematicName: pm.schematicName, pageName: pm.pageName,
    primitiveId: p.primitiveId
  });
  if (!g || !g.ok) {
    out.errors.push({ designator: p.designator, page: p.page || 1, stage: 'getGeometry', error: (g && g.error) || null });
    continue;
  }
  const key = (p.page || 1) === 1 ? p.designator : ('p' + (p.page || 1) + ':' + p.designator);
  out.pins[key] = (g.value || []).map(pin => ({
    pinNumber: String(pin.pinNumber),
    pinName: String(pin.pinName === undefined ? '' : pin.pinName),
    x: pin.x, y: pin.y, side: pin.side || ''
  }));
}
return out;
"""

WIRE_JS = cli_bridge.NEED_JS + """const a = __CLI__.args;
const id = a.identity;
const pmFor = (page) => {
  const pages = id.pages || [];
  const want = parseInt(page || 1, 10) || 1;
  return pages.find(p => p.page === want) || pages[0] || {};
};
const out = { wiresOk: 0, labelsOk: 0, wireErrors: [], labelErrors: [] };
need(eda.sch_SourcePrimitiveWire, 'sch_SourcePrimitiveWire', 'add');
need(eda.sch_SourcePrimitiveAttribute, 'sch_SourcePrimitiveAttribute', 'addNetLabel');
for (const w of (a.wires || [])) {
  const pm = pmFor(w.page || 1);
  const res = await eda.sch_SourcePrimitiveWire.add({
    projectId: id.projectId, schematicName: pm.schematicName, pageName: pm.pageName,
    line: w.line, net: w.net
  });
  if (res && res.ok) out.wiresOk++;
  else out.wireErrors.push({ designator: w.designator, page: w.page || 1, pin: w.pin, net: w.net, error: (res && res.error) || null });
}
for (const l of (a.labels || [])) {
  const pm = pmFor(l.page || 1);
  const res = await eda.sch_SourcePrimitiveAttribute.addNetLabel({
    projectId: id.projectId, schematicName: pm.schematicName, pageName: pm.pageName,
    net: l.net, x: l.x, y: l.y, rotation: l.rotation
  });
  if (res && res.ok) out.labelsOk++;
  else out.labelErrors.push({ net: l.net, page: l.page || 1, x: l.x, y: l.y, error: (res && res.error) || null });
}
return out;
"""

EXPORT_JS = cli_bridge.NEED_JS + """const a = __CLI__.args;
const id = a.identity;
const out = { retried: false, openedPages: [], openErrors: [] };
need(eda.sch_SourceDocument, 'sch_SourceDocument', 'waitForPersistReady');
need(eda.dmt_EditorControl, 'dmt_EditorControl', 'openDocument');
need(eda.dmt_EditorControl, 'dmt_EditorControl', 'waitForDocumentReady');
need(eda.dmt_EditorControl, 'dmt_EditorControl', 'activateDocument');
need(eda.sch_Document, 'sch_Document', 'waitForAllDocsConsistent');
need(eda.sch_Netlist, 'sch_Netlist', 'getNetlist');
const persisted = await eda.sch_SourceDocument.waitForPersistReady({ projectId: id.projectId });
out.persist = (persisted && persisted.ok)
  ? { ok: true, waitedMs: (persisted.value || {}).waitedMs || 0 }
  : { ok: false, error: (persisted && persisted.error) || null };
const pages = id.pages || [];
const tabs = [];
if (pages.length) {
  for (const pm of pages) {
    const tabId = await eda.dmt_EditorControl.openDocument(pm.pageUuid);
    if (!tabId) { out.openErrors.push({ page: pm.page, stage: 'open' }); continue; }
    await eda.dmt_EditorControl.waitForDocumentReady(tabId, 60000);
    await eda.dmt_EditorControl.activateDocument(tabId);
    tabs.push({ page: pm.page, tabId: tabId });
    out.openedPages.push(pm.page);
  }
} else if (a.pageUuid) {
  const tabId = await eda.dmt_EditorControl.openDocument(a.pageUuid);
  if (!tabId) throw new Error('EDA_OPEN_DOCUMENT_FAILED');
  await eda.dmt_EditorControl.waitForDocumentReady(tabId, 60000);
  await eda.dmt_EditorControl.activateDocument(tabId);
  tabs.push({ page: 1, tabId: tabId });
}
const consistent = await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 60000 });
out.consistent = (consistent && typeof consistent === 'object')
  ? { ok: !!consistent.ok, timeout: !!consistent.timeout }
  : { ok: false, timeout: false };
// getNetlist exports the active schematic document; collect one netlist per
// page by activating each opened page, then join them in page order.
const netlists = [];
for (const t of tabs) {
  await eda.dmt_EditorControl.activateDocument(t.tabId);
  let nl = await eda.sch_Netlist.getNetlist('Protel2');
  if (!nl) {
    out.retried = true;
    await eda.sch_SourceDocument.waitForPersistReady({ projectId: id.projectId });
    await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 60000 });
    nl = await eda.sch_Netlist.getNetlist('Protel2');
  }
  netlists.push({ page: t.page, chars: (nl || '').length, text: nl || '' });
}
out.netlists = netlists.map(n => ({ page: n.page, chars: n.chars }));
out.netlist = netlists.map(n => n.text).filter(t => t).join('\\n');
out.netlist_pages = netlists.filter(n => n.text).map(n => n.page);
try {
  out.projectRoots = await eda.sys_FileSystem.getProjectsPaths();
} catch (e) {
  out.projectRoots = [];
}
return out;
"""


def _chunks(items, size):
    return [items[i:i + size] for i in range(0, len(items), size)] or []


def _surface_error(detail):
    text = str(detail)
    return "EDA_SURFACE_MISSING" in text or "EDA_LIBRARY_NOT_READY" in text


def _call(executable, session_id, name, code_text, evidence, args, timeout_ms, invocations):
    try:
        payload = cli_bridge.invoke(
            executable, session_id, name, code_text, evidence, args=args, timeout_ms=timeout_ms
        )
    except cli_bridge.CliError as exc:
        if exc.kind == "timeout":
            raise BackendError("invoke " + name + " timed out", 4, "timeout", "write", detail=exc.detail)
        if _surface_error(exc.detail):
            raise BackendError("required Source API method missing", 3, "unavailable", "write",
                               detail=exc.detail)
        raise BackendError("invoke " + name + " failed", 4, exc.kind, "write", detail=exc.detail)
    invocations.append(name)
    return payload.get("value") or {}


# ---------------------------------------------------------------------------
# write
# ---------------------------------------------------------------------------


def write(ir, out_dir, run_id, options, env):
    options = options or {}
    info = preflight(ir, env, options)
    executable = info["executable"]
    out_dir = Path(out_dir)
    project_dir = out_dir / (str(run_id) + "_cli")
    cli_ev = project_dir / "evidence" / "cli"
    cli_ev.mkdir(parents=True, exist_ok=True)

    placement = sch_plan.plan_placement(ir)
    placement["project_name"] = info["project_name"]
    dump_json(cli_ev / "write_plan_placement.json", placement)

    invocations = []
    placed = []
    place_errors = []
    pins = {}
    identity = None
    page_uuid = ""
    project_uuid = ""
    persist = {"ok": False}
    consistent = {"ok": False, "timeout": False}
    netlist_text = ""
    project_roots = []
    created_name = info["project_name"]

    pages_needed = int(info.get("pages", 1) or 1)
    components = sorted(placement["components"], key=lambda row: int(row.get("page", 1) or 1))
    custom_specs = []
    seen_custom = set()
    for row in components:
        spec = row.get("custom_symbol")
        if isinstance(spec, dict) and spec.get("device_name") and spec["device_name"] not in seen_custom:
            seen_custom.add(spec["device_name"])
            custom_specs.append(spec)
    batches = _chunks(components, PLACE_BATCH) or [[]]
    opened_pages = []
    open_errors = []
    netlist_pages = []
    custom_created = {}

    with cli_bridge.session(executable, cli_ev) as handle:
        session_id = handle["session_id"]
        for index, batch in enumerate(batches, 1):
            args = {
                "projectFriendlyName": info["project_name"],
                "projectName": info["project_name"],
                "description": placement.get("description", ""),
                "components": batch,
            }
            if identity is not None:
                args["identity"] = identity
            else:
                args["pagesNeeded"] = pages_needed
                if custom_specs:
                    args["customSymbols"] = custom_specs
            value = _call(executable, session_id, "place_%02d" % index, PLACE_JS, cli_ev, args, 180000, invocations)
            if value.get("identity") and identity is None:
                identity = value["identity"]
                page_uuid = value.get("pageUuid", "") or ""
                project_uuid = value.get("projectId", "") or identity.get("projectId", "")
                created_name = value.get("createdProjectName") or created_name
            if value.get("custom"):
                custom_created.update(value.get("custom"))
            placed.extend(value.get("placed", []))
            place_errors.extend(value.get("errors", []))
            for designator, pin_rows in (value.get("pins") or {}).items():
                pins[designator] = {
                    str(row.get("pinNumber", row.get("number", ""))): row
                    for row in pin_rows
                    if isinstance(row, dict)
                }
            if index == 1:
                persist = value.get("persist", persist)
            elif isinstance(value.get("persist"), dict):
                persist = value.get("persist", persist)
        if identity is None:
            raise BackendError("placement returned no identity", 4, "interface", "write")

        # Pin maps: IR pin_map first, placed geometry as the fallback source.
        pin_maps = {}
        pin_map_source = "symbol_resolve"
        for comp in ir.get("components", []):
            designator = comp.get("designator", "")
            comp_key = comp.get("id") or designator
            page = int(comp.get("page", 1) or 1)
            pin_map = comp.get("pin_map")
            binding = comp.get("library_binding") if isinstance(comp.get("library_binding"), dict) else {}
            if binding.get("source") == "custom_symbol":
                # Project-library placeholder symbol: placed for layout only.
                # Its connectivity is not covered by the IR pin_map contract,
                # so it is never wired (unwired diffs stay visible in review).
                pin_maps[comp_key] = {"map": {}, "basis": None, "unresolved": []}
                continue
            if isinstance(pin_map, dict) and pin_map.get("map") and not pin_map.get("unresolved"):
                pin_maps[comp_key] = pin_map
                continue
            if comp.get("pin_geometry") == "unresolved_dense":
                pin_maps[comp_key] = pin_map if isinstance(pin_map, dict) else {"map": {}, "basis": None, "unresolved": []}
                continue
            placed_pins = pins.get(sch_plan.placed_key(designator, page)) or pins.get(designator) or {}
            if placed_pins:
                pin_maps[comp_key] = sch_plan.build_pin_map(
                    comp.get("symbol_class"),
                    (comp.get("symbol_ref") or {}).get("pin_numbering_rule"),
                    [pin.get("number", "") for pin in comp.get("pins", [])],
                    list(placed_pins.values()),
                )
                pin_map_source = "placed_geometry"
            else:
                pin_maps[comp_key] = pin_map or {"map": {}, "basis": None, "unresolved": []}

        wiring = sch_plan.plan_wiring(ir, pins, pin_maps)
        wiring.update({"schema_version": "1.0", "run_id": ir.get("run_id", ""), "pin_map_source": pin_map_source})
        dump_json(cli_ev / "write_plan_wiring.json", wiring)

        wires = wiring.get("wires", [])
        labels = wiring.get("labels", [])
        operations = [("wire", item) for item in wires] + [("label", item) for item in labels]
        op_batches = _chunks(operations, WIRE_BATCH) or [[]]
        wires_added = 0
        labels_added = 0
        wire_errors = []
        for index, batch in enumerate(op_batches, 1):
            batch_wires = [item for kind, item in batch if kind == "wire"]
            batch_labels = [item for kind, item in batch if kind == "label"]
            if not batch_wires and not batch_labels:
                continue
            value = _call(
                executable, session_id, "wire_%02d" % index, WIRE_JS, cli_ev,
                {"identity": identity, "wires": batch_wires, "labels": batch_labels}, 180000, invocations,
            )
            wires_added += int(value.get("wiresOk", 0))
            labels_added += int(value.get("labelsOk", 0))
            for row in value.get("wireErrors", []):
                wire_errors.append({"stage": "wire", **row})
            for row in value.get("labelErrors", []):
                wire_errors.append({"stage": "label", **row})

        value = _call(
            executable, session_id, "export", EXPORT_JS, cli_ev,
            {"identity": identity, "pageUuid": page_uuid}, 180000, invocations,
        )
        persist = value.get("persist", persist)
        consistent = value.get("consistent", consistent)
        netlist_text = value.get("netlist", "") or ""
        project_roots = value.get("projectRoots") or []
        opened_pages = value.get("openedPages") or []
        open_errors = value.get("openErrors") or []
        netlist_pages = value.get("netlist_pages") or []

    # The context manager closes + destroys our session in its finally block, so
    # the lifecycle outcome is only final once the with block has exited.
    session_closed = handle.get("closed")
    session_destroyed = handle.get("destroyed")
    session_close_error = handle.get("close_error", "")

    # Python owns the netlist file; scrub URLs and drive paths before writing.
    safe_netlist = scrub_paths(netlist_text.replace("\r\n", "\n").replace("\r", "\n"))
    netlist_path = project_dir / "netlist_protel2.txt"
    netlist_path.write_text(safe_netlist, encoding="utf-8", newline="\n")
    netlist_sha = sha256_text(safe_netlist)

    pages = identity.get("pages") or []
    place_result = {
        "identity": identity,
        "page_uuid": page_uuid,
        "project_id": project_uuid,
        "pages": pages,
        "opened_pages": opened_pages,
        "open_errors": open_errors,
        "placed": placed,
        "errors": place_errors,
        "pins": pins,
        "persist": persist,
        "netlist_chars": len(safe_netlist),
        "custom_symbols": custom_created,
    }
    dump_json(cli_ev / "place_result.json", place_result)

    format_validate = {"attempted": False, "ok": None, "summary": "", "problems": [], "pages": 0}
    if options.get("format_validate", True) and (env.get("cli_commands") or {}).get("format") and project_roots and pages:
        per_page = []
        for pm in pages:
            located = ""
            for root in project_roots:
                candidate = Path(root) / created_name / "sch" / str(pm.get("schematicName", "")) / (
                    str(pm.get("pageName", "")) + ".esch2"
                )
                if candidate.is_file():
                    located = str(candidate)
                    break
            if located:
                per_page.append(_format_validate(executable, located))
        if per_page:
            problems = []
            for row in per_page:
                problems.extend(row.get("problems", []))
            summaries = [row.get("summary") for row in per_page if isinstance(row.get("summary"), dict)]
            format_validate = {
                "attempted": True,
                "ok": all(row.get("ok") for row in per_page),
                "summary": {
                    "pages": len(per_page),
                    "error": sum(int(row.get("error", 0)) for row in summaries),
                    "warning": sum(int(row.get("warning", 0)) for row in summaries),
                    "info": sum(int(row.get("info", 0)) for row in summaries),
                },
                "problems": problems[:5],
                "pages": len(per_page),
            }

    degraded = bool(
        place_errors or wire_errors or wiring.get("conflicts") or persist.get("ok") is False
        or placement.get("unplaceable") or open_errors or len(opened_pages) < len(pages)
        or custom_specs
    )
    for row in wiring.get("unwired_pins", []):
        if row.get("reason") != "no_net":
            degraded = True
            break

    report = {
        "schema_version": "1.1",
        "backend": "cli-source",
        "requested_backend": "auto",
        "write_ok": bool(placed),
        "editable_project": bool(placed),
        "b2_pass": None,
        "b2_pass_authority": "verify_report.json",
        "verifiable": True,
        "degraded": degraded,
        "degradation_kind": "write_partial" if degraded else "none",
        "relative_to": "out_dir",
        "project_dir": str(run_id) + "_cli",
        "netlist_file": str(run_id) + "_cli/netlist_protel2.txt",
        "netlist_sha256": netlist_sha,
        "client": {"cli_command": info.get("cli_command", ""), "client_version": env.get("client_version", "")},
        "session": {
            "opened": True,
            "invocations": len(invocations),
            "invocation_names": invocations,
            "closed": bool(session_closed),
            "destroyed": bool(session_destroyed),
            "close_error": session_close_error,
        },
        "project": {
            "uuid": project_uuid,
            "name": created_name,
            "schematic_name": pages[0].get("schematicName", "") if pages else "",
            "page_name": pages[0].get("pageName", "") if pages else "",
            "page_count": len(pages),
            "pages": [
                {"page": pm.get("page", index + 1), "schematic_name": pm.get("schematicName", ""),
                 "page_name": pm.get("pageName", "")}
                for index, pm in enumerate(pages)
            ],
        },
        "placement": {"requested": len(ir.get("components", [])), "placed": len(placed), "errors": place_errors,
                      "unplaceable": placement.get("unplaceable", [])},
        "custom_symbols": {
            "requested": len(custom_specs),
            "created": sum(1 for row in custom_created.values() if isinstance(row, dict) and row.get("ok")),
            "failed": [{"device_name": k, **v} for k, v in sorted(custom_created.items())
                       if not (isinstance(v, dict) and v.get("ok"))],
            "details": {k: v for k, v in sorted(custom_created.items())},
        },
        "wiring": {
            "wires_added": wires_added,
            "labels_added": labels_added,
            "errors": wire_errors,
            "unwired_pins": wiring.get("unwired_pins", []),
            "conflicts": wiring.get("conflicts", []),
        },
        "barriers": {
            "persist": {"ok": bool(persist.get("ok")), "waited_ms": persist.get("waitedMs", 0)},
            "consistent": {"ok": bool(consistent.get("ok")), "timeout": bool(consistent.get("timeout"))},
        },
        "format_validate": format_validate,
        "pin_map_source": pin_map_source,
        "skipped": [],
    }
    return str(project_dir), report


def _format_validate(executable, file_path):
    result = {"attempted": True, "ok": False, "summary": "", "problems": []}
    try:
        _code, stdout, _stderr = cli_bridge.run_cli(
            executable, ["format", "validate", "--file", str(file_path)], timeout_s=60
        )
    except cli_bridge.CliError as exc:
        result["summary"] = "cli_" + exc.kind
        return result
    try:
        payload = cli_bridge.envelope(stdout)
    except cli_bridge.CliError:
        result["summary"] = "no_envelope"
        return result
    value = payload.get("value") or {}
    result["ok"] = bool(payload.get("ok") and value.get("ok"))
    summary = value.get("summary") or {}
    if isinstance(summary, dict):
        result["summary"] = {
            "error": int(summary.get("error", 0)),
            "warning": int(summary.get("warning", 0)),
            "info": int(summary.get("info", 0)),
        }
    else:
        result["summary"] = scrub_paths(str(summary))[:200]
    problems = value.get("problems") or []
    for row in problems[:5]:
        if isinstance(row, dict):
            result["problems"].append(
                {
                    "severity": row.get("severity", ""),
                    "code": row.get("code", ""),
                    "message": scrub_paths(str(row.get("message", "")))[:200],
                }
            )
    return result


# ---------------------------------------------------------------------------
# verify (independent readback of the exported Protel2 netlist)
# ---------------------------------------------------------------------------


def verify(ir, out_dir, backend_report=None):
    from verify_roundtrip import NetlistFormatError, parse_protel2  # local import: avoids a load cycle

    report = backend_report or {}
    out_dir = Path(out_dir)
    netlist_rel = report.get("netlist_file") or ""
    netlist_path = (out_dir / netlist_rel) if netlist_rel else None
    actual = {"designators": [], "nets": {}}
    if netlist_path is None or not netlist_path.is_file():
        return {
            "verifiable": False,
            "source": None,
            "actual": actual,
            "checks": {"netlist_present": False},
            "diffs": [{"kind": "netlist_unreadable", "reason": "netlist_protel2.txt missing"}],
        }
    text = netlist_path.read_text(encoding="utf-8")
    source = {
        "kind": "protel2_netlist",
        "method": "sch_Netlist.getNetlist",
        "format": "Protel2",
        "file": netlist_rel,
        "chars": len(text),
        "sha256": sha256_text(text),
    }
    try:
        parsed = parse_protel2(text)
    except NetlistFormatError as exc:
        kind = "netlist_empty" if "empty" in str(exc) else "netlist_unreadable"
        return {"verifiable": True, "source": source, "actual": actual,
                "checks": {"netlist_present": True, "netlist_parsed": False},
                "diffs": [{"kind": kind, "detail": str(exc)}]}
    actual = {"designators": parsed["designators"], "nets": parsed["nets"]}
    checks = {"netlist_present": True, "netlist_parsed": True}
    place_file = out_dir / (report.get("project_dir") or "") / "evidence" / "cli" / "place_result.json"
    if place_file.is_file():
        placement = load_json(place_file)
        placed_designators = sorted(row.get("designator", "") for row in placement.get("placed", []))
        checks["placement_matches_netlist"] = bool(placed_designators) and placed_designators == parsed["designators"]
    return {"verifiable": True, "source": source, "actual": actual, "checks": checks, "diffs": []}
