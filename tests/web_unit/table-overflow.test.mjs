import assert from 'node:assert/strict';
import test from 'node:test';
import { Element } from './async-test-dom.mjs';
import { mountTableOverflow } from '../../tof_sims_studio/web/js/components/table-overflow.js';
import { t, setLang } from '../../tof_sims_studio/web/js/i18n.js';

class Node extends Element {
  get id() { return this.attrs.id || ''; }
  set id(value) { this.attrs.id = value; }
  getAttribute(key) { return this.attrs[key] ?? null; }
  setAttribute(key, value) { this.attrs[key] = String(value); }
  removeAttribute(key) { delete this.attrs[key]; }
  append(...children) { children.forEach((child) => this.appendChild(child)); }
  insertBefore(child, before) { child.parent = this; this.children.splice(this.children.indexOf(before), 0, child); }
  contains(node) { return this === node || this.children.some((child) => child.contains(node)); }
  matches(selector) { return selector.split(',').some((part) => super.matches(part.trim())); }
  focus() { this.ownerDocument.activeElement = this; }
  removeEventListener(type, callback) { this.listeners.set(type, (this.listeners.get(type) || []).filter((item) => item !== callback)); }
}
function observerType() {
  class Observer {
    constructor(callback) { this.callback = callback; this.nodes = []; Observer.instances.push(this); }
    observe(node) { this.nodes.push(node); }
    unobserve(node) { this.nodes = this.nodes.filter((item) => item !== node); }
    disconnect() { this.disconnected = true; this.nodes = []; }
    notify() { this.callback([]); }
  }
  Observer.instances = [];
  return Observer;
}
function fixture({ overflow = true, attrs = {}, classes = 'cal-table-scroll' } = {}) {
  const doc = { activeElement: null };
  doc.createElement = (tag) => { const node = new Node(tag); node.ownerDocument = doc; return node; };
  const root = doc.createElement('body');
  doc.getElementById = (id) => [root, ...root.querySelectorAll('*')].find((node) => node.id === id) || null;
  const region = root.appendChild(doc.createElement('div'));
  region.className = classes; region.attrs = { ...attrs };
  region.clientWidth = 200; region.scrollWidth = overflow ? 500 : 200; region.scrollLeft = 0;
  region.appendChild(doc.createElement('table'));
  const Mutation = observerType(), Resize = observerType();
  const instance = mountTableOverflow(root, { translate: t, MutationObserverType: Mutation, ResizeObserverType: Resize,
    requestFrame: (callback) => setImmediate(callback), cancelFrame: clearImmediate });
  return { root, region, doc, Mutation, Resize, instance,
    bar: () => root.querySelector('.table-scroll-tools'), buttons: () => root.querySelectorAll('button') };
}
const tick = () => new Promise((resolve) => setImmediate(resolve));

test('a genuinely overflowing table has named controls, a hint and keyboard focus access', () => {
  setLang('zh'); const f = fixture();
  assert.equal(f.bar().hidden, false);
  assert.match(f.bar().textContent, /还有更多列/);
  assert.equal(f.region.getAttribute('tabindex'), '0');
  const [left, right] = f.buttons();
  assert.equal(left.disabled, true); assert.equal(right.disabled, false);
  assert.equal(right.getAttribute('aria-label'), '查看右侧列');
  assert.equal(right.getAttribute('aria-controls'), f.region.id);
  assert.ok(f.region.getAttribute('aria-describedby').includes(f.bar().children[0].id));
  f.instance.dispose();
});

test('arrow activation reveals further columns and disables the button at the actual end', async () => {
  const f = fixture(); const [left, right] = f.buttons();
  await right.fire('click'); assert.equal(f.region.scrollLeft, 160);
  assert.equal(left.disabled, false); assert.equal(right.disabled, false);
  await right.fire('click'); assert.equal(f.region.scrollLeft, 300);
  assert.equal(right.disabled, true);
  await left.fire('click'); assert.equal(f.region.scrollLeft, 140);
  assert.equal(right.disabled, false);
  f.instance.dispose();
});

test('manual scrolling also updates boundary feedback', async () => {
  const f = fixture(); f.region.scrollLeft = 300; await f.region.fire('scroll');
  assert.equal(f.buttons()[1].disabled, true);
  f.region.scrollLeft = 0; await f.region.fire('scroll');
  assert.equal(f.buttons()[0].disabled, true);
  f.instance.dispose();
});

test('a focused arrow transfers focus before becoming disabled at either boundary', async () => {
  const f = fixture(); const [left, right] = f.buttons();
  right.focus(); await right.fire('click'); assert.equal(f.doc.activeElement, right);
  await right.fire('click'); assert.equal(right.disabled, true); assert.equal(f.doc.activeElement, f.region);
  left.focus(); await left.fire('click'); assert.equal(f.doc.activeElement, left);
  await left.fire('click'); assert.equal(left.disabled, true); assert.equal(f.doc.activeElement, f.region);
  f.instance.dispose();
});

