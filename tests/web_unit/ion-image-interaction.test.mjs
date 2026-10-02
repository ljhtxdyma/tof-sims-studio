import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import { Element } from './async-test-dom.mjs';

function context2d() {
  return {
    strokes: [], fills: [], texts: [], stack: [], dash: [],
    setTransform() {}, drawImage() {}, putImageData() {},
    createImageData(w, h) { return { data: new Uint8ClampedArray(w * h * 4) }; },
    clearRect() { this.strokes = []; this.fills = []; this.texts = []; },
    strokeRect(x, y, w, h) { this.strokes.push({ x, y, w, h, color: this.strokeStyle, width: this.lineWidth, dash: [...this.dash] }); },
    fillRect(x, y, w, h) { this.fills.push({ x, y, w, h, color: this.fillStyle }); },
    fillText(text, x, y) { this.texts.push({ text, x, y, color: this.fillStyle, width: this.measureText(text).width }); },
    measureText(text) { return { width: text.length * 7 }; },
    setLineDash(dash) { this.dash = [...dash]; },
    save() { this.stack.push({ strokeStyle: this.strokeStyle, lineWidth: this.lineWidth, dash: this.dash }); },
    restore() { Object.assign(this, this.stack.pop()); },
  };
}

async function fixture({ hidden = false, width = 248, height = 190 } = {}) {
  const frames = new Map(), observers = [];
  let frameId = 0;
  const context = vm.createContext({
    window: { devicePixelRatio: 1 },
    document: { createElement(tag) {
      const element = new Element(tag);
      element.ctx = context2d();
      element.getContext = () => element.ctx;
      element.setPointerCapture = () => {};
      return element;
    } },
    ResizeObserver: class {
      constructor(callback) { this.callback = callback; observers.push(this); }
      observe() {}
      disconnect() { this.disconnected = true; }
    },
    requestAnimationFrame(callback) { frames.set(++frameId, callback); return frameId; },
    cancelAnimationFrame(id) { frames.delete(id); },
  });
  const module = new vm.SourceTextModule(await readFile(new URL('../../tof_sims_studio/web/js/components/ion-image.js', import.meta.url), 'utf8'), { context });
  await module.link(() => new vm.SyntheticModule(['THEME'], function () {
    this.setExport('THEME', { chartBg: 'white', panelBorder: 'gray', colorbarBorder: 'gray', axisText: 'black' });
  }, { context }));
  await module.evaluate();
  const container = new Element();
  container.clientWidth = hidden ? 0 : width;
  container.clientHeight = hidden ? 0 : height;
  const renderer = new module.namespace.IonImageCanvas(container);
  const reports = [];
  renderer.onRoi = (stats) => reports.push(stats);
  const data = {
    width: 4, height: 4, counts: Array.from({ length: 16 }, (_, i) => i + 1),
    stats: { sum: 136, max: 16 }, pixel_size_um: 10,
  };
  if (!hidden) renderer.setImage(data);
  return {
    renderer, container, data, reports, frames, observers,
    pointer(type, x, y) {
      for (const callback of renderer.canvas.listeners.get(type) || []) callback({ offsetX: x, offsetY: y, pointerId: 1 });
    },
    select() {
      const rect = renderer._imageRect();
      const start = [rect.x + rect.scale * 1.2, rect.y + rect.scale * 1.2];
      const end = [rect.x + rect.scale * 1.8, rect.y + rect.scale * 1.8];
      this.pointer('pointerdown', ...start);
      this.pointer('pointermove', ...end);
      this.pointer('pointerup', ...end);
    },
    outline() { return renderer.ctx.strokes.find((stroke) => stroke.color === '#ffffff' && stroke.width === 1.5); },
  };
}

test('released ROI keeps a visible boundary covering exactly the reported image pixels', async () => {
  const f = await fixture();
  f.select();
  const stats = f.reports[0];
  assert.deepEqual([stats.x0, stats.y0, stats.x1, stats.y1, stats.pixels, stats.sum], [1, 1, 2, 2, 4, 34]);
  const rect = f.renderer._imageRect();
  const border = f.outline();
  assert.ok(border, 'A completed ROI must remain visible after releasing the pointer');
  assert.deepEqual([border.x, border.y, border.w, border.h], [rect.x + rect.scale, rect.y + rect.scale, 2 * rect.scale, 2 * rect.scale]);
  assert.ok(f.renderer.ctx.strokes.some((stroke) => stroke.color === '#111827' && stroke.width > border.width));
  assert.deepEqual(f.data.counts, Array.from({ length: 16 }, (_, i) => i + 1));
  f.renderer.destroy();
});

