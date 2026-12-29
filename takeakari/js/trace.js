// 画像やロゴの形を、AI を使わずに設計データへ写しとる
//
//   1. 背景の色を見つけ、背景とちがう部分を「形」として抜き出す(mask)
//   2. 形を 3 通りに読み取る
//        line    … 線のまん中をなぞる(線画のロゴ・文字向き)
//        edge    … 形のふちをなぞる(べた塗りのマーク向き)
//        pack    … 太いところは大きな穴、細いところは小さな穴で埋める(影絵向き)
// 計算は {data,width,height}(RGBA)だけで行うので、Node でもブラウザでも動く。

import { DRILLS, MIN_GAP, BIG, snap, apart, idealGap } from './engine.js';

const hyp = Math.hypot;
const LIN = Float32Array.from({ length: 256 }, (_, i) => { const v = i / 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
// 見た目の差がそのまま距離になる色の表し方(OKLab)
function lab(r, g, b) {
  r = LIN[r]; g = LIN[g]; b = LIN[b];
  const l = Math.cbrt(0.4122 * r + 0.5363 * g + 0.0515 * b), m = Math.cbrt(0.2119 * r + 0.6807 * g + 0.1074 * b), s = Math.cbrt(0.0883 * r + 0.2817 * g + 0.63 * b);
  return [0.2105 * l + 0.7936 * m - 0.0041 * s, 1.978 * l - 2.4286 * m + 0.4506 * s, 0.0259 * l + 0.7828 * m - 0.8087 * s];
}

function median(a) { a.sort((x, y) => x - y); return a[a.length >> 1]; }

// 明暗の分かれ目(大津の方法)
function otsu(v, max) {
  const n = 128, h = new Float64Array(n);
  for (const x of v) h[Math.min(n - 1, (x / max * n) | 0)]++;
  let sum = 0, sb = 0, wb = 0, best = 0, at = n / 4;
  for (let i = 0; i < n; i++) sum += i * h[i];
  for (let i = 0; i < n; i++) {
    wb += h[i]; sb += i * h[i];
    const wf = v.length - wb;
    if (!wb || !wf) continue;
    const s = wb * wf * (sb / wb - (sum - sb) / wf) ** 2;
    if (s > best) { best = s; at = i; }
  }
  return ((at + 1) / n) * max;
}

function blur(f, w, h, r) { // 箱型のぼかしを 2 回
  let a = f, b = new Float32Array(w * h);
  for (let pass = 0; pass < 2; pass++) for (const [n, m, s, t] of [[h, w, 1, w], [w, h, w, 1]]) {
    for (let i = 0; i < n; i++) {
      let sum = 0;
      const at = (k) => a[i * t + Math.min(m - 1, Math.max(0, k)) * s];
      for (let k = -r; k <= r; k++) sum += at(k);
      for (let k = 0; k < m; k++) { b[i * t + k * s] = sum / (2 * r + 1); sum += at(k + r + 1) - at(k - r); }
    }
    [a, b] = [b, pass || a !== f ? a : new Float32Array(w * h)];
  }
  return a;
}

// つながった部分ごとに分け、小さなごみを消す。val=1 は形、0 は形の中の小さな穴
function clean(m, w, h, val, least) {
  const seen = new Uint8Array(w * h), q = new Int32Array(w * h);
  for (let s = 0; s < w * h; s++) {
    if (seen[s] || m[s] !== val) continue;
    let a = 0, b = 0;
    q[b++] = s; seen[s] = 1;
    while (a < b) {
      const i = q[a++], x = i % w;
      for (const j of [x ? i - 1 : -1, x < w - 1 ? i + 1 : -1, i - w, i + w]) if (j >= 0 && j < w * h && !seen[j] && m[j] === val) { seen[j] = 1; q[b++] = j; }
    }
    if (b < least) for (let k = 0; k < b; k++) m[q[k]] = 1 - val;
  }
}

// 本体から離れたところにある小さな写りこみを取り除く。文字のように近くに並ぶものは、つながりとして残す
function gather(m, w, h) {
  const seen = new Uint8Array(w * h), q = new Int32Array(w * h), parts = [];
  let all = 0;
  for (let s = 0; s < w * h; s++) {
    if (seen[s] || !m[s]) continue;
    let a = 0, b = 0;
    const o = { x0: w, y0: h, x1: 0, y1: 0, px: null };
    q[b++] = s; seen[s] = 1;
    while (a < b) {
      const i = q[a++], x = i % w, y = (i / w) | 0;
      o.x0 = Math.min(o.x0, x); o.x1 = Math.max(o.x1, x); o.y0 = Math.min(o.y0, y); o.y1 = Math.max(o.y1, y);
      for (const j of [x ? i - 1 : -1, x < w - 1 ? i + 1 : -1, i - w, i + w]) if (j >= 0 && j < w * h && !seen[j] && m[j]) { seen[j] = 1; q[b++] = j; }
    }
    o.px = q.slice(0, b); all += b; parts.push(o);
  }
  if (parts.length < 2) return;
  parts.sort((a, b) => b.px.length - a.px.length);
  const reach = Math.max(w, h) * 0.09, box = { ...parts[0] }, rest = parts.slice(1);
  for (let go = true; go;) {
    go = false;
    for (let i = rest.length - 1; i >= 0; i--) {
      const o = rest[i], gap = Math.max(o.x0 - box.x1, box.x0 - o.x1, o.y0 - box.y1, box.y0 - o.y1);
      if (gap > reach && o.px.length < all * 0.06) continue;
      box.x0 = Math.min(box.x0, o.x0); box.x1 = Math.max(box.x1, o.x1); box.y0 = Math.min(box.y0, o.y0); box.y1 = Math.max(box.y1, o.y1);
      rest.splice(i, 1); go = true;
    }
  }
  for (const o of rest) for (const i of o.px) m[i] = 0;
}

/**
 * 画像から形を抜き出す。cut: 拾う濃さ(-2=薄い線まで拾う 〜 0=自動 〜 2=濃いところだけ)、invert: 形と背景を入れかえる
 * 戻り値: {m, w, h, box:[x0,y0,x1,y1], area(0〜1)}。形が見つからなければ box は null
 */
export function maskOf(img, { cut = 0, invert = false } = {}) {
  const { data: p, width: w, height: h } = img, n = w * h, f = new Float32Array(n);
  let clear = 0, dark = 0, seen = 0;
  for (let i = 0; i < n; i++) { const a = p[i * 4 + 3]; if (a < 128) clear++; else { dark += p[i * 4] + p[i * 4 + 1] + p[i * 4 + 2]; seen++; } }
  const alpha = clear > n * 0.02, under = alpha && dark / Math.max(1, seen) > 560 ? 0 : 255; // 透明な背景は、絵が明るければ黒、暗ければ白とみなす
  const px = (i) => { const a = p[i * 4 + 3] / 255; return [0, 1, 2].map((k) => Math.round(p[i * 4 + k] * a + under * (1 - a))); };
  const edge = [[], [], []], t = Math.max(1, Math.round(Math.min(w, h) * 0.015));
  if (!alpha) for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) if (x < t || y < t || x >= w - t || y >= h - t) lab(...px(y * w + x)).forEach((v, k) => edge[k].push(v));
  const bg = alpha ? lab(under, under, under) : edge.map(median);
  let max = 0;
  for (let i = 0; i < n; i++) { const c = lab(...px(i)); f[i] = hyp(c[0] - bg[0], c[1] - bg[1], c[2] - bg[2]); if (f[i] > max) max = f[i]; }
  if (max < 0.05) return { m: new Uint8Array(n), w, h, box: null, area: 0 };
  const g = blur(f, w, h, 1), auto = otsu(g, max), thr = cut > 0 ? auto + (max - auto) * Math.min(0.9, cut * 0.4) : auto * 2 ** cut, m = new Uint8Array(n);
  for (let i = 0; i < n; i++) m[i] = (g[i] > thr) !== invert ? 1 : 0;
  clean(m, w, h, 1, Math.max(6, n * 0.00035));
  clean(m, w, h, 0, Math.max(6, n * 0.0002));
  gather(m, w, h);
  let x0 = w, y0 = h, x1 = -1, y1 = -1, area = 0;
  for (let i = 0; i < n; i++) if (m[i]) { const x = i % w, y = (i / w) | 0; area++; x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); }
  return { m, w, h, box: x1 < 0 ? null : [x0, y0, x1 + 1, y1 + 1], area: area / n };
}

