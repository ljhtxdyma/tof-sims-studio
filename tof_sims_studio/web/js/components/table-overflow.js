/* Visible, keyboard-operable access to columns beyond a table's viewport. */
const REGIONS = '.peaks-table-wrap, .qc-table-scroll, .cal-table-scroll, .sys-caps, .sys-plugins, .candidate-review-table-scroll, .st-table-scroll';
let serial = 0;

export function mountTableOverflow(root, { translate, MutationObserverType = globalThis.MutationObserver,
  ResizeObserverType = globalThis.ResizeObserver, requestFrame = globalThis.requestAnimationFrame,
  cancelFrame = globalThis.cancelAnimationFrame } = {}) {
  if (!root || !MutationObserverType || !ResizeObserverType || !requestFrame || !cancelFrame) return { refresh() {}, dispose() {} };
  const doc = root.ownerDocument;
  const bindings = new Map();
  let disposed = false, scheduledFrame = null;
  function schedule() {
    if (disposed || scheduledFrame !== null) return;
    // Change flex layout in the next frame, outside ResizeObserver delivery.
    scheduledFrame = requestFrame(() => { scheduledFrame = null; if (!disposed) refresh(); });
  }
  function bind(region) {
    const previous = Object.fromEntries(['id', 'tabindex', 'aria-describedby'].map((key) => [key, region.getAttribute(key)]));
    let id = previous.id;
    if (!id) {
      do { id = `scroll-table-${++serial}`; } while (doc.getElementById(id));
      region.setAttribute('id', id);
    }
    const bar = doc.createElement('div');
    bar.className = 'table-scroll-tools';
    bar.setAttribute('role', 'group');
    const hint = doc.createElement('span');
    hint.className = 'table-scroll-hint';
    hint.id = `${id}-hint`;
    const left = doc.createElement('button'), right = doc.createElement('button');
    for (const button of [left, right]) {
      button.type = 'button'; button.className = 'tb-btn tb-small table-scroll-step';
      button.setAttribute('aria-controls', id);
    }
    left.textContent = '←'; right.textContent = '→';
    bar.append(hint, left, right);
    region.parentElement.insertBefore(bar, region);
    region.setAttribute('tabindex', '0');
    const describedBy = [previous['aria-describedby'], hint.id].filter(Boolean).join(' ');
    let assignedDescription = previous['aria-describedby'];
    let child = null;
    const resize = new ResizeObserverType(schedule);
    resize.observe(region);
    function text(element, value) { if (element.textContent !== value) element.textContent = value; }
    function update() {
      const table = region.querySelector('table');
      if (table !== child) { if (child) resize.unobserve(child); child = table; if (child) resize.observe(child); }
      const maximum = Math.max(0, region.scrollWidth - region.clientWidth);
      const position = Math.max(0, Math.min(maximum, region.scrollLeft));
      const overflow = region.clientWidth > 0 && maximum > 1 && !!table;
      // Referenced hidden text is still read by assistive technology. Attach
      // the extra-column description only while there are extra columns.
      const description = overflow ? describedBy : previous['aria-describedby'];
      if (region.getAttribute('aria-describedby') === assignedDescription && description !== assignedDescription) {
        if (description === null) region.removeAttribute('aria-describedby'); else region.setAttribute('aria-describedby', description);
        assignedDescription = description;
      }
      const leftDisabled = !overflow || position <= 1;
      const rightDisabled = !overflow || maximum - position <= 1;
      if ((!overflow && bar.contains(doc.activeElement))
          || (doc.activeElement === left && leftDisabled) || (doc.activeElement === right && rightDisabled)) region.focus();
      bar.hidden = !overflow;
      left.disabled = leftDisabled;
      right.disabled = rightDisabled;
      text(hint, translate('scroll.table.hint'));
      bar.setAttribute('aria-label', translate('scroll.table.controls'));
      for (const [button, key] of [[left, 'scroll.left'], [right, 'scroll.right']]) {
        button.setAttribute('aria-label', translate(key)); button.title = translate(key);
      }
    }
    function step(direction) {
      // An immediate step makes feedback and keyboard activation deterministic.
      const maximum = Math.max(0, region.scrollWidth - region.clientWidth);
      region.scrollLeft = Math.max(0, Math.min(maximum, region.scrollLeft + direction * Math.max(80, region.clientWidth * 0.8)));
      update();
    }
    const goLeft = () => step(-1), goRight = () => step(1);
    left.addEventListener('click', goLeft); right.addEventListener('click', goRight);
    region.addEventListener('scroll', update, { passive: true });
    bindings.set(region, { update, dispose() {
      resize.disconnect(); region.removeEventListener('scroll', update);
      left.removeEventListener('click', goLeft); right.removeEventListener('click', goRight);
      bar.remove();
      for (const [key, assigned] of [['id', id], ['tabindex', '0'], ['aria-describedby', assignedDescription]]) {
        if (region.getAttribute(key) !== assigned) continue;
        if (previous[key] === null) region.removeAttribute(key); else region.setAttribute(key, previous[key]);
      }
    } });
    update();
  }
  function refresh() {
    if (disposed) return;
    for (const [region, binding] of bindings) {
      if (!root.contains(region)) { binding.dispose(); bindings.delete(region); }
    }
    for (const region of root.querySelectorAll(REGIONS)) {
      if (!bindings.has(region)) bind(region); else bindings.get(region).update();
    }
  }
  const mutation = new MutationObserverType(schedule);
  mutation.observe(root, { childList: true, subtree: true });
  refresh();
  return { refresh, dispose() {
    if (disposed) return;
    disposed = true; mutation.disconnect();
    if (scheduledFrame !== null) cancelFrame(scheduledFrame);
    scheduledFrame = null;
    bindings.forEach((binding) => binding.dispose()); bindings.clear();
  } };
}
