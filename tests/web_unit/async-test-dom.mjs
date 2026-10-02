// Minimal deterministic DOM boundary for view lifecycle tests.
export class Element {
  constructor(tag = 'div', attrs = {}) {
    this.tag = tag;
    this.attrs = attrs;
    this.className = attrs.class || '';
    this.value = attrs.value || '';
    this.checked = 'checked' in attrs;
    this.hidden = 'hidden' in attrs;
    this.dataset = Object.fromEntries(Object.entries(attrs)
      .filter(([key]) => key.startsWith('data-')).map(([key, value]) => [key.slice(5), value]));
    this.style = {};
    this.children = [];
    this.listeners = new Map();
    this._text = '';
    this._html = '';
  }
  appendChild(child) { this.children.push(child); child.parent = this; return child; }
  get parentElement() { return this.parent || null; }
  focus() { this.focused = true; }
  remove() {
    if (this.parent) this.parent.children = this.parent.children.filter((child) => child !== this);
  }
  set textContent(value) { this._text = String(value); this._html = ''; this.children = []; }
  get textContent() { return this._text + this.children.map((child) => child.textContent).join(''); }
  set innerHTML(html) {
    this._html = html;
    this._text = '';
    this.children = [];
    const stack = [this];
    for (const token of html.matchAll(/<(\/?)([\w-]+)([^>]*)>|([^<]+)/g)) {
      if (token[4]) { stack.at(-1)._text += token[4]; continue; }
      if (token[1]) { if (stack.length > 1) stack.pop(); continue; }
      const attrs = {};
      for (const attribute of token[3].matchAll(/([\w-]+)(?:="([^"]*)")?/g)) attrs[attribute[1]] = attribute[2] || '';
      const element = new Element(token[2], attrs);
      stack.at(-1).appendChild(element);
      if (!['input', 'br', 'hr', 'img'].includes(element.tag) && !token[3].endsWith('/')) stack.push(element);
    }
    for (const select of this.querySelectorAll('select')) {
      const option = select.children.find((child) => 'selected' in child.attrs) || select.children[0];
      select.value = option?.value || '';
    }
  }
  get innerHTML() { return this._html; }
  matches(selector) {
    if (selector.startsWith('.')) return this.className.split(/\s+/).includes(selector.slice(1));
    const tag = selector.match(/^[\w-]+/)?.[0];
    if (tag && tag !== this.tag) return false;
    return [...selector.matchAll(/\[([\w-]+)="([^"]*)"\]/g)].every(([, key, value]) => this.attrs[key] === value);
  }
  querySelectorAll(selector) {
    return this.children.flatMap((child) => [...(child.matches(selector) ? [child] : []), ...child.querySelectorAll(selector)]);
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  addEventListener(event, callback) {
    if (!this.listeners.has(event)) this.listeners.set(event, []);
    this.listeners.get(event).push(callback);
  }
  fire(event) { return Promise.all((this.listeners.get(event) || []).map((callback) => callback({ target: this }))); }
}