// それぞれの点から、形のふちまでの距離(画素)
function depth({ m, w, h }) {
  const d = new Float32Array(w * h), D = Math.SQRT2;
  for (let i = 0; i < w * h; i++) d[i] = m[i] ? 1e6 : 0;
  const at = (x, y) => (x < 0 || y < 0 || x >= w || y >= h ? 0 : d[y * w + x]);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) { const i = y * w + x; if (d[i]) d[i] = Math.min(d[i], at(x - 1, y) + 1, at(x, y - 1) + 1, at(x - 1, y - 1) + D, at(x + 1, y - 1) + D); }
  for (let y = h - 1; y >= 0; y--) for (let x = w - 1; x >= 0; x--) { const i = y * w + x; if (d[i]) d[i] = Math.min(d[i], at(x + 1, y) + 1, at(x, y + 1) + 1, at(x + 1, y + 1) + D, at(x - 1, y + 1) + D); }
  return d;
}

// 線を太さ 1 画素まで細らせる(Zhang–Suen)
function thin({ m, w, h }) {
  const W = w + 2, H = h + 2, a = new Uint8Array(W * H);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) a[(y + 1) * W + x + 1] = m[y * w + x];
  let live = [];
  for (let i = 0; i < W * H; i++) if (a[i]) live.push(i);
  const N = [-W, -W + 1, 1, W + 1, W, W - 1, -1, -W - 1];
  for (let go = true; go;) {
    go = false;
    for (const odd of [0, 1]) {
      const cut = [];
      for (const i of live) {
        let b = 0, t = 0;
        for (let k = 0; k < 8; k++) { const v = a[i + N[k]]; b += v; if (!v && a[i + N[(k + 1) % 8]]) t++; }
        if (b < 2 || b > 6 || t !== 1) continue;
        const n = a[i - W], e = a[i + 1], s = a[i + W], o = a[i - 1];
        if (odd ? !(n && e && o) && !(n && s && o) : !(n && e && s) && !(e && s && o)) cut.push(i);
      }
      for (const i of cut) a[i] = 0;
      if (cut.length) { go = true; live = live.filter((i) => a[i]); }
    }
  }
  const out = new Uint8Array(w * h);
  for (const i of live) out[(((i / W) | 0) - 1) * w + (i % W) - 1] = 1;
  return out;
}

