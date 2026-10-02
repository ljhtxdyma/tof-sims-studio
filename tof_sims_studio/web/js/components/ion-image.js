/* Ion-image canvas renderer: colormaps, colorbar, scale bar, ROI drag. */

import { THEME } from '../theme.js';

export const COLORMAPS = {
  inferno: [
    [0, 0, 4], [22, 11, 57], [66, 10, 104], [106, 23, 110], [147, 38, 103],
    [188, 55, 84], [221, 81, 58], [243, 120, 25], [252, 165, 10], [246, 215, 70],
    [252, 255, 164],
  ],
  viridis: [
    [68, 1, 84], [72, 33, 115], [67, 62, 133], [56, 88, 140], [45, 112, 142],
    [37, 133, 142], [30, 155, 138], [53, 183, 121], [109, 205, 89], [180, 222, 44],
    [253, 231, 37],
  ],
  gray: [[0, 0, 0], [255, 255, 255]],
  fire: [
    [0, 0, 0], [120, 10, 0], [200, 50, 0], [255, 120, 0], [255, 200, 40], [255, 255, 220],
  ],
};

function sampleColormap(name, t) {
  const stops = COLORMAPS[name] || COLORMAPS.inferno;
  const clamped = Math.max(0, Math.min(1, t));
  const scaled = clamped * (stops.length - 1);
  const i = Math.min(stops.length - 2, Math.floor(scaled));
  const f = scaled - i;
  const a = stops[i]; const b = stops[i + 1];
  return [
    Math.round(a[0] + (b[0] - a[0]) * f),
    Math.round(a[1] + (b[1] - a[1]) * f),
    Math.round(a[2] + (b[2] - a[2]) * f),
  ];
}

export class IonImageCanvas {
  constructor(container) {
    this.container = container;
    this.canvas = document.createElement('canvas');
    container.appendChild(this.canvas);
    this.ctx = this.canvas.getContext('2d');
    this.image = null;        // {width, height, counts, stats, pixel_size_um, label}
    this.colormap = 'inferno';
    this.scalePct = [0, 100]; // display intensity window (%)
    this._legendWidth = 46;
    this.onRoi = null;
    this._roiStart = null; // active endpoints in source-image pixels
    this._roiNow = null;
    this._roi = null; // completed ROI in image pixels, matching the reported stats
    this._destroyed = false;
    this._paintFrame = null;
    this._bind();
    this._ro = new ResizeObserver(() => this.draw());
    this._ro.observe(container);
    // The container may still be hidden at mount (view switch): ResizeObserver
    // fires once with a 0×0 box and nothing repaints when it becomes visible.
    // requestAnimationFrame until the box has real pixels, then draw.
    const firstPaint = () => {
      if (this._destroyed) return;
      if (container.clientWidth > 0 && container.clientHeight > 0) {
        this.draw();
        return;
      }
      this._paintFrame = requestAnimationFrame(firstPaint);
    };
    this._paintFrame = requestAnimationFrame(firstPaint);
  }

  setImage(image) {
    this.image = image;
    this.rgb = null;
    this._roiStart = null;
    this._roiNow = null;
    this._roi = null;
    this.draw();
  }

  /* RGB overlay: channels = {r, g, b} of {counts, stats} payloads. */
  setRgb(channels, meta) {
    this.image = meta || this.image;
    this.rgb = channels;
    this._roiStart = null;
    this._roiNow = null;
    this._roi = null;
    this.draw();
  }

  setColormap(name) {
    this.colormap = name;
    this.rgb = null;
    this.draw();
  }

  getRoi() { return this._roi ? { ...this._roi } : null; }

  // Restore a completed selection in source pixels after a view remount. Its
  // statistics remain the original result; resizing only changes the outline.
  restoreRoi(bounds) {
    if (!this.image || !bounds || !['x0', 'y0', 'x1', 'y1'].every((key) => Number.isInteger(bounds[key]))
      || bounds.x0 < 0 || bounds.y0 < 0 || bounds.x1 < bounds.x0 || bounds.y1 < bounds.y0
      || bounds.x1 >= this.image.width || bounds.y1 >= this.image.height) this._roi = null;
    else this._roi = { x0: bounds.x0, y0: bounds.y0, x1: bounds.x1, y1: bounds.y1 };
    this._roiStart = null; this._roiNow = null;
    this.draw();
  }

