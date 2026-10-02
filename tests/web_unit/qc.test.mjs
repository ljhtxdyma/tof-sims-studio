import assert from 'node:assert/strict';
import test from 'node:test';

const preferences = new Map([['tss.lang', 'en']]);
globalThis.localStorage = {
  getItem: (key) => preferences.get(key) ?? null,
  setItem: (key, value) => preferences.set(key, value),
};
const { mount, unmount, renderCalibration } = await import('../../tof_sims_studio/web/js/views/qc.js');
const { store } = await import('../../tof_sims_studio/web/js/store.js');
const { setLang } = await import('../../tof_sims_studio/web/js/i18n.js');

function automatic(overrides = {}) {
  return {
    status: 'applied', sqrt_slope: 1.0001, sqrt_intercept: 0.0001,
    rms_residual_ppm: 11.6, matched_locks: [{
      label: 'Na+', exact_mass: 22.9892, observed_mass: 22.98,
      uncorrected_error_da: -0.0092, fit_residual_ppm: 2.25,
      peak_intensity: 1000,
    }], ...overrides,
  };
}

function field(html, name) {
  return html.match(new RegExp(`data-qc-field="${name}">([^<]*)</td>`))?.[1];
}

test('QC displays supplied post-fit residual and pre-fit delta as separate evidence', () => {
  const html = renderCalibration(automatic());
  assert.equal(field(html, 'before-error-da'), '-0.009200');
  assert.equal(field(html, 'fit-residual-ppm'), '2.250');
  assert.equal(field(html, 'rms'), '11.600');
  assert.doesNotMatch(html, /data-qc-not-applied/);
  assert.match(html, /class="qc-table-scroll" tabindex="0" role="region"/);
});

test('QC never substitutes the raw error or an ambiguous residual for absent fit evidence', () => {
  const html = renderCalibration(automatic({ matched_locks: [{
    label: 'Na+', exact_mass: 22.9892, observed_mass: 22.98,
    uncorrected_error_da: -0.0092, residual_ppm: 987,
  }] }));
  assert.equal(field(html, 'fit-residual-ppm'), '—');
  assert.equal(field(html, 'before-error-da'), '-0.009200');
  assert.equal(field(html, 'calibrated'), undefined);
  assert.equal(field(html, 'intensity'), undefined);
});

test('excluded reference residuals are displayed from the fit payload', () => {
  const html = renderCalibration(automatic({ excluded_locks: [{
    label: 'Ga+', exact_mass: 68.925, fit_residual_ppm: -300.125,
    residual_ppm: 999, reason: 'dominant_peak_intensity_excluded',
  }] }));
  assert.equal(field(html, 'excluded-fit-residual-ppm'), '-300.125');
  assert.doesNotMatch(html, />999/);
});

test('rejected trial-fit diagnostics explicitly state that calibration was not applied', () => {
  const html = renderCalibration(automatic({ status: 'not_applied', reason: 'lock_mass_rms_exceeds_limit' }));
  assert.match(html, /data-qc-not-applied/);
  assert.equal(field(html, 'fit-residual-ppm'), '2.250');
});

test('no-fit legacy exclusion data is never mislabeled as a fitted residual', () => {
  const html = renderCalibration({
    status: 'not_applied', reason: 'fewer_than_three_lock_masses',
    excluded_locks: [{ exact_mass: 23, observed_mass: 22.9, fit_residual_ppm: 4347.8 }],
  });
  assert.equal(field(html, 'rms'), '—');
  assert.equal(field(html, 'excluded-fit-residual-ppm'), '—');
  assert.doesNotMatch(html, /data-qc-not-applied/);
});

test('manual calibrated masses are shown verbatim without inventing missing intensity', () => {
  const html = renderCalibration(automatic({ matched_locks: [{
    label: 'reference 1', exact_mass: 100, observed_mass: 99.9,
    calibrated_mass: 100.00015, fit_residual_ppm: -1.5,
  }] }));
  assert.equal(field(html, 'calibrated'), '100.000150');
  assert.equal(field(html, 'fit-residual-ppm'), '-1.500');
  assert.equal(field(html, 'before-error-da'), undefined);
  assert.equal(field(html, 'intensity'), undefined);
});

test('nonfinite evidence stays unavailable and server strings are escaped', () => {
  const html = renderCalibration(automatic({
    model: '<img src=x>', warnings: ['<script>alert(1)</script>'],
    matched_locks: [{ label: '<b>Na+</b>', exact_mass: Infinity, fit_residual_ppm: NaN }],
  }));
  assert.equal(field(html, 'exact'), '—');
  assert.equal(field(html, 'fit-residual-ppm'), '—');
  assert.match(html, /&lt;b&gt;Na\+&lt;\/b&gt;/);
  assert.match(html, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
  assert.doesNotMatch(html, /<img|<script|<b>/);
});

test('manual fit warning codes are translated while unfamiliar warning evidence is preserved', () => {
  const warnings = ['two_point_fit_has_no_independent_residual_check',
    { code: 'spectrum_extends_beyond_reference_range', message: 'server explanation' },
    { code: 'new_engine_warning', message: 'Preserve this <evidence>' }];
  setLang('en');
  const english = renderCalibration(automatic({ warnings }));
  assert.match(english, /two-parameter model can fit two references exactly/);
  assert.match(english, /Calibration outside that range is extrapolated/);
  assert.match(english, /Preserve this &lt;evidence&gt;/);
  assert.doesNotMatch(english, /two_point_fit_has_no_independent_residual_check/);
  setLang('zh');
  const chinese = renderCalibration(automatic({ warnings }));
  assert.match(chinese, /两个参考点可被两参数模型精确拟合/);
  assert.match(chinese, /范围外的校准为外推/);
  setLang('en');
});

test('QC replaces and unsubscribes its mounted view across dataset and language changes', () => {
  const oldDocument = globalThis.document;
  const container = { children: [], appendChild(el) { this.children.push(el); } };
  globalThis.document = {
    createElement() {
      const body = { innerHTML: '' };
      const head = { textContent: '' };
      return {
        body, head, innerHTML: '', removed: false,
        querySelector: (selector) => selector === '.qc-body' ? body : head,
        remove() { this.removed = true; },
      };
    },
  };
  try {
    store.set({ annotation: { calibration: automatic() } });
    mount(container);
    const first = container.children[0];
    assert.equal(field(first.body.innerHTML, 'rms'), '11.600');
    mount(container);
    const second = container.children[1];
    assert.equal(first.removed, true);
    store.set({ annotation: { calibration: automatic({ rms_residual_ppm: 9 }) } });
    assert.equal(field(first.body.innerHTML, 'rms'), '11.600');
    assert.equal(field(second.body.innerHTML, 'rms'), '9.000');
    setLang('zh');
    store.emit('langchange');
    assert.equal(second.head.textContent, '质量控制');
    store.set({ dataset: { path: 'replacement.raw' }, annotation: null });
    assert.match(second.body.innerHTML, /qc-empty/);
    unmount();
    store.set({ annotation: { calibration: automatic() } });
    assert.match(second.body.innerHTML, /qc-empty/);
  } finally {
    unmount();
    setLang('en');
    store.set({ annotation: null });
    globalThis.document = oldDocument;
  }
});
