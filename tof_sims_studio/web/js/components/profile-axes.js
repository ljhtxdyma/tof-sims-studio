/* Display-only depth viewport math. Values and integration windows stay intact. */

export function profileBounds(curves, logY) {
  let xMin = Infinity; let xMax = -Infinity;
  let yMax = 0; let positiveMin = Infinity;
  for (const curve of curves) {
    for (const x of curve.payload.cycles) {
      if (!Number.isFinite(x)) continue;
      xMin = Math.min(xMin, x); xMax = Math.max(xMax, x);
    }
    for (const y of curve.payload.intensity) {
      if (!Number.isFinite(y) || y < 0) continue;
      yMax = Math.max(yMax, y);
      if (y > 0) positiveMin = Math.min(positiveMin, y);
    }
  }
  if (!Number.isFinite(xMin)) { xMin = 0; xMax = 1; }
  if (!(xMax > xMin)) xMax = xMin + Math.max(1, Math.abs(xMin) * 1e-6);
  const yMin = logY ? Math.min(1, Number.isFinite(positiveMin) ? positiveMin : 1) : 0;
  yMax = logY ? Math.max(yMin * 10, yMax * 1.08) : Math.max(1, yMax * 1.08);
  return { xMin, xMax, yMin, yMax };
}

export function validProfileRange(range, logY) {
  const { xMin, xMax, yMin, yMax } = range;
  return [xMin, xMax, yMin, yMax, xMax - xMin, yMax - yMin].every(Number.isFinite)
    && xMax > xMin && yMax > yMin && yMin >= 0
    && (!logY || (yMin > 0 && Math.log10(yMax) > Math.log10(yMin)));
}

export function profileScale(unit, interval, rate) {
  if (!Number.isFinite(interval) || interval <= 0) return 1;
  if (unit === 'time') return interval;
  if (unit === 'depth' && Number.isFinite(rate) && rate > 0
      && Number.isFinite(interval * rate) && interval * rate > 0) return interval * rate;
  return 1;
}

function yDomain(range, logY) {
  return logY ? [Math.log10(range.yMin), Math.log10(range.yMax)] : [range.yMin, range.yMax];
}

function fromDomain(range, lo, hi, logY) {
  const result = { ...range, yMin: logY ? 10 ** lo : lo, yMax: logY ? 10 ** hi : hi };
  // Clamp linear panning at zero without changing its width. Logarithmic
  // underflow/overflow and intervals lost to floating-point resolution fail.
  if (!logY && result.yMin < 0) { result.yMax -= result.yMin; result.yMin = 0; }
  return validProfileRange(result, logY) ? result : null;
}

export function zoomProfileRange(range, xFraction, yFraction, factor, logY, axis = 'both') {
  if (!validProfileRange(range, logY) || ![xFraction, yFraction, factor].every(Number.isFinite)
      || factor <= 0) return null;
  const result = { ...range };
  const [lo, hi] = yDomain(range, logY);
  const anchorX = range.xMin + xFraction * (range.xMax - range.xMin);
  const anchorY = lo + yFraction * (hi - lo);
  if (axis !== 'y') {
    result.xMin = anchorX + (range.xMin - anchorX) * factor;
    result.xMax = anchorX + (range.xMax - anchorX) * factor;
  }
  if (axis === 'x') return validProfileRange(result, logY) ? result : null;
  return fromDomain(result, axis === 'x' ? lo : anchorY + (lo - anchorY) * factor,
    axis === 'x' ? hi : anchorY + (hi - anchorY) * factor, logY);
}

export function panProfileRange(range, dxFraction, dyFraction, logY) {
  if (!validProfileRange(range, logY) || ![dxFraction, dyFraction].every(Number.isFinite)) return null;
  const xShift = -dxFraction * (range.xMax - range.xMin);
  const result = { ...range, xMin: range.xMin + xShift, xMax: range.xMax + xShift };
  if (dyFraction === 0) return validProfileRange(result, logY) ? result : null;
  const [lo, hi] = yDomain(range, logY);
  const yShift = dyFraction * (hi - lo);
  return fromDomain(result, lo + yShift, hi + yShift, logY);
}
