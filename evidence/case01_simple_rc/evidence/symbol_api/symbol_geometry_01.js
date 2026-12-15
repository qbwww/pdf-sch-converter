if (!eda.lib_Symbol || typeof eda.lib_Symbol.getGeometry !== 'function') return { __surface: 'EDA_SURFACE_MISSING: lib_Symbol.getGeometry' };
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
const syms = __CLI__.args.symbols;
const out = {};
if (!__libState.ok) return { __lib: __libState };
for (const s of syms) {
  try {
    const g = await eda.lib_Symbol.getGeometry(s.symbolUuid, s.libraryUuid);
    const pins = (g && g.pins) || [];
    out[s.key] = { ok: true, pins: pins.map(p => ({ pinNumber: String(p.pinNumber === undefined ? '' : p.pinNumber), pinName: String(p.pinName === undefined ? '' : p.pinName), side: p.side || '' })) };
  } catch (e) {
    out[s.key] = { ok: false, error: String(e) };
  }
}
return out;
