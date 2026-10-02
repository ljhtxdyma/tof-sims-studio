/* Canvas 2D spectrum chart: zoom/pan/log-Y/hover readout/peak overlays.
 *
 * Data model: {mass: number[], intensity: number[]} (server decimation keeps
 * peaks alive). Overlays: peak marks (stems + labels), integration window
 * (shaded band + draggable boundary lines are added in the Peaks view).
 */

import { THEME } from '../theme.js';

const PADDING = { left: 64, right: 14, top: 14, bottom: 34 };

export class SpectrumChart {
  constructor(container) {
    this.container = container;
    this.canvas = document.createElement('canvas');
    this.readout = document.createElement('div');
    this.readout.className = 'chart-readout';
    container.appendChild(this.canvas);
    container.appendChild(this.readout);
    this.ctx = this.canvas.getContext('2d');

    this.data = { mass: [], intensity: [] };
    this.xMin = 0; this.xMax = 1;
    this.homeX = null;
    this.logY = false;
    this.fractionalLogY = false;
    this.yLabel = 'Counts (bins)';
    this.valueFormatter = null;
    this.references = [];
    this.marks = [];          // [{mass, label}]
    this.windowBand = null;   // [lo, hi] shaded integration window
    this.selPeak = null;      // {mass, label}
    this.hover = null;

    this._bindEvents();
    this._ro = new ResizeObserver(() => this.draw());
    this._ro.observe(container);
    this.onRangeChange = null;
    this.onHover = null;
  }

  setData(data, { reset = true } = {}) {
    this.data = data || { mass: [], intensity: [] };
    if (reset || this.homeX === null) this.resetView();
    else this.draw();
  }

  setOptions({ logY, fractionalLogY, yLabel, valueFormatter } = {}) {
    if (logY !== undefined) this.logY = logY;
    if (fractionalLogY !== undefined) this.fractionalLogY = !!fractionalLogY;
    if (yLabel !== undefined) this.yLabel = yLabel;
    if (valueFormatter !== undefined) this.valueFormatter = typeof valueFormatter === 'function' ? valueFormatter : null;
    this.draw();
  }

  setOverlays({ marks, windowBand, selPeak, references } = {}) {
    if (marks !== undefined) this.marks = marks;
    if (windowBand !== undefined) this.windowBand = windowBand;
    if (selPeak !== undefined) this.selPeak = selPeak;
    if (references !== undefined) this.references = references;
    this.draw();
  }

  setRange(lo, hi) {
    if (!(isFinite(lo) && isFinite(hi)) || hi <= lo) return;
    this.xMin = lo; this.xMax = hi;
    this.canvas.dataset.xRange = `${lo.toFixed(3)},${hi.toFixed(3)}`;
    this.draw();
    if (this.onRangeChange) this.onRangeChange(lo, hi);
  }

  resetView() {
    const { mass } = this.data;
    if (mass.length) {
      this.xMin = Math.min(mass[0], 0);
      this.xMax = mass[mass.length - 1];
      if (this.xMax - this.xMin < 1e-6) this.xMax = this.xMin + 1;
    }
    this.homeX = [this.xMin, this.xMax];
    this.canvas.dataset.xRange = `${this.xMin.toFixed(3)},${this.xMax.toFixed(3)}`;
    this.draw();
    if (this.onRangeChange) this.onRangeChange(this.xMin, this.xMax);
  }

  destroy() {
    this._ro.disconnect();
    this.canvas.remove();
    this.readout.remove();
  }

  /* -- geometry ------------------------------------------------------- */