  destroy() {
    this._destroyed = true;
    this._roiStart = null;
    this._roiNow = null;
    this.onRoi = null;
    cancelAnimationFrame(this._paintFrame);
    this._ro.disconnect();
    this.canvas.remove();
  }

  _fit() {
    const dpr = window.devicePixelRatio || 1;
    const cw = this.container.clientWidth || 300;
    const ch = this.container.clientHeight || 300;
    this.canvas.width = Math.round(cw * dpr);
    this.canvas.height = Math.round(ch * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.w = cw;
    this.h = ch;
  }

  _imageRect() {
    if (!this.image) return null;
    const iw = this.image.width; const ih = this.image.height;
    const pad = this._legendWidth;
    const availW = this.w - pad - 12; const availH = this.h - 12;
    const scale = Math.min(availW / iw, availH / ih);
    const w = iw * scale; const h = ih * scale;
    return { x: 8, y: 8, w, h, scale };
  }

  draw() {
    if (this._destroyed) return;
    this._fit();
    const ctx = this.ctx;
    ctx.clearRect(0, 0, this.w, this.h);
    ctx.fillStyle = THEME.chartBg;
    ctx.fillRect(0, 0, this.w, this.h);
    if (!this.image) return;

    const { counts, width, height } = this.image;
    let min = Infinity; let max = -Infinity;
    for (const v of counts) { if (v < min) min = v; if (v > max) max = v; }
    if (!isFinite(min) || !isFinite(max)) return;
    if (max <= min) max = min + 1;

    const loV = min + (max - min) * (this.scalePct[0] / 100);
    const hiV = min + (max - min) * (this.scalePct[1] / 100);
    const span = Math.max(hiV - loV, 1e-12);
    // Labels are part of the plot layout, including a long RGB total. Reserve
    // their actual width rather than clipping them against a fixed strip.
    ctx.font = '10.5px "Cascadia Mono", Consolas, monospace';
    const legendLabels = this.rgb
      ? ['r', 'g', 'b'].map((key) => `${key.toUpperCase()}: ${Math.round(this.rgb[key].stats.sum).toLocaleString()}`)
      : [fmt(loV), fmt(hiV)];
    const labelWidth = Math.max(...legendLabels.map((label) => ctx.measureText(label).width));
    this._legendWidth = (this.rgb ? 8 : 28) + labelWidth + 8;
    const rect = this._imageRect();
    if (!rect || rect.scale <= 0) return;

    // offscreen pixel buffer then scale up (image smoothing)
    const buf = document.createElement('canvas');
    buf.width = width; buf.height = height;
    const bctx = buf.getContext('2d');
    const img = bctx.createImageData(width, height);
    if (this.rgb) {
      // three channels, each independently normalized to its own maximum
      const chan = [this.rgb.r, this.rgb.g, this.rgb.b].map((ch) => {
        let cmax = 0;
        for (const v of ch.counts) if (v > cmax) cmax = v;
        const scale = cmax > 0 ? 255 / cmax : 0;
        return { values: ch.counts, scale };
      });
      for (let i = 0; i < counts.length; i++) {
        for (let c = 0; c < 3; c++) {
          img.data[i * 4 + c] = Math.min(255, Math.round(chan[c].values[i] * chan[c].scale));
        }
        img.data[i * 4 + 3] = 255;
      }
    } else {
      for (let i = 0; i < counts.length; i++) {
        const t = (counts[i] - loV) / span;
        const [r, g, b] = sampleColormap(this.colormap, t);
        img.data[i * 4] = r; img.data[i * 4 + 1] = g; img.data[i * 4 + 2] = b;
        img.data[i * 4 + 3] = 255;
      }
    }
    bctx.putImageData(img, 0, 0);
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = 'high';
    ctx.drawImage(buf, rect.x, rect.y, rect.w, rect.h);
    ctx.strokeStyle = THEME.panelBorder;
    ctx.strokeRect(rect.x, rect.y, rect.w, rect.h);

    // colorbar (single-channel mode only)
    if (!this.rgb) {
      const cbX = rect.x + rect.w + 10;
      const cbW = 14;
      const cbH = rect.h;
      for (let yy = 0; yy < cbH; yy++) {
        const t = 1 - yy / Math.max(1, cbH - 1);
        const [r, g, b] = sampleColormap(this.colormap, t);
        ctx.fillStyle = `rgb(${r},${g},${b})`;
        ctx.fillRect(cbX, rect.y + yy, cbW, 1.5);
      }
      ctx.strokeStyle = THEME.colorbarBorder;
      ctx.strokeRect(cbX, rect.y, cbW, cbH);
      ctx.fillStyle = THEME.axisText;
      ctx.font = '10.5px "Cascadia Mono", Consolas, monospace';
      ctx.textAlign = 'left';
      ctx.fillText(fmt(hiV), cbX + cbW + 4, rect.y + 8);
      ctx.fillText(fmt(loV), cbX + cbW + 4, rect.y + cbH - 2);
    } else {
      // RGB legend: channel labels under their own color chips
      ctx.font = '10.5px "Cascadia Mono", Consolas, monospace';
      ctx.textAlign = 'left';
      const legend = [
        ['R', this.rgb.r, '#ff5f57'], ['G', this.rgb.g, '#3fb950'], ['B', this.rgb.b, '#4d9fff'],
      ];
      legend.forEach(([key, ch, color], idx) => {
        const lx = rect.x + rect.w + 8;
        const ly = rect.y + 14 + idx * 40;
        ctx.fillStyle = color;
        ctx.fillRect(lx, ly, 12, 12);
        ctx.fillStyle = THEME.axisText;
        ctx.fillText(`${key}: ${Math.round(ch.stats.sum).toLocaleString()}`, lx, ly + 26);
      });
    }

    // A 1/2/5 physical length must fit the image, even for a field below 10 µm.
    const umPerPx = this.image.pixel_size_um || 0;
    if (Number.isFinite(umPerPx) && umPerPx > 0 && rect.h >= 40) {
      const target = niceScaleLength((rect.w * 0.3 / rect.scale) * umPerPx);
      const barLen = (target / umPerPx) * rect.scale;
      const label = scaleLengthLabel(target);
      ctx.font = '11px "Cascadia Mono", Consolas, monospace';
      const plateWidth = Math.max(barLen, ctx.measureText(label).width) + 12;
      if (target > 0 && Number.isFinite(barLen) && plateWidth <= rect.w - 12) {
        const left = rect.x + 6, top = rect.y + rect.h - 36;
        const center = left + plateWidth / 2;
        ctx.fillStyle = 'rgba(17,24,39,0.9)';
        ctx.fillRect(left, top, plateWidth, 30);
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(center - barLen / 2, top + 22, barLen, 4);
        ctx.textAlign = 'left';
        ctx.fillText(label, center - ctx.measureText(label).width / 2, top + 13);
      }
    }

    // Completed boundaries use pixel coordinates so resize/colormap redraws
    // retain the same region as the statistics. The upper index is inclusive.
    let roi = this._roi && {
      x: rect.x + this._roi.x0 * rect.scale, y: rect.y + this._roi.y0 * rect.scale,
      w: (this._roi.x1 - this._roi.x0 + 1) * rect.scale,
      h: (this._roi.y1 - this._roi.y0 + 1) * rect.scale,
    };
    if (this._roiStart && this._roiNow) {
      roi = {
        x: rect.x + Math.min(this._roiStart.x, this._roiNow.x) * rect.scale,
        y: rect.y + Math.min(this._roiStart.y, this._roiNow.y) * rect.scale,
        w: Math.abs(this._roiNow.x - this._roiStart.x) * rect.scale,
        h: Math.abs(this._roiNow.y - this._roiStart.y) * rect.scale,
      };
    }
    if (roi) {
      ctx.save();
      ctx.strokeStyle = '#111827';
      ctx.lineWidth = 3.5;
      ctx.strokeRect(roi.x, roi.y, roi.w, roi.h);
      ctx.strokeStyle = '#ffffff';
      ctx.lineWidth = 1.5;
      ctx.setLineDash([5, 3]);
      ctx.strokeRect(roi.x, roi.y, roi.w, roi.h);
      ctx.restore();
    }
  }

  roiStats(x0, y0, x1, y1) {
    const start = this._sourcePoint(x0, y0), end = this._sourcePoint(x1, y1);
    return start && end ? this._sourceRoiStats(start.x, start.y, end.x, end.y) : null;
  }

  _sourcePoint(x, y) {
    const rect = this._imageRect();
    if (!rect || !Number.isFinite(rect.scale) || rect.scale <= 0) return null;
    return { x: (x - rect.x) / rect.scale, y: (y - rect.y) / rect.scale };
  }

  _sourceRoiStats(x0, y0, x1, y1) {
    if (!this.image) return null;
    const { width, height } = this.image;
    const px0 = Math.max(0, Math.floor(Math.min(x0, x1)));
    const px1 = Math.min(width - 1, Math.ceil(Math.max(x0, x1)));
    const py0 = Math.max(0, Math.floor(Math.min(y0, y1)));
    const py1 = Math.min(height - 1, Math.ceil(Math.max(y0, y1)));
    if (px1 < px0 || py1 < py0) return null;
    const bounds = {
      x0: px0, x1: px1, y0: py0, y1: py1,
      pixels: (px1 - px0 + 1) * (py1 - py0 + 1),
    };
    const summarize = (counts) => {
      const vals = [];
      for (let y = py0; y <= py1; y++) {
        for (let x = px0; x <= px1; x++) vals.push(counts[y * width + x]);
      }
      vals.sort((a, b) => a - b);
      const n = vals.length;
      const sum = vals.reduce((a, b) => a + b, 0);
      const mean = sum / n;
      const std = Math.sqrt(vals.reduce((a, b) => a + (b - mean) ** 2, 0) / n);
      return {
        sum, mean, std,
        min: vals[0], max: vals[n - 1],
        median: n % 2 ? vals[(n - 1) / 2] : (vals[n / 2 - 1] + vals[n / 2]) / 2,
      };
    };
    if (this.rgb) {
      // Use source counts for every selected channel, never the normalized
      // display colors or the first channel used as the canvas geometry.
      const channels = {};
      for (const key of ['r', 'g', 'b']) {
        const channel = this.rgb[key];
        if (channel && !channel.empty) channels[key] = { label: channel.label || key.toUpperCase(), ...summarize(channel.counts) };
      }
      return { ...bounds, channels };
    }
    return { ...bounds, ...summarize(this.image.counts) };
  }

  _bind() {
    const c = this.canvas;
    c.addEventListener('pointerdown', (ev) => {
      this._roiStart = this._sourcePoint(ev.offsetX, ev.offsetY);
      this._roiNow = this._roiStart;
      if (!this._roiStart) return;
      c.setPointerCapture(ev.pointerId);
    });
    c.addEventListener('pointermove', (ev) => {
      if (!this._roiStart) return;
      this._roiNow = this._sourcePoint(ev.offsetX, ev.offsetY);
      this.draw();
    });
    c.addEventListener('pointerup', (ev) => {
      if (!this._roiStart) return;
      const end = this._sourcePoint(ev.offsetX, ev.offsetY);
      const stats = end ? this._sourceRoiStats(this._roiStart.x, this._roiStart.y, end.x, end.y) : null;
      this._roi = stats ? { x0: stats.x0, x1: stats.x1, y0: stats.y0, y1: stats.y1 } : null;
      this._roiStart = null;
      this._roiNow = null;
      this.draw();
      if (this.onRoi) this.onRoi(stats);
    });
    c.addEventListener('pointercancel', () => {
      this._roiStart = null;
      this._roiNow = null;
      this.draw();
    });
  }
}

export const COLORMAP_NAMES = Object.keys(COLORMAPS);

function fmt(v) {
  if (v >= 1e6) return `${(v / 1e6).toFixed(2)}M`;
  if (v >= 1e3) return `${(v / 1e3).toFixed(1)}k`;
  if (v >= 10) return v.toFixed(0);
  if (v >= 1) return v.toFixed(1);
  return v.toFixed(2);
}

function niceScaleLength(maximum) {
  if (!Number.isFinite(maximum) || maximum <= 0) return 0;
  const decade = 10 ** Math.floor(Math.log10(maximum));
  const fraction = maximum / decade;
  return (fraction >= 5 ? 5 : fraction >= 2 ? 2 : 1) * decade;
}

function scaleLengthLabel(micrometres) {
  const [value, unit] = micrometres >= 1000 ? [micrometres / 1000, 'mm']
    : micrometres >= 1 ? [micrometres, 'µm'] : [micrometres * 1000, 'nm'];
  return `${Number(value.toPrecision(3))} ${unit}`;
}
