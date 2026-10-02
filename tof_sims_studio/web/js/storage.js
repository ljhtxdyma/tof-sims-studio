/* Preferences are optional; private browsing and malformed data cannot break boot. */
export function safeRead(key, fallback = null) {
  try { return globalThis.localStorage?.getItem(key) ?? fallback; } catch { return fallback; }
}
export function safeWrite(key, value) {
  try { globalThis.localStorage?.setItem(key, value); } catch { /* memory state remains usable */ }
}
export function readArray(key, valid = () => true) {
  try {
    const value = JSON.parse(safeRead(key, '[]'));
    return Array.isArray(value) ? value.filter(valid) : [];
  } catch { return []; }
}
