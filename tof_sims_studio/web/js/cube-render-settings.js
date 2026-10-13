/* Session-shared cube-render parameter overrides. The 3D tuner dialog writes
 * here; the ion-report dialog reads it so tuned parameters can flow into
 * one-click reports. In-memory only — no persistence, cleared on reload. */

let currentParams = null;   // null = renderer defaults

export function getCubeRenderParams() {
  return currentParams ? { ...currentParams } : null;
}

export function setCubeRenderParams(params) {
  currentParams = params && typeof params === 'object' && Object.keys(params).length
    ? { ...params }
    : null;
  return getCubeRenderParams();
}

export function clearCubeRenderParams() {
  currentParams = null;
}