test('ROI border follows image resize and colormap redraw without changing its statistics', async () => {
  const f = await fixture();
  f.select();
  const before = f.outline();
  f.container.clientWidth = 148;
  f.renderer.setColormap('viridis');
  const rect = f.renderer._imageRect();
  const after = f.outline();
  assert.ok(after.w < before.w);
  assert.deepEqual([after.x, after.y, after.w, after.h], [rect.x + rect.scale, rect.y + rect.scale, 2 * rect.scale, 2 * rect.scale]);
  assert.equal(f.reports.length, 1);
  assert.equal(f.reports[0].sum, 34);
  f.renderer.destroy();
});

test('an active ROI keeps its source-pixel start through a two-pixel height resize', async (context) => {
  const f = await fixture({ width: 1000, height: 577 });
  context.after(() => f.renderer.destroy());
  const counts = Object.freeze([...f.data.counts]);
  f.renderer.setImage({ ...f.data, counts });
  const startRect = f.renderer._imageRect();
  f.pointer('pointerdown', startRect.x + 1.001 * startRect.scale, startRect.y + 1.001 * startRect.scale);
  f.container.clientHeight = 579; f.observers[0].callback();
  const rect = f.renderer._imageRect();
  f.pointer('pointermove', rect.x + 1.8 * rect.scale, rect.y + 1.8 * rect.scale);
  const preview = f.outline();
  assert.ok(Math.abs(preview.x - (rect.x + 1.001 * rect.scale)) < 1e-9);
  assert.ok(Math.abs(preview.y - (rect.y + 1.001 * rect.scale)) < 1e-9);
  assert.equal(f.reports.length, 0, 'Resizing must not publish an unfinished selection');
  f.pointer('pointerup', rect.x + 1.8 * rect.scale, rect.y + 1.8 * rect.scale);
  const stats = f.reports[0];
  assert.deepEqual([stats.x0, stats.y0, stats.x1, stats.y1, stats.pixels, stats.sum], [1, 1, 2, 2, 4, 34]);
  assert.deepEqual([f.outline().x, f.outline().y, f.outline().w, f.outline().h],
    [rect.x + rect.scale, rect.y + rect.scale, 2 * rect.scale, 2 * rect.scale]);
  assert.deepEqual(counts, f.data.counts);
});

test('an active reverse RGB ROI follows width resizing and retains every source-channel statistic', async (context) => {
  const f = await fixture({ width: 600, height: 900 });
  context.after(() => f.renderer.destroy());
  const channels = Object.fromEntries(['r', 'g', 'b'].map((key, index) => {
    const counts = Object.freeze(f.data.counts.map((value) => value * (index + 1)));
    return [key, { counts, stats: { sum: counts.reduce((sum, value) => sum + value, 0) }, label: key }];
  }));
  const source = JSON.stringify(channels);
  f.renderer.setRgb(channels, f.data);
  const start = { x: 2.001, y: 2.001 }, now = { x: 1.2, y: 1.2 };
  let rect = f.renderer._imageRect();
  f.pointer('pointerdown', rect.x + start.x * rect.scale, rect.y + start.y * rect.scale);
  f.pointer('pointermove', rect.x + now.x * rect.scale, rect.y + now.y * rect.scale);
  f.container.clientWidth = 850; f.observers[0].callback();
  rect = f.renderer._imageRect();
  const preview = f.outline();
  assert.ok(Math.abs(preview.x - (rect.x + now.x * rect.scale)) < 1e-9);
  assert.ok(Math.abs(preview.w - (start.x - now.x) * rect.scale) < 1e-9);
  assert.equal(f.reports.length, 0);
  f.pointer('pointerup', rect.x + now.x * rect.scale, rect.y + now.y * rect.scale);
  const stats = f.reports[0];
  assert.deepEqual([stats.x0, stats.y0, stats.x1, stats.y1, stats.pixels], [1, 1, 3, 3, 9]);
  for (const [index, key] of ['r', 'g', 'b'].entries()) {
    assert.equal(stats.channels[key].sum, 99 * (index + 1));
    assert.equal(stats.channels[key].mean, 11 * (index + 1));
  }
  assert.equal(JSON.stringify(channels), source);
});

