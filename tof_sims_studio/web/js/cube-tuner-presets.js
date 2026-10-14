/* View presets for the 3D cube-render tuner.
 * Pure data + clamping logic (no DOM) so unit tests can pin the values against
 * the backend-validated PARAM_RANGES in reporting/cube_render.py.
 *
 * quantum_well: tuned on Examples/008 (LED on sapphire, 9 InGaN wells with a
 * ~2:1 peak-to-dip modulation). Layered stacks are horizontal; at the default
 * 28° elevation each ray slants through every well and the modulation averages
 * out. Dropping elevation towards grazing incidence (12°) keeps rays inside
 * one layer for long paths, so the wells render as distinct strata. gamma 1.3
 * widens the perceived peak/dip gap; a small floor clears background speckle.
 * See .validation/sweep_20261013 for the parameter sweep evidence. */
export const CUBE_TUNER_PRESETS = [
  {
    key: 'quantum_well',
    params: { gamma: 1.3, floor: 0.05, azimuth: 30, elevation: 12 },
  },
  {
    /* matrix: for host elements (Ga in GaN, Si in SiO2...) the signal fills the
     * whole volume; the question is whether the fill is uniform THROUGH it.
     * Default extinction (tau_target 8) saturates rays at the front faces, so a
     * uniform block renders as a hollow-looking shell. tau_target 2 keeps the
     * block translucent: brightness grows smoothly with path length, proving
     * the fill extends through depth. gamma 1.0 keeps the gradient linear. */
    key: 'matrix',
    params: { tau_target: 2.0, gamma: 1.0 },
  },
  {
    /* dopant: sparse species (Mg at ~1e-3 voxel occupancy) render as point
     * splats, where gamma/floor/tau do not apply. The default 0.8 pt splat
     * makes the dilute diffusion tail nearly invisible at report size;
     * 1.6 pt squares keep single-count voxels legible without clogging the
     * dense region. A slightly lower camera (15°) stretches the depth axis
     * on screen so the concentration gradient reads as a gradient. */
    key: 'dopant',
    params: { sparse_point_size: 1.6, sparse_alpha: 1.0, azimuth: 30, elevation: 15 },
  },
];

export function presetParams(key, ranges = {}) {
  const preset = CUBE_TUNER_PRESETS.find((entry) => entry.key === key);
  if (!preset) return null;
  const out = {};
  for (const [name, value] of Object.entries(preset.params)) {
    const range = ranges[name];
    if (Array.isArray(range) && range.length === 2
      && Number.isFinite(Number(range[0])) && Number.isFinite(Number(range[1]))) {
      out[name] = Math.min(Math.max(value, Number(range[0])), Number(range[1]));
    } else {
      out[name] = value;
    }
  }
  return out;
}
