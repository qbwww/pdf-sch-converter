let __libState = { ok: false, tries: 0, error: '' };
for (let __i = 0; __i < 12; __i++) {
  try {
    await eda.lib_Device.search('0603', undefined, undefined, undefined, 1, 1);
    __libState = { ok: true, tries: __i + 1, error: '' };
    break;
  } catch (__e) {
    __libState = { ok: false, tries: __i + 1, error: String(__e).slice(0, 120) };
    await new Promise(__r => setTimeout(__r, 1000));
  }
}
const need = (obj, path, fn) => {
  if (!obj || typeof obj[fn] !== 'function') throw new Error('EDA_SURFACE_MISSING: ' + path + '.' + fn);
};
const a = __CLI__.args;
const out = { steps: [], errors: [], placed: [], pins: {} };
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
out.surface = 'ok';
let identity = a.identity || null;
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
  let schematics = (await eda.dmt_Schematic.getAllSchematicsInfo()) || [];
  let withPages = schematics.filter(s => (s.page || []).length);
  if (!withPages.length) {
    await eda.dmt_Project.waitForReady(uuid);
    schematics = (await eda.dmt_Schematic.getAllSchematicsInfo()) || [];
    withPages = schematics.filter(s => (s.page || []).length);
  }
  let createdUuid = '';
  if (!withPages.length) {
    createdUuid = (await eda.dmt_Schematic.createSchematic()) || '';
    out.createdSchematic = !!createdUuid;
    if (!createdUuid) throw new Error('EDA_CREATE_SCHEMATIC_FAILED');
    await eda.dmt_Project.waitForReady(uuid);
    schematics = (await eda.dmt_Schematic.getAllSchematicsInfo()) || [];
    withPages = schematics.filter(s => (s.page || []).length);
  }
  const chosen = withPages.find(s => s.uuid === createdUuid) || withPages[0];
  if (!chosen) throw new Error('EDA_NO_SCHEMATIC_PAGE');
  const page = (chosen.page || [])[0];
  identity = { projectId: uuid, schematicName: chosen.name, pageName: page.name };
  out.pageUuid = page.uuid || '';
  out.schematicUuid = chosen.uuid || '';
  out.schematicsInProject = withPages.length;
}
out.identity = identity;
for (const c of (a.components || [])) {
  const res = await eda.sch_SourcePrimitiveComponent.add({
    projectId: identity.projectId, schematicName: identity.schematicName, pageName: identity.pageName,
    libraryUuid: c.library_uuid, name: c.device_name, x: c.x, y: c.y, designator: c.designator,
    properties: c.properties || {}
  });
  if (!res || !res.ok) {
    out.errors.push({ designator: c.designator, stage: 'add', error: (res && res.error) || null });
    continue;
  }
  out.placed.push({ designator: c.designator, primitiveId: (res.value || {}).primitiveId || '',
                    designatorBack: (res.value || {}).designator || '' });
}
const persisted = await eda.sch_SourceDocument.waitForPersistReady({ projectId: identity.projectId });
out.persist = (persisted && persisted.ok)
  ? { ok: true, waitedMs: (persisted.value || {}).waitedMs || 0, pendingDocs: (persisted.value || {}).pendingDocs || [] }
  : { ok: false, error: (persisted && persisted.error) || null };
for (const p of out.placed) {
  const g = await eda.sch_SourcePin.getGeometry({
    projectId: identity.projectId, schematicName: identity.schematicName, pageName: identity.pageName,
    primitiveId: p.primitiveId
  });
  if (!g || !g.ok) {
    out.errors.push({ designator: p.designator, stage: 'getGeometry', error: (g && g.error) || null });
    continue;
  }
  out.pins[p.designator] = (g.value || []).map(pin => ({
    pinNumber: String(pin.pinNumber),
    pinName: String(pin.pinName === undefined ? '' : pin.pinName),
    x: pin.x, y: pin.y, side: pin.side || ''
  }));
}
return out;