test('changing an image clears the previous ROI and cancelled drags retain the prior region', async () => {
  const f = await fixture();
  f.select();
  const previous = f.outline();
  f.pointer('pointerdown', 9, 9);
  f.pointer('pointermove', 30, 30);
  f.pointer('pointercancel', 30, 30);
  assert.deepEqual(f.outline(), previous);
  assert.equal(f.reports.length, 1);
  f.renderer.setImage({ ...f.data, label: 'another ion' });
  assert.equal(f.outline(), undefined);
  f.renderer.destroy();
});

test('scale label has white text with a dark plate covering the entire annotation', async () => {
  const f = await fixture();
  const label = f.renderer.ctx.texts.find((entry) => entry.text.endsWith('µm'));
  assert.equal(label.color, '#ffffff');
  const plate = f.renderer.ctx.fills.find((entry) => entry.color === 'rgba(17,24,39,0.9)');
  assert.ok(plate.x < label.x && plate.x + plate.w >= label.x + label.width);
  assert.ok(plate.y < label.y - 8 && plate.y + plate.h > label.y);
  f.renderer.destroy();
});

for (const [pixelSize, expectedLabel, physicalLength] of [
  [1, '1 µm', 1],
  [0.05, '50 nm', 0.05],
  [0.0025, '2 nm', 0.002],
  [25, '20 µm', 20],
  [1000, '1 mm', 1000],
]) {
  test(`physical scale ${expectedLabel} fits a four-pixel field and matches its displayed length`, async () => {
    const f = await fixture({ width: 300, height: 300 });
    const counts = Object.freeze([...f.data.counts]);
    const image = Object.freeze({ ...f.data, counts, pixel_size_um: pixelSize });
    f.renderer.setImage(image);
    const rect = f.renderer._imageRect();
    const label = f.renderer.ctx.texts.find((entry) => entry.text === expectedLabel);
    const plate = f.renderer.ctx.fills.find((entry) => entry.color === 'rgba(17,24,39,0.9)');
    const bar = f.renderer.ctx.fills.find((entry) => entry.color === '#ffffff' && entry.h === 4);
    assert.ok(label && plate && bar, 'A calibrated, visible image needs a complete physical annotation');
    for (const shape of [plate, bar]) {
      assert.ok(shape.x >= rect.x && shape.y >= rect.y);
      assert.ok(shape.x + shape.w <= rect.x + rect.w && shape.y + shape.h <= rect.y + rect.h);
    }
    assert.ok(label.x >= plate.x && label.x + label.width <= plate.x + plate.w);
    assert.ok(Math.abs(bar.w / rect.scale * pixelSize - physicalLength) < physicalLength * 1e-12);
    assert.ok(physicalLength <= image.width * pixelSize * 0.3);
    assert.deepEqual(counts, f.data.counts, 'Layout must leave every source count intact');
    f.renderer.destroy();
  });
}

test('narrow images omit a scale annotation that cannot fit without cropping', async () => {
  const f = await fixture({ width: 95, height: 60 });
  f.renderer.setImage({ ...f.data, pixel_size_um: 1 });
  assert.ok(f.renderer._imageRect().scale > 0);
  assert.equal(f.renderer.ctx.fills.some((entry) => entry.color === 'rgba(17,24,39,0.9)'), false);
  f.renderer.destroy();
});

test('missing or invalid calibration does not produce a misleading physical scale', async () => {
  const f = await fixture();
  for (const pixelSize of [undefined, 0, -1, NaN, Infinity]) {
    f.renderer.setImage({ ...f.data, pixel_size_um: pixelSize });
    assert.equal(f.renderer.ctx.fills.some((entry) => entry.color === 'rgba(17,24,39,0.9)'), false);
  }
  f.renderer.destroy();
});

test('colorbar text fits after resize for kilo and mega count ranges', async () => {
  const f = await fixture({ width: 300, height: 300 });
  for (const maximum of [8000, 123456789]) {
    const counts = Object.freeze(Array.from({ length: 16 }, (_, i) => i * maximum / 15));
    const before = [...counts];
    f.renderer.setImage({ ...f.data, counts, pixel_size_um: 1 });
    for (const width of [300, 148]) {
      f.container.clientWidth = width;
      f.renderer.setColormap('viridis');
      const labels = f.renderer.ctx.texts.filter((entry) => entry.color === 'black');
      assert.equal(labels.length, 2);
      assert.ok(labels.every((entry) => entry.x >= 0 && entry.x + entry.width <= width - 8));
      assert.ok(f.renderer._imageRect().w > 0);
      assert.deepEqual(counts, before);
    }
  }
  f.renderer.destroy();
});