// 細らせた線を、分かれ道で区切った折れ線の集まりにする
function strokes(sk, dist, w, h) {
  const at = (x, y) => (x >= 0 && y >= 0 && x < w && y < h ? sk[y * w + x] : 0);
  const next = (i) => { // 隣の画素。ななめは、たてよこでつながっていないときだけ
    const x = i % w, y = (i / w) | 0, r = [];
    for (const [dx, dy] of [[1, 0], [0, 1], [-1, 0], [0, -1]]) if (at(x + dx, y + dy)) r.push(i + dx + dy * w);
    for (const [dx, dy] of [[1, 1], [-1, 1], [-1, -1], [1, -1]]) if (at(x + dx, y + dy) && !at(x + dx, y) && !at(x, y + dy)) r.push(i + dx + dy * w);
    return r;
  };
  const deg = new Uint8Array(w * h), used = new Set(), out = [];
  for (let i = 0; i < w * h; i++) if (sk[i]) deg[i] = next(i).length;
  const key = (a, b) => (a < b ? a * w * h + b : b * w * h + a);
  const walk = (s, n) => {
    const p = [s, n]; used.add(key(s, n));
    while (deg[p[p.length - 1]] === 2) {
      const i = p[p.length - 1], j = next(i).find((k) => k !== p[p.length - 2]);
      if (j === undefined || used.has(key(i, j))) break;
      used.add(key(i, j)); p.push(j);
      if (j === s) break;
    }
    return p;
  };
  for (let i = 0; i < w * h; i++) if (sk[i] && deg[i] !== 2) for (const n of next(i)) if (!used.has(key(i, n))) out.push(walk(i, n));
  for (let i = 0; i < w * h; i++) if (sk[i] && deg[i] === 2) for (const n of next(i)) if (!used.has(key(i, n))) out.push(walk(i, n));
  // 線の太さのせいで生えた短いひげを取り、まっすぐつながる線どうしを 1 本に継ぐ
  let list = out.map((p) => ({ p }));
  const len = (p) => { let s = 0; for (let k = 1; k < p.length; k++) s += hyp((p[k] % w) - (p[k - 1] % w), ((p[k] / w) | 0) - ((p[k - 1] / w) | 0)); return s; };
  for (let round = 0; round < 3; round++) {
    const ends = new Map(), note = (i, l) => { const a = ends.get(i); if (a) a.push(l); else ends.set(i, [l]); };
    for (const l of list) { note(l.p[0], l); note(l.p[l.p.length - 1], l); }
    const drop = new Set();
    for (const [i, a] of ends) if (a.length >= 3) for (const l of a) {
      const far = l.p[0] === i ? l.p[l.p.length - 1] : l.p[0];
      if (far !== i && ends.get(far).length === 1 && len(l.p) < dist[i] * 1.25 + 1.5 && a.filter((q) => !drop.has(q)).length > 2) drop.add(l);
    }
    if (drop.size) { list = list.filter((l) => !drop.has(l)); ends.clear(); for (const l of list) { note(l.p[0], l); note(l.p[l.p.length - 1], l); } }
    let joined = false;
    for (const [i, a] of ends) {
      const dir = (l) => { const q = l.p[0] === i ? l.p : l.p.slice().reverse(), k = q[Math.min(q.length - 1, 9)]; const v = [(k % w) - (i % w), ((k / w) | 0) - ((i / w) | 0)], s = hyp(...v) || 1; return [v[0] / s, v[1] / s]; };
      let best = null;
      const open = a.filter((l) => !l.gone && l.p[0] !== l.p[l.p.length - 1] && (l.p[0] === i || l.p[l.p.length - 1] === i));
      for (let x = 0; x < open.length; x++) for (let y = x + 1; y < open.length; y++) { const u = dir(open[x]), v = dir(open[y]), c = u[0] * v[0] + u[1] * v[1]; if ((c < -0.8 || open.length === 2) && (!best || c < best[2])) best = [open[x], open[y], c]; }
      if (!best) continue;
      const [A, B] = best, pa = A.p[0] === i ? A.p.slice().reverse() : A.p, pb = B.p[0] === i ? B.p : B.p.slice().reverse();
      A.p = pa.concat(pb.slice(1)); B.gone = true; joined = true;
    }
    list = list.filter((l) => !l.gone);
    if (!drop.size && !joined) break;
  }
  return list.map((l) => l.p.map((i) => [(i % w) + 0.5, ((i / w) | 0) + 0.5, dist[i]]));
}

