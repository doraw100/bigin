// 型紙の表示と、手での直し(穴の径を変える・動かす・消す・足す)

import { DRILLS, MIN_GAP, EDGE, apart } from './engine.js';
import { COLORS } from './pdf.js';

const NS = 'http://www.w3.org/2000/svg';
const el = (tag, at = {}, ...kids) => { const e = document.createElementNS(NS, tag); for (const k in at) e.setAttribute(k, at[k]); e.append(...kids); return e; };
const hyp = Math.hypot;

export class Sheet {
  /** root: 紙を置く場所、bar: 径を選ぶ操作の置き場所、act: { change(i,d), move(i,x,y), remove(i), add(x,y,d) } */
  constructor(root, bar, act) {
    Object.assign(this, { root, bar, act, zoom: 1, only: 0, sel: null, holes: [], W: 200, H: 260, cap: 180 });
    this.paper = document.createElement('div');
    this.paper.className = 'paper';
    this.svg = el('svg', { role: 'img', 'aria-label': '型紙' });
    this.grip = document.createElement('button');
    this.grip.type = 'button'; this.grip.className = 'grip'; this.grip.hidden = true;
    this.paper.append(this.svg, this.grip);
    root.append(this.paper);
    this.svg.addEventListener('click', (e) => this.tap(e));
    this.grip.addEventListener('pointerdown', (e) => this.drag(e));
    this.grip.addEventListener('keydown', (e) => this.key(e));
  }
  mm(e) { const r = this.svg.getBoundingClientRect(); return [((e.clientX - r.left) / r.width) * this.W, ((e.clientY - r.top) / r.height) * this.H, this.W / r.width]; }
  /** (x,y) に置ける径の一覧。skip = 自分自身の番号 */
  fits(x, y, skip = -1) {
    const room = Math.min(x, y, this.W - x, this.H - y) * 2 - EDGE * 2;
    return DRILLS.filter((d) => d <= room + 0.02 && this.holes.every((h, i) => i === skip || hyp(h.x - x, h.y - y) - (h.d + d) / 2 >= apart(h.x - x, h.d, d, this.gap) - 0.01));
  }
  show({ holes, W, H, cap, gap = MIN_GAP }) {
    Object.assign(this, { holes, W, H, cap, gap });
    if (this.sel && this.sel.i >= holes.length) this.sel = null;
    this.svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    this.paper.style.setProperty('--ratio', W / H);
    const g = el('g');
    g.append(el('line', { x1: W / 2, x2: W / 2, y1: 0, y2: H, class: 'mid' }));
    holes.forEach((h) => {
      const c = COLORS[h.d], q = el('g', { class: this.only && this.only !== h.d ? 'dim' : '' });
      q.append(el('circle', { cx: h.x, cy: h.y, r: h.d === 2 ? 1 : h.d / 2 - 0.2, fill: c, 'fill-opacity': h.d === 2 ? 1 : 0.16, stroke: c, 'stroke-width': h.d === 2 ? 0 : 0.45 }));
      if (h.d >= 4) { const t = el('text', { x: h.x, y: h.y, fill: c, 'font-size': h.d >= 14 ? 6 : Math.max(2.6, h.d * 0.46) }); t.textContent = h.d; q.append(t); }
      g.append(q);
    });
    this.svg.replaceChildren(g);
    this.svg.setAttribute('aria-label', `型紙。穴は${holes.length}個`);
    this.mark();
  }
  highlight(d) { this.only = this.only === d ? 0 : d; this.show(this); return this.only; }
  setZoom(z) {
    const b = this.root, k = z / this.zoom, cx = b.scrollLeft + b.clientWidth / 2, cy = b.scrollTop + b.clientHeight / 2;
    this.zoom = z; this.paper.style.setProperty('--zoom', z);
    b.scrollTo(cx * k - b.clientWidth / 2, cy * k - b.clientHeight / 2);
  }
  tap(e) {
    const [x, y, k] = this.mm(e);
    let best = -1, near = 1e9;
    this.holes.forEach((h, i) => { const d = hyp(h.x - x, h.y - y) - h.d / 2; if (d < near) { near = d; best = i; } });
    if (best >= 0 && near < Math.max(1, 11 * k)) this.pick({ i: best });
    else if (this.sel) this.pick(null);
    else this.pick(x > 0 && y > 0 && x < this.W && y < this.H ? { x, y } : null);
  }
  pick(s) { this.sel = s; this.mark(); if (s && s.i !== undefined) this.grip.focus({ preventScroll: true }); }
  /** 選んでいる穴の目印と、下の操作を描き直す */
  mark() {
    const s = this.sel, h = s ? (s.i !== undefined ? this.holes[s.i] : { x: s.x, y: s.y, d: 0 }) : null;
    this.grip.hidden = !h;
    this.bar.hidden = !h;
    this.root.classList.toggle('picked', !!h);
    if (!h) { this.bar.replaceChildren(); return; }
    this.place(h.x, h.y, h.d || 4);
    this.grip.classList.toggle('new', !h.d);
    this.grip.setAttribute('aria-label', h.d ? `${h.d}mmの穴。矢印キーで1mmずつ動かせます。Deleteキーで消せます` : 'ここに穴を足す');
    const ok = this.fits(h.x, h.y, s.i ?? -1), full = !h.d && this.holes.length >= this.cap;
    const p = document.createElement('p'), row = document.createElement('div');
    p.textContent = h.d ? `${h.d}mm の穴` : full ? `穴の上限（${this.cap}個）に達しています` : ok.length ? 'ここに穴を足す' : 'ほかの穴が近く、ここには開けられません';
    row.className = 'sizes';
    if (!full && (h.d || ok.length)) for (const d of DRILLS) {
      const b = document.createElement('button');
      b.type = 'button'; b.textContent = d; b.style.setProperty('--c', COLORS[d]); b.setAttribute('aria-label', `${d}mm`);
      b.disabled = !ok.includes(d) && d !== h.d;
      if (d === h.d) b.setAttribute('aria-pressed', 'true');
      b.addEventListener('click', () => (h.d ? d !== h.d && this.act.change(s.i, d) : (this.sel = null, this.act.add(h.x, h.y, d))));
      row.append(b);
    }
    const end = document.createElement('div');
    end.className = 'ends';
    if (h.d) { const b = document.createElement('button'); b.type = 'button'; b.textContent = '消す'; b.addEventListener('click', () => this.drop()); end.append(b); }
    const c = document.createElement('button'); c.type = 'button'; c.textContent = '閉じる'; c.addEventListener('click', () => this.pick(null)); end.append(c);
    this.bar.replaceChildren(p, row, end);
  }
  place(x, y, d) { const s = this.grip.style; s.left = `${(x / this.W) * 100}%`; s.top = `${(y / this.H) * 100}%`; s.setProperty('--d', `${(d / this.W) * 100}cqw`); }
  drop() { const i = this.sel?.i; this.sel = null; if (i !== undefined) this.act.remove(i); }
  /** (x,y) にいちばん近い、決まりを守れる場所。なければ null */
  nearest(x, y, d, skip) {
    for (let r = 0; r <= 8; r += 0.5) for (let a = 0, n = r ? Math.ceil(r * 8) : 1; a < n; a++) {
      const X = x + r * Math.cos((a / n) * 6.2832), Y = y + r * Math.sin((a / n) * 6.2832);
      if (this.fits(X, Y, skip).includes(d)) return [Math.round(X * 10) / 10, Math.round(Y * 10) / 10];
    }
    return null;
  }
  moveTo(i, x, y) { const h = this.holes[i], p = this.nearest(x, y, h.d, i); if (p && hyp(p[0] - h.x, p[1] - h.y) > 0.05) { this.act.move(i, ...p); return true; } this.mark(); return false; }
  drag(e) {
    const i = this.sel?.i;
    if (i === undefined || e.button) return;
    e.preventDefault();
    this.grip.focus({ preventScroll: true });
    const h = this.holes[i], [x0, y0] = this.mm(e);
    let x = h.x, y = h.y, far = false;
    this.grip.setPointerCapture(e.pointerId);
    const move = (q) => { const [a, b] = this.mm(q); x = h.x + a - x0; y = h.y + b - y0; far = far || hyp(x - h.x, y - h.y) > 0.8; if (far) { this.place(x, y, h.d); this.grip.classList.toggle('bad', !this.fits(x, y, i).includes(h.d)); } };
    const end = (q) => { this.grip.removeEventListener('pointermove', move); this.grip.removeEventListener('pointerup', end); this.grip.removeEventListener('pointercancel', end); this.grip.classList.remove('bad'); if (far && q.type === 'pointerup') this.moveTo(i, x, y); else this.mark(); };
    this.grip.addEventListener('pointermove', move); this.grip.addEventListener('pointerup', end); this.grip.addEventListener('pointercancel', end);
  }
  key(e) {
    const i = this.sel?.i, v = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (e.key === 'Escape') { this.pick(null); return; }
    if (i === undefined) return;
    if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); this.drop(); }
    if (v) { e.preventDefault(); const h = this.holes[i], x = Math.round((h.x + v[0]) * 10) / 10, y = Math.round((h.y + v[1]) * 10) / 10; if (this.fits(x, y, i).includes(h.d)) this.act.move(i, x, y); }
  }
}