test('long RGB totals remain fully visible and preserve exact source channel counts', async () => {
  const f = await fixture({ width: 300, height: 300 });
  const channels = {};
  for (const [index, key] of ['r', 'g', 'b'].entries()) {
    const counts = Object.freeze(f.data.counts.map((value) => value * 1e8 * (index + 1)));
    channels[key] = Object.freeze({ counts, stats: Object.freeze({ sum: counts.reduce((sum, value) => sum + value, 0) }) });
  }
  const before = JSON.stringify(channels);
  f.renderer.setRgb(channels, f.data);
  const labels = f.renderer.ctx.texts.filter((entry) => /^[RGB]: /.test(entry.text));
  assert.equal(labels.length, 3);
  for (const [index, key] of ['r', 'g', 'b'].entries()) {
    assert.equal(labels[index].text, `${key.toUpperCase()}: ${channels[key].stats.sum.toLocaleString()}`);
    assert.ok(labels[index].x + labels[index].width <= f.container.clientWidth - 8);
  }
  assert.equal(JSON.stringify(channels), before);
  f.renderer.destroy();
});

test('destroying a hidden image cancels first-paint polling and rejects queued redraws', async () => {
  const f = await fixture({ hidden: true });
  const callback = [...f.frames.values()][0];
  f.renderer.destroy();
  assert.equal(f.frames.size, 0);
  assert.equal(f.observers[0].disconnected, true);
  callback();
  f.observers[0].callback();
  assert.equal(f.frames.size, 0);
  assert.equal(f.renderer.ctx.fills.length, 0);
});

test('RGB ROI reports original counts for each selected channel over identical pixels', async () => {
  const f = await fixture();
  const r = { ...f.data, label: 'Na+', counts: [...f.data.counts] };
  const g = { ...f.data, label: 'K+', counts: f.data.counts.map((value) => value * 10), stats: { sum: 1360 } };
  const b = { ...f.data, label: 'Zero ion', counts: f.data.counts.map(() => 0), stats: { sum: 0 } };
  const before = [r, g, b].map((channel) => [...channel.counts]);
  f.renderer.setRgb({ r, g, b }, f.data);
  f.select();
  const stats = f.reports[0];
  assert.deepEqual([stats.x0, stats.y0, stats.x1, stats.y1, stats.pixels], [1, 1, 2, 2, 4]);
  assert.equal('sum' in stats, false, 'An RGB overlay has no implicit single-channel total');
  assert.deepEqual(Object.keys(stats.channels), ['r', 'g', 'b']);
  assert.deepEqual([stats.channels.r.label, stats.channels.r.sum, stats.channels.r.mean, stats.channels.r.median], ['Na+', 34, 8.5, 8.5]);
  assert.deepEqual([stats.channels.g.label, stats.channels.g.sum, stats.channels.g.mean, stats.channels.g.median], ['K+', 340, 85, 85]);
  assert.equal(stats.channels.r.std, Math.sqrt(4.25));
  assert.equal(stats.channels.g.std, Math.sqrt(425));
  assert.deepEqual([stats.channels.b.sum, stats.channels.b.mean, stats.channels.b.min, stats.channels.b.max], [0, 0, 0, 0]);
  assert.deepEqual([r, g, b].map((channel) => channel.counts), before);
  assert.ok(f.outline(), 'The region stays visible in RGB mode');
  f.renderer.destroy();
});

test('empty RGB channels do not inherit another channel or masquerade as measured zeros', async () => {
  const f = await fixture();
  const empty = { counts: new Array(16).fill(0), stats: { sum: 0 }, empty: true };
  const green = { ...f.data, label: 'Green only' };
  f.renderer.setRgb({ r: empty, g: green, b: empty }, f.data);
  f.select();
  assert.deepEqual(Object.keys(f.reports[0].channels), ['g']);
  assert.equal(f.reports[0].channels.g.label, 'Green only');
  assert.equal(f.reports[0].channels.g.sum, 34);
  f.renderer.setImage(f.data);
  f.select();
  assert.equal(f.reports[1].sum, 34);
  assert.equal('channels' in f.reports[1], false);
  f.renderer.destroy();
});
