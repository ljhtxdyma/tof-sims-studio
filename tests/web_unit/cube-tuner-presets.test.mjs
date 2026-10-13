// Focused checks for the cube-tuner view presets (pure logic, no DOM).
import assert from 'node:assert/strict';
import test from 'node:test';
import {
  CUBE_TUNER_PRESETS,
  presetParams,
} from '../../tof_sims_studio/web/js/cube-tuner-presets.js';

// Mirrors PARAM_RANGES in tof_sims_studio/reporting/cube_render.py; if the
// backend tightens a range, this test fails instead of the preset 400ing.
const BACKEND_RANGES = {
  gamma: [0.2, 2.0],
  tau_target: [0.5, 20.0],
  tint_mix: [0.0, 0.95],
  clip_hi_pct: [50.0, 99.9],
  floor: [0.0, 0.5],
  smooth_xy: [0.0, 3.0],
  azimuth: [-180.0, 180.0],
  elevation: [5.0, 85.0],
  sparse_point_size: [0.2, 3.0],
  sparse_alpha: [0.05, 1.0],
  supersample: [0.3, 2.0],
};

let instance = 0;
async function withI18n(run) {
  const original = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    get: () => ({ getItem: () => null, setItem: () => {} }),
  });
  try {
    const i18n = await import(`../../tof_sims_studio/web/js/i18n.js?test=${++instance}`);
    await run(i18n);
  } finally {
    if (original) Object.defineProperty(globalThis, 'localStorage', original);
    else delete globalThis.localStorage;
  }
}

test('every preset value lies inside the backend-validated ranges', () => {
  assert.ok(CUBE_TUNER_PRESETS.length > 0);
  for (const preset of CUBE_TUNER_PRESETS) {
    for (const [name, value] of Object.entries(preset.params)) {
      const range = BACKEND_RANGES[name];
      assert.ok(range, `${preset.key}.${name} is not a known render param`);
      assert.ok(value >= range[0] && value <= range[1],
        `${preset.key}.${name}=${value} outside [${range}]`);
    }
  }
});

test('presetParams clamps to server-advertised ranges and passes values through', () => {
  const clamped = presetParams('quantum_well', { elevation: [20, 85], gamma: [0.2, 1.0] });
  assert.equal(clamped.elevation, 20);
  assert.equal(clamped.gamma, 1.0);
  const plain = presetParams('quantum_well', BACKEND_RANGES);
  assert.deepEqual(plain, { gamma: 1.3, floor: 0.05, azimuth: 30, elevation: 12 });
});

test('unknown preset keys resolve to null instead of throwing', () => {
  assert.equal(presetParams('does_not_exist', BACKEND_RANGES), null);
});

test('every preset has zh and en i18n entries', async () => {
  await withI18n((i18n) => {
    for (const preset of CUBE_TUNER_PRESETS) {
      const key = `cubetuner.preset.${preset.key}`;
      i18n.setLang('zh');
      const zh = i18n.t(key);
      assert.ok(zh && zh !== key, `missing zh entry for ${key}`);
      i18n.setLang('en');
      const en = i18n.t(key);
      assert.ok(en && en !== key && en !== zh, `missing en entry for ${key}`);
    }
  });
});