// ぎざぎざをならす(端は動かさない)
function relax(p, closed, r = 3, times = 2) {
  for (let t = 0; t < times; t++) {
    const n = p.length;
    p = p.map((q, i) => {
      const k = closed ? r : Math.min(r, i, n - 1 - i);
      if (!k) return q;
      const s = [0, 0, 0];
      for (let j = -k; j <= k; j++) { const a = p[(i + j + n) % n]; s[0] += a[0]; s[1] += a[1]; s[2] += a[2] || 0; }
      return s.map((v) => v / (2 * k + 1));
    });
  }
  return p;
}
// 形を保ったまま点を減らす(Douglas–Peucker)
function simplify(p, e) {
  if (p.length < 3) return p;
  const keep = new Uint8Array(p.length), st = [[0, p.length - 1]];
  keep[0] = keep[p.length - 1] = 1;
  while (st.length) {
    const [a, b] = st.pop(), dx = p[b][0] - p[a][0], dy = p[b][1] - p[a][1], l = hyp(dx, dy);
    let m = 0, k = -1;
    for (let i = a + 1; i < b; i++) { const d = l < 1e-6 ? hyp(p[i][0] - p[a][0], p[i][1] - p[a][1]) : Math.abs(dy * (p[i][0] - p[a][0]) - dx * (p[i][1] - p[a][1])) / l; if (d > m) { m = d; k = i; } }
    if (m > e) { keep[k] = 1; st.push([a, k], [k, b]); }
  }
  return p.filter((_, i) => keep[i]);
}