  _resize() {
    const dpr = window.devicePixelRatio || 1;
    const w = this.container.clientWidth || 300;
    const h = this.container.clientHeight || 200;
    this.canvas.width = Math.round(w * dpr);
    this.canvas.height = Math.round(h * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.w = w; this.h = h;
  }

  _plotArea() {
    return {
      x: PADDING.left,
      y: PADDING.top,
      w: this.w - PADDING.left - PADDING.right,
      h: this.h - PADDING.top - PADDING.bottom,
    };
  }

  _toPxX(mass) {
    const a = this._plotArea();
    return a.x + ((mass - this.xMin) / (this.xMax - this.xMin)) * a.w;
  }

  _toMass(px) {
    const a = this._plotArea();
    return this.xMin + ((px - a.x) / a.w) * (this.xMax - this.xMin);
  }

  _yTransform() {
    const { intensity } = this.data;
    let lo = Infinity; let hi = -Infinity; let minPositive = Infinity;
    for (const v of intensity) {
      if (!Number.isFinite(v)) continue;
      if (v < lo) lo = v;
      if (v > hi) hi = v;
      if (v > 0 && v < minPositive) minPositive = v;
    }
    if (!isFinite(lo) || !isFinite(hi)) { lo = 0; hi = 1; }
    if (this.logY) {
      // Mean spectra can have sub-count intensities. Keep zero at a display
      // floor below their smallest positive value, without altering the data.
      const floor = this.fractionalLogY && Number.isFinite(minPositive)
        ? Math.max(Number.MIN_VALUE, Math.min(1, minPositive / 10)) : 1;
      lo = Math.max(lo, floor);
      hi = Math.max(hi, lo * 10);
      return { lo: Math.log10(lo), hi: Math.log10(hi), log: true, floor };
    }
    if (hi <= lo) hi = lo + 1;
    const head = (hi - lo) * 0.05;
    return { lo: Math.max(0, lo - head), hi: hi + head, log: false };
  }

  _toPxY(value, yt) {
    const a = this._plotArea();
    const v = yt.log ? Math.log10(Math.max(value, yt.floor ?? 1)) : value;
    return a.y + a.h - ((v - yt.lo) / (yt.hi - yt.lo)) * a.h;
  }

  /* -- drawing ---------------------------------------------------------- */

  draw() {
    this._resize();
    const ctx = this.ctx;
    const a = this._plotArea();
    ctx.clearRect(0, 0, this.w, this.h);
    ctx.fillStyle = THEME.chartBg;
    ctx.fillRect(0, 0, this.w, this.h);

    const yt = this._yTransform();

    // grid + ticks
    ctx.font = '11px "Cascadia Mono", Consolas, monospace';
    ctx.fillStyle = THEME.axisText;
    ctx.strokeStyle = THEME.grid;
    ctx.lineWidth = 1;
    const xTicks = axisTickLayout(this.xMin, this.xMax, a.w, {
      measureText: (label) => ctx.measureText(label).width,
    });
    for (const tick of xTicks) {
      const px = this._toPxX(tick.value);
      ctx.beginPath(); ctx.moveTo(px, a.y); ctx.lineTo(px, a.y + a.h); ctx.stroke();
      ctx.textAlign = 'center';
      ctx.fillText(tick.label, a.x + tick.labelPosition, this.h - PADDING.bottom + 16);
    }
    const yTicks = axisTickLayout(yt.lo, yt.hi, a.h, { vertical: true, kind: yt.log ? 'log' : 'counts' });
    for (const tick of yTicks) {
      const py = this._toPxY(yt.log ? 10 ** tick.value : tick.value, yt);
      ctx.beginPath(); ctx.moveTo(a.x, py); ctx.lineTo(a.x + a.w, py); ctx.stroke();
      ctx.textAlign = 'right';
      ctx.fillText(tick.label, a.x - 7, py + 4);
    }
    // official-style rotated axis title
    ctx.save();
    ctx.translate(13, a.y + a.h / 2);
    ctx.rotate(-Math.PI / 2);
    ctx.textAlign = 'center';
    ctx.fillStyle = THEME.axisTitle;
    ctx.fillText(this.yLabel || 'Counts (bins)', 0, 0);
    ctx.restore();

    // axes frame
    ctx.strokeStyle = THEME.panelBorder;
    ctx.beginPath();
    ctx.rect(a.x, a.y, a.w, a.h);
    ctx.stroke();

    // integration window band
    if (this.windowBand) {
      const [lo, hi] = this.windowBand;
      const x0 = Math.max(a.x, this._toPxX(lo));
      const x1 = Math.min(a.x + a.w, this._toPxX(hi));
      if (x1 > x0) {
        ctx.fillStyle = THEME.windowBand;
        ctx.fillRect(x0, a.y, x1 - x0, a.h);
        ctx.strokeStyle = THEME.windowLine;
        ctx.lineWidth = 1.4;
        for (const px of [this._toPxX(lo), this._toPxX(hi)]) {
          ctx.beginPath(); ctx.moveTo(px, a.y); ctx.lineTo(px, a.y + a.h); ctx.stroke();
        }
      }
    }

    // spectrum line
    const { mass, intensity } = this.data;
    if (mass.length) {
      // When zoomed out, draw into pixel columns for speed.
      ctx.strokeStyle = THEME.spectrum;
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      let started = false;
      for (let i = 0; i < mass.length; i++) {
        const px = this._toPxX(mass[i]);
        if (px < a.x - 4 || px > a.x + a.w + 4) { started = false; continue; }
        const py = this._toPxY(intensity[i], yt);
        if (!started) { ctx.moveTo(px, py); started = true; }
        else ctx.lineTo(px, py);
      }
      ctx.stroke();
      // fill under curve (linear only, subtle)
      if (!this.logY && mass.length) {
        ctx.lineTo(this._toPxX(mass[mass.length - 1]), a.y + a.h);
        ctx.lineTo(this._toPxX(mass[0]), a.y + a.h);
        ctx.closePath();
        ctx.fillStyle = THEME.spectrumFill;
        ctx.fill();
      }
    }

    // Theoretical isotope stems use relative display scaling only. They are
    // independent overlays and never replace measured samples or annotations.
    if (this.references?.length) {
      let maximum = 0;
      for (const value of intensity) if (Number.isFinite(value)) maximum = Math.max(maximum, value);
      let referenceMaximum = 1;
      for (const marker of this.references) {
        if (Number.isFinite(marker.relative_intensity)) referenceMaximum = Math.max(referenceMaximum, marker.relative_intensity);
      }
      const scale = (maximum || 1) / referenceMaximum;
      ctx.save();
      ctx.beginPath(); ctx.rect(a.x, a.y, a.w, a.h); ctx.clip();
      ctx.strokeStyle = THEME.selMarker;
      ctx.fillStyle = THEME.selMarker;
      ctx.lineWidth = 1.6;
      ctx.setLineDash([5, 3]);
      ctx.font = '10.5px "Cascadia Mono", Consolas, monospace';
      ctx.textAlign = 'center';
      let labelRight = -Infinity;
      for (const marker of this.references) {
        if (!Number.isFinite(marker.mass) || !Number.isFinite(marker.relative_intensity)
          || marker.relative_intensity < 0) continue;
        const px = this._toPxX(marker.mass);
        if (px < a.x || px > a.x + a.w) continue;
        const py = this._toPxY(scale * marker.relative_intensity, yt);
        if (py > a.y + a.h || !Number.isFinite(py)) continue;
        ctx.beginPath(); ctx.moveTo(px, a.y + a.h); ctx.lineTo(px, py); ctx.stroke();
        const label = marker.label || '';
        const half = ctx.measureText(label).width / 2;
        const labelX = Math.max(a.x + half, Math.min(px, a.x + a.w - half));
        if (half * 2 <= a.w && labelX - half >= labelRight + 6) {
          ctx.fillText(label, labelX, Math.max(a.y + 12, py - 5));
          labelRight = labelX + half;
        }
      }
      ctx.restore();
    }

    // integer mass marks (stems + labels)
    ctx.font = '10.5px "Cascadia Mono", Consolas, monospace';
    for (const mark of this.marks) {
      const px = this._toPxX(mark.mass);
      if (px < a.x + 2 || px > a.x + a.w - 2) continue;
      const peakPy = this._peakYAt(mark.mass, yt);
      if (peakPy === null) continue;
      ctx.strokeStyle = THEME.markStem;
      ctx.lineWidth = 1;
      ctx.setLineDash([3, 3]);
      ctx.beginPath(); ctx.moveTo(px, peakPy); ctx.lineTo(px, a.y + 4); ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = THEME.markText;
      ctx.textAlign = 'center';
      ctx.fillText(mark.label, px, Math.max(a.y + 12, peakPy - 5));
    }

    // selected peak marker
    if (this.selPeak) {
      const px = this._toPxX(this.selPeak.mass);
      if (px >= a.x && px <= a.x + a.w) {
        const py = this._peakYAt(this.selPeak.mass, yt);
        if (py !== null) {
          ctx.strokeStyle = THEME.selMarker;
          ctx.lineWidth = 1.8;
          ctx.beginPath(); ctx.moveTo(px, py); ctx.lineTo(px, py - 14); ctx.stroke();
          ctx.fillStyle = THEME.selMarker;
          ctx.beginPath(); ctx.arc(px, py - 16, 3, 0, Math.PI * 2); ctx.fill();
        }
      }
    }

    // hover crosshair
    if (this.hover) {
      const { px, mass: hm, value } = this.hover;
      ctx.strokeStyle = 'rgba(28, 43, 58, 0.35)';
      ctx.lineWidth = 1;
      ctx.setLineDash([4, 3]);
      ctx.beginPath(); ctx.moveTo(px, a.y); ctx.lineTo(px, a.y + a.h); ctx.stroke();
      ctx.setLineDash([]);
      const valueText = this.valueFormatter ? this.valueFormatter(value) : `${Math.round(value).toLocaleString()} cts`;
      this.readout.textContent = `m/z ${hm.toFixed(4)}  ·  ${valueText}`;
      this.readout.hidden = false;
    } else {
      this.readout.hidden = true;
    }
  }

  _peakYAt(mass, yt) {
    const { mass: ms, intensity } = this.data;
    if (!ms.length) return null;
    // nearest sample within a small window
    let best = null; let bestDist = Infinity;
    for (let i = 0; i < ms.length; i++) {
      const d = Math.abs(ms[i] - mass);
      if (d < bestDist) { bestDist = d; best = i; }
    }
    if (best === null || bestDist > (this.xMax - this.xMin) * 0.01) return null;
    return this._toPxY(intensity[best], yt);
  }

  /* -- interaction -------------------------------------------------------- */

  _bindEvents() {
    const c = this.canvas;
    let dragging = null;

    c.addEventListener('wheel', (ev) => {
      ev.preventDefault();
      const factor = ev.deltaY > 0 ? 1.15 : 1 / 1.15;
      const anchor = this._toMass(ev.offsetX);
      let lo = anchor - (anchor - this.xMin) * factor;
      let hi = anchor + (this.xMax - anchor) * factor;
      const minSpan = (this.homeX ? this.homeX[1] - this.homeX[0] : 1) * 1e-4;
      if (hi - lo < minSpan) return;
      lo = Math.max(lo, 0);
      this.setRange(lo, hi);
    }, { passive: false });

    c.addEventListener('pointerdown', (ev) => {
      dragging = { x: ev.offsetX, xMin: this.xMin, xMax: this.xMax };
      c.setPointerCapture(ev.pointerId);
    });
    c.addEventListener('pointermove', (ev) => {
      if (dragging) {
        const a = this._plotArea();
        const shift = ((ev.offsetX - dragging.x) / a.w) * (dragging.xMax - dragging.xMin);
        this.setRange(dragging.xMin + shift, dragging.xMax + shift);
        return;
      }
      const mass = this._toMass(ev.offsetX);
      const nearest = this._nearestSample(mass);
      if (nearest) {
        this.hover = { px: this._toPxX(nearest.mass), mass: nearest.mass, value: nearest.intensity };
        if (this.onHover) this.onHover(nearest.mass, nearest.intensity);
      } else {
        this.hover = null;
      }
      this.draw();
    });
    c.addEventListener('pointerup', () => { dragging = null; });
    c.addEventListener('pointerleave', () => { this.hover = null; this.draw(); });
    c.addEventListener('dblclick', () => this.resetView());
  }

  _nearestSample(mass) {
    const { mass: ms, intensity } = this.data;
    if (!ms.length) return null;
    let lo = 0; let hi = ms.length - 1;
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1;
      if (ms[mid] < mass) lo = mid; else hi = mid;
    }
    const pick = Math.abs(ms[lo] - mass) <= Math.abs(ms[hi] - mass) ? lo : hi;
    return { mass: ms[pick], intensity: intensity[pick] };
  }
}

