if (!eda.lib_Device || typeof eda.lib_Device.search !== 'function') return { __surface: 'EDA_SURFACE_MISSING: lib_Device.search' };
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
const kws = __CLI__.args.keywords;
const limit = __CLI__.args.limit;
const page = __CLI__.args.page;
const out = {};
if (!__libState.ok) return { __lib: __libState };
for (const kw of kws) {
  try {
    const r = await eda.lib_Device.search(kw, undefined, undefined, undefined, limit, page);
    out[kw] = { ok: true, items: (r || []).map(x => ({ name: x.name || '', supplierId: x.supplierId || '', symbolUuid: x.symbolUuid || '', footprintName: x.footprintName || '', libraryUuid: x.libraryUuid || '' })) };
  } catch (e) {
    out[kw] = { ok: false, error: String(e) };
  }
}
return out;