// 形のふちを、なめらかな輪として取り出す(marching squares)
function outlines({ m, w, h }) {
  const W = w + 4, H = h + 4, f = new Float32Array(W * H);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) f[(y + 2) * W + x + 2] = m[y * w + x];
  const g = blur(f, W, H, 1), seg = new Map(), id = (x, y, v) => (y * W + x) * 2 + v;
  const cut = (a, b) => (0.5 - a) / (b - a), pos = new Map();
  for (let y = 0; y < H - 1; y++) for (let x = 0; x < W - 1; x++) {
    const a = g[y * W + x], b = g[y * W + x + 1], c = g[(y + 1) * W + x + 1], d = g[(y + 1) * W + x], k = (a > 0.5) | ((b > 0.5) << 1) | ((c > 0.5) << 2) | ((d > 0.5) << 3);
    if (!k || k === 15) continue;
    const T = id(x, y, 0), R = id(x + 1, y, 1), B = id(x, y + 1, 0), L = id(x, y, 1);
    const put = (s, e) => {
      seg.set(s, e);
      for (const q of [s, e]) if (!pos.has(q)) pos.set(q, q === T ? [x + cut(a, b), y] : q === R ? [x + 1, y + cut(b, c)] : q === B ? [x + cut(d, c), y + 1] : [x, y + cut(a, d)]);
    };
    // 形を右手に見て進む向き
    ({ 1: () => put(L, T), 2: () => put(T, R), 3: () => put(L, R), 4: () => put(R, B), 5: () => { put(L, T); put(R, B); }, 6: () => put(T, B), 7: () => put(L, B), 8: () => put(B, L), 9: () => put(B, T), 10: () => { put(T, R); put(B, L); }, 11: () => put(B, R), 12: () => put(R, L), 13: () => put(R, T), 14: () => put(T, L) })[k]();
  }
  const out = [];
  while (seg.size) {
    const s = seg.keys().next().value, p = [];
    let k = s;
    while (seg.has(k)) { const e = seg.get(k); seg.delete(k); const q = pos.get(k); p.push([q[0] - 1.5, q[1] - 1.5]); k = e; }
    if (p.length > 6) out.push(p);
  }
  return out;
}

// 線の長さと穴の大きさから、穴の数を見積もる(engine の理想の間隔と同じ式)
const count = (list) => list.reduce((s, o) => { const d = Array.isArray(o.mm) ? o.mm.reduce((a, b) => a + b) / o.mm.length : o.mm; return s + o.l / (d + idealGap(d)) + 1; }, 0);
// 大きい穴から順に試し、上限に見合う細かさを選ぶ。穴が少なすぎると形が読めないため(goal=目標の穴の数)
function finest(make, goal) { let o; for (const f of [1, 0.8, 0.64, 0.5, 0.4]) { o = make(f); if (count(o) >= goal) break; } return o; }
const R1 = (v) => Math.round(v * 10) / 10;
const path = (p, closed) => 'M' + p.map((q) => `${R1(q[0])} ${R1(q[1])}`).join('L') + (closed ? 'Z' : '');
const long = (p) => p.reduce((s, q, i) => (i ? s + hyp(q[0] - p[i - 1][0], q[1] - p[i - 1][1]) : 0), 0);

/** 形の太さ(全体の大きさに対する割合)。線で描かれたロゴは 0.1 くらいまで、塗られた形は 0.15 より大きい */
export function thickness({ m, w, h, box }) {
  if (!box) return 0;
  let area = 0, rim = 0;
  for (let y = box[1]; y < box[3]; y++) for (let x = box[0]; x < box[2]; x++) {
    const i = y * w + x;
    if (!m[i]) continue;
    area++;
    rim += (x === 0 || !m[i - 1]) + (x === w - 1 || !m[i + 1]) + (y === 0 || !m[i - w]) + (y === h - 1 || !m[i + w]);
  }
  return (2 * area) / (rim * 0.785) / Math.max(box[2] - box[0], box[3] - box[1]); // 0.785 は、階段状のふちを実際の長さに直す割合
}

/**
 * 形を設計データにする。how: 'line' | 'edge' | 'pack'
 * o: { W, H, cap, pad(ふちの余白 mm), size(穴の大きさの倍率) }
 */