/* -- tick + label helpers (exported for the depth chart) ------------------ */

export function niceTicks(lo, hi, count) {
  if (!(isFinite(lo) && isFinite(hi)) || hi <= lo) return [];
  const span = hi - lo;
  const step0 = span / Math.max(1, Number.isFinite(count) ? Math.min(count, 100) : 1);
  const mag = 10 ** Math.floor(Math.log10(step0));
  const norm = step0 / mag;
  const step = (norm >= 5 ? 5 : norm >= 2 ? 2 : 1) * mag;
  if (!Number.isFinite(step) || step <= 0) return [];
  const start = Math.ceil(lo / step);
  const ticks = [];
  // Index multiplication avoids cumulative floating-point drift and bounds the
  // work when a requested interval approaches floating-point resolution.
  for (let i = 0; i < 256; i++) {
    const value = (start + i) * step;
    if (value > hi + step * 1e-6) break;
    if (value >= lo && (!ticks.length || value > ticks.at(-1))) ticks.push(value);
  }
  return ticks;
}

/** Tick positions stay on the data axis; only density and label placement adapt. */
export function axisTickLayout(lo, hi, pixels, {
  vertical = false, kind = 'mass', measureText = (label) => label.length * 6.6,
} = {}) {
  if (!Number.isFinite(pixels) || pixels <= 0 || !Number.isFinite(hi - lo) || hi <= lo) return [];
  let target = Math.max(1, Math.min(12, Math.floor(pixels / (vertical ? 40 : 72))));
  if (kind === 'log') target = Math.min(target, Math.max(1, Math.floor(hi - lo)));
  const values = niceTicks(lo, hi, target).filter((value) => value >= lo && value <= hi);
  const step = values.length > 1 ? values[1] - values[0] : (hi - lo) / target;
  const labels = [];
  for (const value of values) {
    // A logarithmic y range spans at least a decade. Label whole powers of ten
    // instead of rounding fractional exponents into repeated labels.
    if (kind === 'log' && Math.abs(value - Math.round(value)) > 1e-7) continue;
    const label = kind === 'log' ? `1e${Math.round(value)}` : formatAxisValue(value, step, kind);
    const position = (value - lo) / (hi - lo) * pixels;
    const size = vertical ? 14 : measureText(label);
    if (!Number.isFinite(size) || size > pixels) continue;
    const labelPosition = vertical ? position : Math.max(size / 2, Math.min(position, pixels - size / 2));
    const left = labelPosition - size / 2;
    const right = labelPosition + size / 2;
    const previous = labels.at(-1);
    if (previous && (left < previous.right + (vertical ? 14 : 12) || previous.label === label)) continue;
    labels.push({ value, label, position, labelPosition, left, right });
  }
  return labels;
}

