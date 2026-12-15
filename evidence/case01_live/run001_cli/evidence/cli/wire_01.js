const need = (obj, path, fn) => {
  if (!obj || typeof obj[fn] !== 'function') throw new Error('EDA_SURFACE_MISSING: ' + path + '.' + fn);
};
const a = __CLI__.args;
const id = a.identity;
const out = { wiresOk: 0, labelsOk: 0, wireErrors: [], labelErrors: [] };
need(eda.sch_SourcePrimitiveWire, 'sch_SourcePrimitiveWire', 'add');
need(eda.sch_SourcePrimitiveAttribute, 'sch_SourcePrimitiveAttribute', 'addNetLabel');
for (const w of (a.wires || [])) {
  const res = await eda.sch_SourcePrimitiveWire.add({
    projectId: id.projectId, schematicName: id.schematicName, pageName: id.pageName,
    line: w.line, net: w.net
  });
  if (res && res.ok) out.wiresOk++;
  else out.wireErrors.push({ designator: w.designator, pin: w.pin, net: w.net, error: (res && res.error) || null });
}
for (const l of (a.labels || [])) {
  const res = await eda.sch_SourcePrimitiveAttribute.addNetLabel({
    projectId: id.projectId, schematicName: id.schematicName, pageName: id.pageName,
    net: l.net, x: l.x, y: l.y, rotation: l.rotation
  });
  if (res && res.ok) out.labelsOk++;
  else out.labelErrors.push({ net: l.net, x: l.x, y: l.y, error: (res && res.error) || null });
}
return out;