export function traceParts(mask, how, { W, H, cap, pad = 14, size = 1 }) {
  if (!mask.box) return [];
  const [x0, y0, x1, y1] = mask.box, s = Math.min((W - pad * 2) / (x1 - x0), (H - pad * 2) / (y1 - y0));
  const X = (x) => W / 2 + (x - (x0 + x1) / 2) * s, Y = (y) => H / 2 + (y - (y0 + y1) / 2) * s;
  if (how === 'edge') {
    const list = outlines(mask).map((p) => {
      const q = relax(p, true, 2).map(([x, y]) => [X(x), Y(y)]);
      let a = 0;
      for (let i = 0; i < q.length; i++) { const u = q[i], v = q[(i + 1) % q.length]; a += u[0] * v[1] - v[0] * u[1]; }
      q.push(q[0]);
      return { q: simplify(q, 0.45), l: long(q), a: a / 2 };
    }).filter((o) => o.l > 16 && Math.abs(o.a) > 12).sort((a, b) => b.l - a.l).slice(0, 40);
    return finest((f) => list.map((o) => ({ ...o, mm: snap(Math.max(2, (o.l > list[0].l * 0.3 ? 10 : 6) * f) * size) })), cap * 1.05) // 隣り合うふちで置けない分を見こむ
      .map((o) => ({ k: 'line', name: o.a > 0 ? 'ふち' : '内側のふち', d: path(o.q.slice(0, -1), true), mm: o.mm }));
  }
  const dist = depth(mask);
  if (how === 'line') {
    const list = strokes(thin(mask), dist, mask.w, mask.h).map((p) => {
      const closed = p.length > 8 && hyp(p[0][0] - p[p.length - 1][0], p[0][1] - p[p.length - 1][1]) < 1.5;
      const q = relax(p, closed).map(([x, y, d]) => [X(x), Y(y), d * 2 * s]), l = long(q);
      const n = Math.max(1, Math.min(6, Math.round(l / 28))), mm = [];
      for (let i = 0; i <= n; i++) { // 線の太さを、穴の大きさにうつす
        const a = q.slice(Math.max(0, Math.floor(((i - 0.5) / n) * q.length)), Math.ceil(((i + 0.5) / n) * q.length));
        mm.push(median(a.map((v) => v[2])));
      }
      return { q: simplify(q, 0.45), l, closed, mm, big: l * Math.max(...mm) };
    }).filter((o) => o.l > 5).sort((a, b) => b.big - a.big).slice(0, 60);
    return finest((f) => list.map((o) => {
      const mm = o.mm.map((v) => snap(Math.min(12, Math.max(2, v * 0.9)) * f * size));
      return { ...o, mm: mm.every((v) => Math.abs(v - mm[0]) <= 2) ? snap(median(mm)) : mm };
    }), cap * 0.6).map((o) => ({ k: 'line', name: '線', d: path(o.closed ? o.q.slice(0, -1) : o.q, o.closed), mm: o.mm }));
  }
  // pack：太いところから順に、入るいちばん大きな穴を置く。上限に収まるまで間隔を広げる
  const spots = [];
  for (let y = 0; y < mask.h; y++) for (let x = 0; x < mask.w; x++) { const d = dist[y * mask.w + x]; if (d > 0.9) spots.push([X(x + 0.5), Y(y + 0.5), d * s]); }
  spots.sort((a, b) => b[2] - a[2]);
  const fill = (gap, least) => {
    const out = [], cell = new Map(), C = 10;
    for (const [x, y, d] of spots) {
      const fit = Math.min(15, d * 1.5 * size); // 半径がふちまでの 3/4 になる大きさ
      let dr = DRILLS[0];
      for (const q of DRILLS) if (q <= fit) dr = q;
      if (dr < least && !(d * 2 >= least)) continue;
      if (dr < least) dr = least;
      let ok = x > dr / 2 + 3 && y > dr / 2 + 3 && x < W - dr / 2 - 3 && y < H - dr / 2 - 3;
      const gx = Math.floor(x / C), gy = Math.floor(y / C), n = Math.ceil((dr / 2 + 8.5 + gap) / C);
      for (let i = gx - n; ok && i <= gx + n; i++) for (let j = gy - n; ok && j <= gy + n; j++) for (const o of cell.get(i * 999 + j) || []) if (hyp(o[0] - x, o[1] - y) < (o[2] + dr) / 2 + Math.max(gap, apart(o[0] - x, o[2], dr) + 0.1)) { ok = false; break; }
      if (!ok) continue;
      const o = [R1(x), R1(y), dr];
      out.push(o);
      const k = gx * 999 + gy, c = cell.get(k);
      if (c) c.push(o); else cell.set(k, [o]);
      if (out.length > 400) break;
    }
    return out;
  };
  let got = null;
  for (const [gap, least] of [[MIN_GAP + 0.2, 2], [4.8, 2], [4.4, 4], [5.4, 4], [6.6, 4], [5, 6], [7, 6], [9, 6], [12, 6], [16, 6], [24, 6], [40, 6]]) { got = fill(gap, least); if (got.length <= cap) break; }
  return [{ k: 'hole', name: '面', at: got.slice(0, cap) }];
}

/* ---------- ブラウザ用 ---------- */