/** Precision follows tick separation, so high-mass narrow windows stay distinct. */
export function formatAxisValue(value, step, kind = 'mass') {
  if (!Number.isFinite(value) || !Number.isFinite(step) || step <= 0) return '—';
  let scale = 1;
  let suffix = '';
  if (kind === 'counts' && Math.abs(value) < 1e9) {
    if (Math.abs(value) >= 1e6) { scale = 1e6; suffix = 'M'; }
    else if (Math.abs(value) >= 1e3) { scale = 1e3; suffix = 'k'; }
  }
  const scaled = Math.abs(value) < step * 1e-8 ? 0 : value / scale;
  const scaledStep = step / scale;
  // Nice intervals lie on powers of ten; tolerate subtraction noise near an
  // exact power so 0.1 is not displayed as 0.10 merely due to binary rounding.
  const exponent = Math.floor(Math.log10(scaledStep * (1 + 1e-6)));
  const decimals = Math.max(0, -exponent);
  if (scaled === 0) return '0';
  if (Math.abs(scaled) >= 1e9 || decimals > 8) {
    const precision = Math.max(0, Math.min(16, Math.floor(Math.log10(Math.abs(scaled))) - exponent));
    return `${scaled.toExponential(precision)}${suffix}`;
  }
  return `${scaled.toFixed(decimals)}${suffix}`;
}
