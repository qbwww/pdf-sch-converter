const need = (obj, path, fn) => {
  if (!obj || typeof obj[fn] !== 'function') throw new Error('EDA_SURFACE_MISSING: ' + path + '.' + fn);
};
const a = __CLI__.args;
const id = a.identity;
const out = { retried: false };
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
const tabId = await eda.dmt_EditorControl.openDocument(a.pageUuid);
if (!tabId) throw new Error('EDA_OPEN_DOCUMENT_FAILED');
out.docReady = await eda.dmt_EditorControl.waitForDocumentReady(tabId, 60000);
out.activated = await eda.dmt_EditorControl.activateDocument(tabId);
const consistent = await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 60000 });
out.consistent = (consistent && typeof consistent === 'object')
  ? { ok: !!consistent.ok, timeout: !!consistent.timeout }
  : { ok: false, timeout: false };
let netlist = await eda.sch_Netlist.getNetlist('Protel2');
if (!netlist) {
  out.retried = true;
  await eda.sch_SourceDocument.waitForPersistReady({ projectId: id.projectId });
  await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 60000 });
  netlist = await eda.sch_Netlist.getNetlist('Protel2');
}
out.netlist = netlist || '';
try {
  out.projectRoots = await eda.sys_FileSystem.getProjectsPaths();
} catch (e) {
  out.projectRoots = [];
}
return out;