/** SVG は大きさが書かれていないことがあり、そのままでは一部しか描かれない。長い辺が 1200 になる大きさをつけて返す */
export async function sizedSvg(blob) {
  const s = new DOMParser().parseFromString(await blob.text(), 'image/svg+xml').documentElement;
  if (s.nodeName !== 'svg') return blob;
  const side = (k) => { const v = s.getAttribute(k) || ''; return v.includes('%') ? 0 : parseFloat(v) || 0; }, v = (s.getAttribute('viewBox') || '').trim().split(/[\s,]+/).map(Number), boxed = v.length === 4 && v[2] > 0 && v[3] > 0;
  const w = boxed ? v[2] : side('width') || 300, h = boxed ? v[3] : side('height') || 300, k = 1200 / Math.max(w, h);
  if (!boxed) s.setAttribute('viewBox', `0 0 ${w} ${h}`);
  s.setAttribute('width', w * k); s.setAttribute('height', h * k);
  return new Blob([new XMLSerializer().serializeToString(s)], { type: 'image/svg+xml' });
}

/** 画像ファイル(Blob)を読む。crop:[左,上,右,下] は切り取る範囲(0〜1)。写しとりやすいように、長い辺を 340px に縮める */
export async function readImage(blob, { crop = [0, 0, 1, 1], side = 340 } = {}) {
  const bmp = await createImageBitmap(blob, { imageOrientation: 'from-image' }).catch(async () => {
    const u = URL.createObjectURL(blob), i = new Image();
    try { i.src = u; await i.decode(); return i; } finally { setTimeout(() => URL.revokeObjectURL(u), 4000); }
  });
  const bw = bmp.width || bmp.naturalWidth || side, bh = bmp.height || bmp.naturalHeight || side;
  const sx = crop[0] * bw, sy = crop[1] * bh, w0 = Math.max(1, (crop[2] - crop[0]) * bw), h0 = Math.max(1, (crop[3] - crop[1]) * bh), k = Math.min(side / Math.max(w0, h0), 4);
  let cv = null, g, w = w0, h = h0;
  do { // 半分ずつ縮めて、細い線が消えないようにする
    w = Math.max(Math.round(w0 * k), Math.round(w / 2)); h = Math.max(Math.round(h0 * k), Math.round(h / 2));
    const c = document.createElement('canvas');
    c.width = w; c.height = h; g = c.getContext('2d', { willReadFrequently: true });
    g.imageSmoothingQuality = 'high';
    if (cv) g.drawImage(cv, 0, 0, w, h); else g.drawImage(bmp, sx, sy, w0, h0, 0, 0, w, h);
    cv = c;
  } while (w > Math.round(w0 * k));
  return g.getImageData(0, 0, cv.width, cv.height);
}

// 文字を並べる向きを決める。空白と改行は、行の区切りとして扱う
const rowsOf = (text) => text.trim().split(/[\s　]+/).filter(Boolean).slice(0, 4).map((r) => [...r].slice(0, 8));

/** 文字を大きく描いた画像を作る(線・ふちを写しとるため)。tall=たて書き */
export function textImage(text, { font, tall = true, side = 340 }) {
  const rows = rowsOf(text), n = Math.max(1, ...rows.map((r) => r.length)), u = 160, cv = document.createElement('canvas');
  cv.width = (tall ? rows.length : n) * u; cv.height = (tall ? n : rows.length) * u;
  const g = cv.getContext('2d', { willReadFrequently: true });
  g.fillStyle = '#fff'; g.fillRect(0, 0, cv.width, cv.height);
  g.fillStyle = '#000'; g.font = font.replace('$', `${u * 0.94}px`); g.textAlign = 'center'; g.textBaseline = 'middle';
  rows.forEach((r, i) => r.forEach((c, j) => {
    const x = (tall ? rows.length - 1 - i : j) * u + u / 2, y = (tall ? j : i) * u + u / 2;
    g.save(); g.translate(x, y);
    if (tall && /[ーｰ－〜～\-―…]/.test(c)) g.rotate(Math.PI / 2); // たて書きでは、のばす棒を立てる
    g.fillText(c, 0, u * 0.03); g.restore();
  }));
  const k = side / Math.max(cv.width, cv.height), o = document.createElement('canvas');
  o.width = Math.round(cv.width * k); o.height = Math.round(cv.height * k);
  const q = o.getContext('2d', { willReadFrequently: true });
  q.imageSmoothingQuality = 'high'; q.drawImage(cv, 0, 0, o.width, o.height);
  return q.getImageData(0, 0, o.width, o.height);
}