test('fitting and hidden tables do not show misleading extra-column hints', () => {
  const f = fixture({ overflow: false, attrs: { 'aria-describedby': 'source-note' } }); assert.equal(f.bar().hidden, true);
  assert.equal(f.region.getAttribute('aria-describedby'), 'source-note');
  f.region.scrollWidth = 900; f.region.clientWidth = 0; f.instance.refresh();
  assert.equal(f.bar().hidden, true);
  f.region.clientWidth = 200; f.instance.refresh(); assert.equal(f.bar().hidden, false);
  assert.ok(f.region.getAttribute('aria-describedby').includes(f.bar().children[0].id));
  f.region.clientWidth = 1000; f.instance.refresh();
  assert.equal(f.region.getAttribute('aria-describedby'), 'source-note');
  f.instance.dispose();
});

test('resize removes unneeded controls and preserves focus safely', async () => {
  const f = fixture(); f.buttons()[1].focus();
  f.region.clientWidth = 600; f.Resize.instances[0].notify(); await tick();
  assert.equal(f.bar().hidden, true); assert.equal(f.doc.activeElement, f.region);
  f.region.clientWidth = 200; f.Resize.instances[0].notify(); await tick();
  assert.equal(f.bar().hidden, false); f.instance.dispose();
});

test('language refresh translates existing controls without duplicate bars', () => {
  const f = fixture(); setLang('en'); f.instance.refresh();
  assert.equal(f.buttons()[1].getAttribute('aria-label'), 'View columns to the right');
  assert.match(f.bar().textContent, /More columns/);
  f.instance.refresh(); assert.equal(f.root.querySelectorAll('.table-scroll-tools').length, 1);
  f.instance.dispose(); setLang('zh');
});

test('a replaced table is observed and removed tables no longer show column controls', () => {
  const f = fixture(); const old = f.region.children[0]; old.remove(); f.instance.refresh();
  assert.equal(f.bar().hidden, true); assert.ok(!f.Resize.instances[0].nodes.includes(old));
  const replacement = f.region.appendChild(f.doc.createElement('table')); f.instance.refresh();
  assert.equal(f.bar().hidden, false); assert.ok(f.Resize.instances[0].nodes.includes(replacement));
  f.instance.dispose();
});

test('mutation discovery and removing a view release old observers and controls', async () => {
  const f = fixture(); const oldResize = f.Resize.instances[0];
  f.region.remove(); f.Mutation.instances[0].notify(); await tick();
  assert.equal(f.bar(), null); assert.equal(oldResize.disconnected, true);
  const next = f.root.appendChild(f.doc.createElement('div')); next.className = 'qc-table-scroll';
  next.clientWidth = 100; next.scrollWidth = 300; next.scrollLeft = 0;
  next.appendChild(f.doc.createElement('table'));
  f.Mutation.instances[0].notify(); await tick();
  assert.equal(f.bar().hidden, false); assert.equal(f.root.querySelectorAll('.table-scroll-tools').length, 1);
  f.instance.dispose();
});

test('disposal is idempotent, restores owned attributes, and cancels queued refreshes', async () => {
  const f = fixture({ attrs: { id: 'original', tabindex: '-1', 'aria-describedby': 'evidence-note' } });
  f.Mutation.instances[0].notify(); f.instance.dispose(); f.instance.dispose(); await tick();
  assert.equal(f.bar(), null); assert.equal(f.region.id, 'original');
  assert.equal(f.region.getAttribute('tabindex'), '-1');
  assert.equal(f.region.getAttribute('aria-describedby'), 'evidence-note');
  assert.equal(f.Resize.instances[0].disconnected, true);
});

test('cleanup does not overwrite an attribute changed by the owning view', () => {
  const f = fixture(); f.region.setAttribute('aria-describedby', 'new-owner-note');
  f.region.clientWidth = 1000; f.instance.refresh();
  f.region.clientWidth = 200; f.instance.refresh();
  assert.equal(f.region.getAttribute('aria-describedby'), 'new-owner-note');
  f.instance.dispose(); assert.equal(f.region.getAttribute('aria-describedby'), 'new-owner-note');
});

test('unsupported observer environments remain functional without adding controls', () => {
  const f = fixture(); f.instance.dispose();
  const instance = mountTableOverflow(f.root, { translate: t, MutationObserverType: null, ResizeObserverType: null });
  instance.refresh(); instance.dispose(); assert.equal(f.bar(), null);
});