// 16 ドットの書体を大きく描き、升目の位置を合わせてから 1 升ずつ読む
const U = 8;
let pad;
function dots(c, turn) {
  if (!pad) { const cv = document.createElement('canvas'); cv.width = cv.height = 20 * U; pad = cv.getContext('2d', { willReadFrequently: true }); }
  const N = 20 * U, g = pad;
  g.fillStyle = '#fff'; g.fillRect(0, 0, N, N); g.fillStyle = '#000';
  g.font = `${16 * U}px "DotGothic16",monospace`; g.textAlign = 'center'; g.textBaseline = 'middle';
  g.save(); g.translate(N / 2, N / 2); if (turn) g.rotate(Math.PI / 2); g.fillText(c, 0, 0); g.restore();
  const p = g.getImageData(0, 0, N, N).data, sum = new Uint32Array((N + 1) * (N + 1));
  for (let y = 0; y < N; y++) for (let x = 0, r = 0; x < N; x++) { r += p[(y * N + x) * 4] < 128 ? 1 : 0; sum[(y + 1) * (N + 1) + x + 1] = sum[y * (N + 1) + x + 1] + r; }
  const ink = (x, y) => (sum[(y + U) * (N + 1) + x + U] - sum[y * (N + 1) + x + U] - sum[(y + U) * (N + 1) + x] + sum[y * (N + 1) + x]) / (U * U);
  let best = null;
  for (let v = 0; v < U; v++) for (let u = 0; u < U; u++) { // 升がまっ黒かまっ白になる位置をさがす
    let mud = 0;
    for (let y = v; y + U <= N; y += U) for (let x = u; x + U <= N; x += U) { const k = ink(x, y); mud += Math.min(k, 1 - k); }
    if (!best || mud < best[0]) best = [mud, u, v];
  }
  const at = [];
  for (let y = best[2], j = 0; y + U <= N; y += U, j++) for (let x = best[1], i = 0; x + U <= N; x += U, i++) if (ink(x, y) > 0.5) at.push([i, j]);
  if (!at.length) return null;
  const xs = at.map((q) => q[0]), ys = at.map((q) => q[1]), x0 = Math.min(...xs), y0 = Math.min(...ys);
  return { c, at: at.map(([x, y]) => [x - x0, y - y0]), w: Math.max(...xs) - x0 + 1, h: Math.max(...ys) - y0 + 1 };
}

/** 点で描いた文字(書体は DotGothic16)。1 文字が 1 部品。戻り値 {parts, need(必要な穴の数), pitch(点の間隔 mm)} */
export function dotText(text, { W, H, tall = true }) {
  const glyph = (r) => r.map((c) => dots(c, tall && /[ーｰ－〜～\-―…]/.test(c))).filter(Boolean);
  const given = rowsOf(text).map(glyph).filter((r) => r.length), all = given.flat();
  if (!all.length) return { parts: [], need: 0, pitch: 0 };
  const GAP = 2, len = (r) => r.reduce((s, q) => s + (tall ? q.h : q.w) + GAP, -GAP), wide = (r) => Math.max(...r.map((q) => (tall ? q.w : q.h)));
  const plan = (rows) => {
    const along = Math.max(...rows.map(len)), across = rows.reduce((s, r) => s + wide(r) + GAP, -GAP);
    return { rows, along, across, pitch: Math.min(((tall ? H : W) - 26) / (along - 1), ((tall ? W : H) - 26) / (across - 1), 13) };
  };
  let best = plan(given);
  if (given.length === 1) for (let n = 2; n <= 3 && n <= all.length; n++) { // 1 行で細かくなりすぎるときは、折り返す
    const m = Math.ceil(all.length / n), p = plan(Array.from({ length: n }, (_, i) => all.slice(i * m, (i + 1) * m)).filter((r) => r.length));
    if (best.pitch < MIN_GAP + 2 && p.pitch > best.pitch) best = p;
  }
  const { rows, along, across, pitch } = best, parts = [], d = DRILLS.findLast((v) => v <= 10 && pitch - v >= MIN_GAP + (v >= BIG ? 1 : 0)) ?? 2;
  let a = -(across - 1) / 2;
  for (const r of rows) {
    const m = wide(r);
    let b = -(along - 1) / 2; // 行の頭をそろえる
    for (const q of r) {
      const dx = tall ? -(a + (m - q.w) / 2) - q.w + 1 : b, dy = tall ? b : a + (m - q.h) / 2;
      parts.push({ k: 'hole', name: q.c, at: q.at.map(([x, y]) => [R1(W / 2 + (dx + x) * pitch), R1(H / 2 + (dy + y) * pitch), d]) });
      b += (tall ? q.h : q.w) + GAP;
    }
    a += m + GAP;
  }
  return { parts, need: all.reduce((s, p) => s + p.at.length, 0), pitch };
}
