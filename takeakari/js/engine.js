// 点の配置エンジン
//
// 線・輪・面・散らしなどの「設計データ(parts)」を、実際にドリルで開ける穴の一覧に変える。
// ここを通った穴は、必ず次の決まりを守る。
//   1. 穴の径は DRILLS の 8 種類だけ
//   2. 穴の数は上限(cap)以下
//   3. 穴のふち同士は最小間隔(minGap)以上あける。大きい穴が縦に並ぶところは、さらに 1mm 広げる(竹は縦に裂けやすいため)
//   4. 型紙の範囲からはみ出さない
//
// 座標はすべて mm。左上が (0,0)、右が +x、下が +y。

export const DRILLS = [2, 4, 6, 8, 10, 12, 14, 15];

// 穴の数の上限は、バーで CAP_MIN〜CAP_MAX から選ぶ
export const CAP_MIN = 40, CAP_MAX = 200, CAP_STEP = 5, CAP_FIRST = 70;
export const CAP_KEEP = 300; // 前の版で保存した作品は、バーの範囲の外でも、そのときの上限のまま開く
const OLD = { easy: 60, normal: 120, hard: 180 };
/** 作品や保存データから、穴の数の上限を読む */
export const readCap = (o) => (Number.isFinite(o?.cap) ? Math.min(CAP_KEEP, Math.max(10, Math.round(o.cap))) : Object.hasOwn(OLD, o?.level) ? OLD[o.level] : CAP_FIRST);

export const MIN_GAP = 4;
export const OLD_GAP = 3; // 前の版で作った作品の間隔。頼まれるまでは、この間隔のまま開く
const WIDEST = 5; // 部品を残したまま間隔を広げるときの、いちばん広い倍率
export const BIG = 8; // これ以上の径どうしが縦に並ぶときは、広めにあける
/** 横に dx ずれた径 a と b の穴の、ふち同士に必要な間隔。any = 向きを問わず、縦に並ぶものとして扱う */
export const apart = (dx, a, b, min = MIN_GAP, any = false) => (min >= 4 && a >= BIG && b >= BIG && (any || Math.abs(dx) < (a + b) / 4) ? min + 1 : min);
export const EDGE = 2; // 型紙のふちと穴のふちの最小距離

const STEP = 0.25; // 線を何 mm きざみで調べるか
const SAME = 0.7; // これより近い 2 点は同じ穴とみなす
const CORNER = 32; // この角度(度)より急に曲がるところは「角」とみなし、必ず穴を置く

const num = (v, d = 0) => (Number.isFinite(+v) && v !== null && v !== '' ? +v : d);
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const hyp = Math.hypot;

// いちばん近いドリル径に丸める
export function snap(mm) {
  let best = DRILLS[0];
  for (const d of DRILLS) if (Math.abs(d - mm) <= Math.abs(best - mm)) best = d;
  return best;
}

// 穴の大きさに合った、見た目のよい間隔(ふちからふちまで)
export const idealGap = (d, min = MIN_GAP) => Math.max(2.6 + 0.25 * d, min + 0.1);

/* ---------- SVG パスの読み取り ---------- */

function reader(d) {
  let i = 0;
  const ws = () => { while (i < d.length && /[\s,]/.test(d[i])) i++; };
  return {
    cmd() { ws(); return i < d.length && /[a-zA-Z]/.test(d[i]) ? d[i++] : null; },
    num() {
      ws();
      const m = /^[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?/.exec(d.slice(i, i + 32));
      if (!m) return null;
      i += m[0].length;
      return +m[0];
    },
    flag() { ws(); const c = d[i]; if (c !== '0' && c !== '1') return null; i++; return +c; },
    end() { ws(); return i >= d.length; },
  };
}

function arcPoints(x0, y0, rx, ry, rot, large, sweep, x1, y1) {
  rx = Math.abs(rx); ry = Math.abs(ry);
  if (!rx || !ry || (x0 === x1 && y0 === y1)) return [[x1, y1]];
  const f = (rot * Math.PI) / 180, c = Math.cos(f), s = Math.sin(f);
  const dx = (x0 - x1) / 2, dy = (y0 - y1) / 2;
  const px = c * dx + s * dy, py = -s * dx + c * dy;
  const k = (px * px) / (rx * rx) + (py * py) / (ry * ry);
  if (k > 1) { rx *= Math.sqrt(k); ry *= Math.sqrt(k); }
  const a = rx * rx * py * py + ry * ry * px * px;
  let q = Math.sqrt(Math.max(0, (rx * rx * ry * ry - a) / a));
  if (large === sweep) q = -q;
  const cxp = (q * rx * py) / ry, cyp = (-q * ry * px) / rx;
  const cx = c * cxp - s * cyp + (x0 + x1) / 2, cy = s * cxp + c * cyp + (y0 + y1) / 2;
  const t0 = Math.atan2((py - cyp) / ry, (px - cxp) / rx);
  let dt = Math.atan2((-py - cyp) / ry, (-px - cxp) / rx) - t0;
  if (sweep && dt < 0) dt += 2 * Math.PI;
  if (!sweep && dt > 0) dt -= 2 * Math.PI;
  const n = clamp(Math.ceil((Math.abs(dt) * Math.max(rx, ry)) / STEP), 8, 1600);
  const out = [];
  for (let i = 1; i <= n; i++) {
    const t = t0 + (dt * i) / n, ex = rx * Math.cos(t), ey = ry * Math.sin(t);
    out.push([c * ex - s * ey + cx, s * ex + c * ey + cy]);
  }
  return out;
}

function bezier(p) {
  let len = 0;
  for (let i = 1; i < p.length; i++) len += hyp(p[i][0] - p[i - 1][0], p[i][1] - p[i - 1][1]);
  const n = clamp(Math.ceil(len / STEP), 4, 1600), out = [];
  for (let i = 1; i <= n; i++) {
    const t = i / n;
    let q = p;
    while (q.length > 1) q = q.slice(1).map((b, j) => [q[j][0] + (b[0] - q[j][0]) * t, q[j][1] + (b[1] - q[j][1]) * t]);
    out.push(q[0]);
  }
  return out;
}

// 折れ線を STEP きざみの点列にし、角の位置に印をつける。joints は区切りの点の番号
function toTrack(pts, joints, closed) {
  const x = [pts[0][0]], y = [pts[0][1]], mark = new Set();
  const isJoint = new Set(joints);
  for (let i = 1; i < pts.length; i++) {
    const [ax, ay] = pts[i - 1], [bx, by] = pts[i], l = hyp(bx - ax, by - ay);
    if (l < 1e-6) { if (isJoint.has(i)) mark.add(x.length - 1); continue; }
    const n = Math.max(1, Math.round(l / STEP));
    for (let k = 1; k <= n; k++) { x.push(ax + ((bx - ax) * k) / n); y.push(ay + ((by - ay) * k) / n); }
    if (isJoint.has(i)) mark.add(x.length - 1);
  }
  let m = x.length;
  if (closed && m > 2 && hyp(x[0] - x[m - 1], y[0] - y[m - 1]) < STEP / 2) { x.pop(); y.pop(); m--; }
  if (m < 2) return { x, y, corner: new Uint8Array(m), len: 0, closed: false };
  const corner = new Uint8Array(m), w = Math.min(6, Math.floor(m / 3) || 1);
  if (closed) mark.add(0);
  for (const raw of mark) {
    const j = raw % m;
    if (!closed && (j === 0 || j === m - 1)) continue;
    const a = closed ? (j - w + m) % m : Math.max(0, j - w), b = closed ? (j + w) % m : Math.min(m - 1, j + w);
    const t = Math.atan2(y[b] - y[j], x[b] - x[j]) - Math.atan2(y[j] - y[a], x[j] - x[a]);
    const turn = Math.abs(((((t * 180) / Math.PI + 540) % 360) + 360) % 360 - 180);
    if (turn > CORNER) corner[j] = 1;
  }
  let len = 0;
  for (let i = 1; i < m; i++) len += hyp(x[i] - x[i - 1], y[i] - y[i - 1]);
  if (closed) len += hyp(x[0] - x[m - 1], y[0] - y[m - 1]);
  return { x, y, corner, len, closed };
}

export function parsePath(d) {
  const r = reader(String(d || '')), tracks = [];
  let pts = null, joints = [], cx = 0, cy = 0, sx = 0, sy = 0, cmd = null, lc = null, lq = null;
  const flush = (closed) => {
    if (pts && pts.length > 1) {
      if (closed) { pts.push([sx, sy]); joints.push(pts.length - 1); }
      const t = toTrack(pts, joints, closed);
      if (t.len > 0.5) tracks.push(t);
    }
    pts = null; joints = [];
  };
  const add = (list) => {
    if (!pts) { pts = [[cx, cy]]; joints = []; }
    for (const p of list) pts.push(p);
    joints.push(pts.length - 1);
    [cx, cy] = pts[pts.length - 1];
  };
  let guard = 0;
  while (!r.end() && guard++ < 5000) {
    const c = r.cmd();
    if (c) cmd = c;
    if (!cmd) break;
    const rel = cmd === cmd.toLowerCase(), C = cmd.toUpperCase();
    const ox = rel ? cx : 0, oy = rel ? cy : 0;
    if (C === 'Z') { flush(true); cx = sx; cy = sy; cmd = null; lc = lq = null; continue; }
    const need = { M: 2, L: 2, H: 1, V: 1, C: 6, S: 4, Q: 4, T: 2, A: 7 }[C];
    if (!need) break;
    const a = [];
    for (let k = 0; k < need; k++) {
      const v = C === 'A' && (k === 3 || k === 4) ? r.flag() : r.num();
      if (v === null) return flush(false), tracks;
      a.push(v);
    }
    let nc = null, nq = null;
    if (C === 'M') { flush(false); cx = sx = ox + a[0]; cy = sy = oy + a[1]; pts = [[cx, cy]]; cmd = rel ? 'l' : 'L'; }
    else if (C === 'L') add([[ox + a[0], oy + a[1]]]);
    else if (C === 'H') add([[ox + a[0], cy]]);
    else if (C === 'V') add([[cx, oy + a[0]]]);
    else if (C === 'C') { nc = [ox + a[2], oy + a[3]]; add(bezier([[cx, cy], [ox + a[0], oy + a[1]], nc, [ox + a[4], oy + a[5]]])); }
    else if (C === 'S') { const p = lc ? [2 * cx - lc[0], 2 * cy - lc[1]] : [cx, cy]; nc = [ox + a[0], oy + a[1]]; add(bezier([[cx, cy], p, nc, [ox + a[2], oy + a[3]]])); }
    else if (C === 'Q') { nq = [ox + a[0], oy + a[1]]; add(bezier([[cx, cy], nq, [ox + a[2], oy + a[3]]])); }
    else if (C === 'T') { nq = lq ? [2 * cx - lq[0], 2 * cy - lq[1]] : [cx, cy]; add(bezier([[cx, cy], nq, [ox + a[0], oy + a[1]]])); }
    else if (C === 'A') add(arcPoints(cx, cy, a[0], a[1], a[2], a[3], a[4], ox + a[5], oy + a[6]));
    lc = nc; lq = nq;
  }
  flush(false);
  return tracks;
}

// 通過点をなめらかにつなぐ(centripetal Catmull-Rom)
export function smoothTrack(points, closed) {
  const p = points.map((q) => [num(q[0]), num(q[1])]).filter((q, i, a) => !i || hyp(q[0] - a[i - 1][0], q[1] - a[i - 1][1]) > 0.05);
  if (closed && p.length > 2 && hyp(p[0][0] - p[p.length - 1][0], p[0][1] - p[p.length - 1][1]) < 0.05) p.pop();
  if (p.length < 2) return [];
  if (p.length === 2) closed = false;
  const n = p.length, segs = closed ? n : n - 1;
  const at = (i) => (closed ? p[(i + n) % n] : i < 0 ? [2 * p[0][0] - p[1][0], 2 * p[0][1] - p[1][1]] : i >= n ? [2 * p[n - 1][0] - p[n - 2][0], 2 * p[n - 1][1] - p[n - 2][1]] : p[i]);
  const out = [p[0]];
  for (let i = 0; i < segs; i++) {
    const a = at(i - 1), b = at(i), c = at(i + 1), d = at(i + 2);
    const t1 = Math.sqrt(hyp(b[0] - a[0], b[1] - a[1])) || 1e-3, t2 = Math.sqrt(hyp(c[0] - b[0], c[1] - b[1])) || 1e-3, t3 = Math.sqrt(hyp(d[0] - c[0], d[1] - c[1])) || 1e-3;
    const m = [0, 1].map((k) => (c[k] - b[k]) + t2 * ((b[k] - a[k]) / t1 - (c[k] - a[k]) / (t1 + t2)));
    const q = [0, 1].map((k) => (c[k] - b[k]) + t2 * ((d[k] - c[k]) / t3 - (d[k] - b[k]) / (t2 + t3)));
    out.push(...bezier([b, [b[0] + m[0] / 3, b[1] + m[1] / 3], [c[0] - q[0] / 3, c[1] - q[1] / 3], c]));
  }
  const t = toTrack(out, [], closed);
  return t.len > 0.5 ? [t] : [];
}

const tracksOf = (part) => (Array.isArray(part.pts) ? smoothTrack(part.pts.filter(Array.isArray), !!part.closed) : parsePath(part.d));

/* ---------- 図案全体の拡大・縮小 ---------- */

// パスの数字を書きかえる。m = {s:倍率, x:(x)=>新しいx, y:(y)=>新しいy}
function movePath(d, m) {
  const r = reader(String(d || '')), out = [], f = (v) => String(Math.round(v * 100) / 100);
  let cmd = null, first = true, guard = 0;
  while (!r.end() && guard++ < 5000) {
    const c = r.cmd();
    if (c) cmd = c;
    if (!cmd) break;
    const C = cmd.toUpperCase(), abs = cmd === C || (first && C === 'M'), X = (v) => f(abs ? m.x(v) : v * m.s), Y = (v) => f(abs ? m.y(v) : v * m.s);
    if (C === 'Z') { out.push('Z'); cmd = null; continue; }
    const need = { M: 2, L: 2, H: 1, V: 1, C: 6, S: 4, Q: 4, T: 2, A: 7 }[C], a = [];
    if (!need) break;
    for (let k = 0; k < need; k++) { const v = C === 'A' && (k === 3 || k === 4) ? r.flag() : r.num(); if (v === null) return out.join(''); a.push(v); }
    const t = C === 'H' ? [X(a[0])] : C === 'V' ? [Y(a[0])] : C === 'A' ? [f(a[0] * m.s), f(a[1] * m.s), f(a[2]), a[3], a[4], X(a[5]), Y(a[6])] : a.map((v, k) => (k % 2 ? Y(v) : X(v)));
    out.push(cmd + t.join(' '));
    if (C === 'M') cmd = cmd === 'M' ? 'L' : 'l';
    first = false;
  }
  return out.join('');
}

/** 部品をまるごと拡大・縮小・移動する。(cx,cy) を (cx+dx, cy+dy) へ移し、そこを中心に s 倍。bore は穴の径の倍率 */
export function scaleParts(parts, { s = 1, cx = 100, cy = 130, dx = 0, dy = 0, bore = 1 }) {
  const m = { s, x: (v) => cx + dx + (num(v) - cx) * s, y: (v) => cy + dy + (num(v) - cy) * s }, r2 = (v) => Math.round(v * 100) / 100;
  const pt = (p) => (Array.isArray(p) ? [r2(m.x(p[0])), r2(m.y(p[1])), ...p.slice(2)] : p), mm = (v) => (bore === 1 ? v : snap(clamp(num(v, 6), 2, 15) * bore));
  return (Array.isArray(parts) ? parts : []).filter((p) => p && typeof p === 'object').map((p) => {
    const q = { ...p };
    if (p.mm !== undefined) q.mm = Array.isArray(p.mm) ? p.mm.map(mm) : mm(p.mm);
    if (Array.isArray(p.pts)) q.pts = p.pts.map(pt); else if (p.d !== undefined) q.d = movePath(p.d, m);
    for (const k of ['r', 'rx', 'ry']) if (p[k] !== undefined) q[k] = r2(num(p[k]) * s);
    for (const k of ['cx', 'x']) if (p[k] !== undefined) q[k] = r2(m.x(p[k]));
    for (const k of ['cy', 'y']) if (p[k] !== undefined) q[k] = r2(m.y(p[k]));
    if (p.n !== undefined && p.k === 'ring' && s < 1) q.n = Math.max(1, Math.round(num(p.n) * Math.min(1, s * 1.15)));
    if (Array.isArray(p.box)) q.box = p.box.map((v, i) => r2(i % 2 ? m.y(v) : m.x(v)));
    if (Array.isArray(p.at)) q.at = (Array.isArray(p.at[0]) ? p.at : [p.at]).map((h) => (Array.isArray(h) ? [r2(m.x(h[0])), r2(m.y(h[1])), mm(h[2] ?? (Array.isArray(p.mm) ? p.mm[0] : p.mm))] : h));
    if (p.spin && typeof p.spin === 'object') q.spin = { ...p.spin, cx: r2(m.x(p.spin.cx)), cy: r2(m.y(p.spin.cy)) };
    if (p.flip !== undefined && p.flip !== null && p.flip !== false && Number.isFinite(+p.flip)) q.flip = r2(m.x(p.flip));
    return q;
  });
}

/* ---------- 対称の写し ---------- */

// 部品を回転(spin)・左右反転(flip)でくり返すときの変換の一覧。先頭は「そのまま」
function transforms(part) {
  const list = [];
  const s = part.spin && typeof part.spin === 'object' ? part.spin : null;
  const n = s ? clamp(Math.round(num(s.n, 1)), 1, 36) : 1;
  const cx = s ? num(s.cx) : 0, cy = s ? num(s.cy) : 0;
  const flip = part.flip !== undefined && part.flip !== null && part.flip !== false && Number.isFinite(+part.flip) ? +part.flip : null;
  for (const mir of flip === null ? [0] : [0, 1]) {
    for (let i = 0; i < n; i++) {
      const c = Math.cos((2 * Math.PI * i) / n), k = Math.sin((2 * Math.PI * i) / n);
      const f = (x, y) => {
        let X = cx + (x - cx) * c - (y - cy) * k, Y = cy + (x - cx) * k + (y - cy) * c;
        if (mir) X = 2 * flip - X;
        return [X, Y];
      };
      const g = (x, y) => { // 逆変換
        if (mir) x = 2 * flip - x;
        return [cx + (x - cx) * c + (y - cy) * k, cy - (x - cx) * k + (y - cy) * c];
      };
      list.push({ f, g, id: !mir && !i });
    }
  }
  return list;
}

/* ---------- 穴の台帳 ---------- */

const CELL = 16;
class Bucket {
  constructor(min, any) { this.m = new Map(); this.min = min; this.any = any; }
  add(h) {
    const k = Math.floor(h.x / CELL) * 4096 + Math.floor(h.y / CELL);
    const a = this.m.get(k);
    if (a) a.push(h); else this.m.set(k, [h]);
  }
  // (x,y) に直径 d の穴を置いたとき、ふち同士の間隔が gap 未満になる相手がいるか
  hits(x, y, d, gap) {
    const span = Math.ceil((d / 2 + 8.5 + gap) / CELL), cx = Math.floor(x / CELL), cy = Math.floor(y / CELL);
    for (let i = cx - span; i <= cx + span; i++) for (let j = cy - span; j <= cy + span; j++) {
      const a = this.m.get(i * 4096 + j);
      if (a) for (const h of a) { const u = h.x - x, v = h.y - y, need = (h.d + d) / 2 + Math.max(gap, apart(u, d, h.d, this.min, this.any)) - 1e-6; if (u * u + v * v < need * need) return true; }
    }
    return false;
  }
}

class Board {
  constructor(o) { this.o = o; this.holes = []; this.b = new Bucket(o.minGap); }
  inside(x, y, d) {
    const { W, H } = this.o, r = d / 2 + EDGE;
    return x >= r && x <= W - r && y >= r && y <= H - r;
  }
  erased(x, y) { return (this.o.erase || []).some((e) => hyp(e.x - x, e.y - y) < e.r); }
  // 対称の写しをまとめて 1 組として置く。1 つでも置けなければ全部やめる
  put(x, y, d, tf, part, gap = this.o.minGap) {
    const set = [];
    for (const t of tf) {
      const [X, Y] = t.f(x, y);
      if (set.some((h) => hyp(h.x - X, h.y - Y) < SAME)) continue;
      if (!this.inside(X, Y, d) || this.erased(X, Y) || this.b.hits(X, Y, d, gap)) return 0;
      if (set.some((h) => hyp(h.x - X, h.y - Y) < d + Math.max(gap, apart(h.x - X, d, d, this.o.minGap)) - 1e-6)) return 0;
      set.push({ x: X, y: Y, d, part });
    }
    for (const h of set) { this.holes.push(h); this.b.add(h); }
    return set.length;
  }
}

/* ---------- 線に沿って並べる ---------- */

const keyAt = (keys, t) => {
  if (keys.length === 1) return keys[0];
  const p = clamp(t, 0, 1) * (keys.length - 1), i = Math.min(keys.length - 2, Math.floor(p));
  return keys[i] + (keys[i + 1] - keys[i]) * (p - i);
};

// from から順に n 個、間隔(理想の m 倍)を保って置いてみる
function march(T, from, to, n, m) {
  const ideal = (i, j) => Math.max(idealGap((T.d[i] + T.d[j]) / 2, T.min), apart(T.x[i] - T.x[j], T.d[i], T.d[j], T.min, T.any) + 0.1);
  const at = [];
  let prev = from, i = from;
  for (let k = 0; k < n; k++) {
    while (i <= to && hyp(T.x[i] - T.x[prev], T.y[i] - T.y[prev]) < (T.d[i] + T.d[prev]) / 2 + m * ideal(i, prev)) i++;
    if (i > to) return null;
    at.push(i);
    prev = i;
  }
  const last = hyp(T.x[to] - T.x[prev], T.y[to] - T.y[prev]) - (T.d[to] + T.d[prev]) / 2;
  return { at, m: last / ideal(to, prev) };
}

// 2 つの固定点の間を、すべての間隔がそろうように埋める
function fillSpan(T, a, b, lambda) {
  let len = 0, dsum = 0;
  for (let i = a + 1; i <= b; i++) len += hyp(T.x[i] - T.x[i - 1], T.y[i] - T.y[i - 1]);
  for (let i = a; i <= b; i++) dsum += T.d[i];
  const d = dsum / (b - a + 1), ideal = Math.max(idealGap(d, T.min), apart(T.x[a] - T.x[b], d, d, T.min, T.any) + 0.1);
  lambda = Math.max(lambda, (T.min + 0.1) / ideal); // 詰めたい線でも、最小間隔より狭くはしない
  const g = lambda * ideal;
  const guess = Math.round((len - (T.d[a] + T.d[b]) / 2 - g) / (d + g));
  let best = null;
  // 曲がりの多い線では、長さから見積もった数だと間隔が足りない。入る数が見つかるまで減らしていく
  for (let n = Math.max(0, guess) + 1; n >= 0 && (!best || n >= guess - 2); n--) {
    let lo = 0, hi = Math.max(1, len / 2), got = march(T, a, b, n, 0);
    if (!got) continue;
    if (n) for (let k = 0; k < 22; k++) {
      const mid = (lo + hi) / 2, r = march(T, a, b, n, mid);
      if (r && r.m >= mid) { lo = mid; got = r; } else hi = mid;
    }
    const seq = [a, ...got.at, b];
    let near = false, m = 0;
    for (let k = 1; k < seq.length; k++) {
      const e = hyp(T.x[seq[k]] - T.x[seq[k - 1]], T.y[seq[k]] - T.y[seq[k - 1]]) - (T.d[seq[k]] + T.d[seq[k - 1]]) / 2;
      const i = seq[k], j = seq[k - 1], need = apart(T.x[i] - T.x[j], T.d[i], T.d[j], T.min, T.any);
      near ||= e < need - 1e-6;
      m += e / Math.max(idealGap((T.d[i] + T.d[j]) / 2, T.min), need + 0.1);
    }
    if (n && near) continue;
    m /= seq.length - 1;
    const score = Math.abs(Math.log(Math.max(m, 0.05) / lambda));
    if (!best || score < best.score) best = { at: got.at, score };
  }
  return best ? best.at : [];
}

function placeLine(board, track, part, index, lambda) {
  const { minGap } = board.o, tf = part._tf, n = track.x.length;
  const d = new Float64Array(n);
  for (let i = 0; i < n; i++) d[i] = snap(keyAt(part._mm, n > 1 ? i / (track.closed ? n : n - 1) : 0));
  // すでにある穴(写しの分も含む)に近すぎる区間を調べる
  const any = !!part.spin; // 回して写す線は、写した先で縦になることがある
  let near = board.b;
  if (tf.length > 1) {
    near = new Bucket(minGap, any);
    const seen = new Set();
    for (const h of board.holes) for (const t of tf) {
      const [x, y] = t.g(h.x, h.y), k = Math.round(x * 4) + ',' + Math.round(y * 4);
      if (!seen.has(k)) { seen.add(k); near.add({ x, y, d: h.d }); }
    }
  }
  const lam = lambda * part._gap;
  const free = new Uint8Array(n);
  for (let i = 0; i < n; i++) {
    const x = track.x[i], y = track.y[i], join = Math.max(minGap, 0.85 * lam * idealGap(d[i], minGap));
    let ok = !near.hits(x, y, d[i], join);
    for (const t of tf) {
      if (!ok) break;
      const [X, Y] = t.f(x, y), e = hyp(X - x, Y - y);
      ok = board.inside(X, Y, d[i]) && !board.erased(X, Y) && (t.id || e < SAME || e >= d[i] + apart(X - x, d[i], d[i], minGap));
    }
    free[i] = ok ? 1 : 0;
  }
  // 置ける区間に分ける。輪になった線は、切れ目か角から数え始める
  let start = 0, loop = false;
  if (track.closed) {
    const cut = free.indexOf(0);
    if (cut >= 0) start = cut;
    else {
      loop = true;
      const c = track.corner.indexOf(1), a = (track.anchor || []).findIndex((v) => v);
      start = c >= 0 ? c : Math.max(0, a);
    }
  }
  const total = track.closed && loop ? n + 1 : n;
  let run = [];
  const runs = [];
  for (let k = 0; k < total; k++) {
    const i = (start + k) % n;
    if (free[i]) run.push(i);
    if (!free[i] || k === total - 1) { if (run.length) runs.push(run); run = []; }
  }
  const made = [];
  for (const idx of runs) {
    const T = { x: idx.map((i) => track.x[i]), y: idx.map((i) => track.y[i]), d: idx.map((i) => d[i]), min: minGap, any };
    const last = idx.length - 1;
    const isEnd = (k) => !track.closed && (idx[k] === 0 || idx[k] === n - 1);
    // 必ず穴を置く場所：端・角・ほかの線との交点
    let fix = [];
    for (let k = 0; k <= last; k++) {
      const i = idx[k], w = isEnd(k) || track.corner[i] ? 3 : track.anchor && track.anchor[i] ? 2 : 0;
      if (w || k === 0 || k === last) fix.push({ k, w: w || (loop ? 3 : 1) });
    }
    for (let q = 1; q < fix.length;) {
      const a = fix[q - 1], b = fix[q];
      const e = hyp(T.x[a.k] - T.x[b.k], T.y[a.k] - T.y[b.k]) - (T.d[a.k] + T.d[b.k]) / 2;
      let len = 0;
      for (let k = a.k + 1; k <= b.k && len < 60; k++) len += hyp(T.x[k] - T.x[k - 1], T.y[k] - T.y[k - 1]);
      if (e >= apart(T.x[a.k] - T.x[b.k], T.d[a.k], T.d[b.k], minGap, any) - 1e-6 || len > (T.d[a.k] + T.d[b.k]) / 2 + minGap + 6) { q++; continue; }
      if (fix.length === 2) { fix = [a.w > b.w ? a : b.w > a.w ? b : { k: Math.round((a.k + b.k) / 2), w: 1 }]; break; }
      if (b.w > a.w || (b.w === a.w && q === fix.length - 1 && q > 1)) { fix.splice(q - 1, 1); if (q > 1) q--; } else fix.splice(q, 1);
    }
    const seq = [];
    for (let q = 0; q < fix.length; q++) {
      if (q) seq.push(...fillSpan(T, fix[q - 1].k, fix[q].k, lam).map((k) => ({ k, w: 0 })));
      if (!(loop && q === fix.length - 1 && q > 0)) seq.push(fix[q]);
    }
    for (const s of seq) made.push({ x: T.x[s.k], y: T.y[s.k], d: T.d[s.k], w: s.w });
  }
  // 角と端を先に確保し、残りを順に置く(自分の写しとぶつかる分は自然に間引かれる)
  let count = 0;
  for (const pass of [1, 0]) for (const h of made) if ((h.w > 1) === !!pass) count += board.put(h.x, h.y, h.d, tf, index);
  return count;
}

/* ---------- 輪・面・散らし・単独の穴 ---------- */

function placeRing(board, part, index, lambda) {
  const cx = num(part.cx), cy = num(part.cy), rx = Math.abs(num(part.rx, num(part.r))), ry = Math.abs(num(part.ry, num(part.r, rx)));
  const cyc = part._mm, start = (num(part.start, -90) * Math.PI) / 180, rot = (num(part.rot) * Math.PI) / 180;
  if (rx < 0.5) return board.put(cx, cy, cyc[0], part._tf, index);
  const N = 720, arc = [0];
  const pt = (t) => { const a = rx * Math.cos(t), b = ry * Math.sin(t); return [cx + a * Math.cos(rot) - b * Math.sin(rot), cy + a * Math.sin(rot) + b * Math.cos(rot)]; };
  for (let i = 1; i <= N; i++) { const p = pt(start + (2 * Math.PI * (i - 1)) / N), q = pt(start + (2 * Math.PI * i) / N); arc.push(arc[i - 1] + hyp(q[0] - p[0], q[1] - p[1])); }
  const len = arc[N], avg = cyc.reduce((a, b) => a + b, 0) / cyc.length, big = Math.max(...cyc), min = apart(0, Math.min(...cyc), Math.min(...cyc), board.o.minGap);
  const most = Math.floor(len / (cyc.length > 1 ? avg + min + 0.2 : big + min + 0.2));
  let n = part.n ? Math.round(num(part.n) / Math.max(1, lambda * 0.8)) : Math.round(len / (avg + lambda * part._gap * idealGap(avg, min)));
  n = clamp(n, 1, Math.max(1, most));
  if (cyc.length > 1 && n >= cyc.length) n -= n % cyc.length;
  let count = 0;
  for (let i = 0; i < n; i++) {
    const s = (len * i) / n;
    let lo = 0, hi = N;
    while (hi - lo > 1) { const m = (lo + hi) >> 1; if (arc[m] <= s) lo = m; else hi = m; }
    const t = lo + (s - arc[lo]) / Math.max(1e-9, arc[lo + 1] - arc[lo]);
    const [x, y] = pt(start + (2 * Math.PI * t) / N);
    count += board.put(x, y, cyc[i % cyc.length], part._tf, index);
  }
  return count;
}

// 面の判定に使う、1mm きざみの粗い輪郭
const coarse = (tracks) => tracks.map((t) => { const x = [], y = []; for (let i = 0; i < t.x.length; i += 4) { x.push(t.x[i]); y.push(t.y[i]); } return { x, y }; });
function inPoly(tracks, x, y) {
  let c = false;
  for (const t of tracks) for (let i = 0, j = t.x.length - 1; i < t.x.length; j = i++) {
    if (t.y[i] > y !== t.y[j] > y && x < ((t.x[j] - t.x[i]) * (y - t.y[i])) / (t.y[j] - t.y[i]) + t.x[i]) c = !c;
  }
  return c;
}
function toEdge(tracks, x, y) {
  let m = Infinity;
  for (const t of tracks) for (let i = 0; i < t.x.length; i++) { const u = t.x[i] - x, v = t.y[i] - y; m = Math.min(m, u * u + v * v); }
  return Math.sqrt(m);
}
const boxOf = (tracks) => {
  let a = Infinity, b = Infinity, c = -Infinity, d = -Infinity;
  for (const t of tracks) for (let i = 0; i < t.x.length; i++) { a = Math.min(a, t.x[i]); c = Math.max(c, t.x[i]); b = Math.min(b, t.y[i]); d = Math.max(d, t.y[i]); }
  return [a, b, c, d];
};

function placeFill(board, part, index, lambda) {
  const tracks = part._poly;
  if (!tracks.length) return 0;
  const [x0, y0, x1, y1] = boxOf(tracks), cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
  const mm = part._mm, big = Math.max(...mm), avg = mm.reduce((a, b) => a + b, 0) / mm.length;
  const pitch = Math.max(big + (part.angle ? apart(0, big, big, board.o.minGap) : board.o.minGap), avg + lambda * part._gap * idealGap(avg, board.o.minGap));
  const ang = (num(part.angle) * Math.PI) / 180, c = Math.cos(ang), s = Math.sin(ang), row = (pitch * Math.sqrt(3)) / 2;
  const reach = Math.ceil(hyp(x1 - x0, y1 - y0) / row / 2) + 2;
  // 大きさの変化の向き：out=中心→ふち、down=上→下、right=左→右
  let far = 0;
  for (const t of tracks) for (let i = 0; i < t.x.length; i++) far = Math.max(far, hyp(t.x[i] - cx, t.y[i] - cy));
  const size = (x, y) => snap(keyAt(mm, part.dir === 'down' ? (y - y0) / (y1 - y0 || 1) : part.dir === 'right' ? (x - x0) / (x1 - x0 || 1) : hyp(x - cx, y - cy) / (far || 1)));
  let best = [];
  for (const [ox, oy] of [[0, 0], [0.5, 0], [0, 0.5], [0.5, 0.5]]) {
    const list = [];
    for (let j = -reach; j <= reach; j++) for (let i = -reach; i <= reach; i++) {
      const u = (i + ox + (j & 1 ? 0.5 : 0)) * pitch, v = (j + oy) * row, x = cx + u * c - v * s, y = cy + u * s + v * c;
      if (x < x0 || x > x1 || y < y0 || y > y1 || !inPoly(tracks, x, y)) continue;
      const d = size(x, y);
      if (toEdge(tracks, x, y) < d * 0.45 || !board.inside(x, y, d) || board.b.hits(x, y, d, board.o.minGap)) continue;
      list.push([x, y, d, hyp(x - cx, y - cy)]);
    }
    if (list.length > best.length) best = list;
  }
  best.sort((a, b) => a[3] - b[3]);
  let count = 0;
  for (const [x, y, d] of best) count += board.put(x, y, d, part._tf, index);
  return count;
}

function rng(seed) { return () => { seed = (seed + 0x6d2b79f5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }

function placeScatter(board, part, index, lambda) {
  const box = Array.isArray(part.box) && part.box.length === 4 ? part.box.map((v) => num(v)) : null;
  const tracks = part._poly, area = tracks.length ? boxOf(tracks) : box || [0, 0, board.o.W, board.o.H];
  const rnd = rng((index + 1) * 7919 + Math.round(num(part.seed) * 101)), want = clamp(Math.round(num(part.n, 10) / Math.max(1, lambda * 0.8)), 0, 180);
  const clear = Math.max(board.o.minGap, num(part.clear, 7)), mine = [];
  let count = 0;
  for (let k = 0; k < want; k++) {
    const d = part._mm[k % part._mm.length];
    let best = null;
    for (let t = 0; t < 60; t++) {
      const x = area[0] + rnd() * (area[2] - area[0]), y = area[1] + rnd() * (area[3] - area[1]);
      if ((tracks.length && !inPoly(tracks, x, y)) || !board.inside(x, y, d) || board.b.hits(x, y, d, clear)) continue;
      let near = 1e3;
      for (const h of mine) near = Math.min(near, hyp(h[0] - x, h[1] - y));
      if (!best || near > best[2]) best = [x, y, near];
    }
    if (!best) continue;
    const got = board.put(best[0], best[1], d, part._tf, index, clear);
    if (got) { mine.push(best); count += got; }
  }
  return count;
}

const pointsOf = (part) => (Array.isArray(part.at) ? (Array.isArray(part.at[0]) ? part.at : [part.at]) : [[part.x, part.y]]);
/**
 * 点で書いた文字などを、「画」(まっすぐか、ゆるく曲がる点の列)に分ける。
 * 返すのは [{pts:[[x,y,d]…], join}]。join = 始まりがほかの画につながっていて、最初の点はそちらの画が持っている
 */
export function strokesOf(points) {
  const P = points.filter(Array.isArray), n = P.length, far = (a, b) => hyp(a[0] - b[0], a[1] - b[1]);
  if (n < 4) return P.map((p) => ({ pts: [p] }));
  const near = P.map((p, i) => Math.min(...P.map((q, j) => (i === j ? Infinity : far(p, q))))).sort((a, b) => a - b), step = near[n >> 1] * 1.6;
  const turn = (a, b, c) => { const u = Math.atan2(b[1] - a[1], b[0] - a[0]), v = Math.atan2(c[1] - b[1], c[0] - b[0]); return Math.abs(Math.atan2(Math.sin(v - u), Math.cos(v - u))); };
  const out = [];
  let run = [P[0]];
  for (let i = 1; i <= n; i++) {
    const p = P[i], a = run.at(-1), b = run.at(-2);
    if (p && far(a, p) <= step && Math.abs((a[2] ?? 6) - (p[2] ?? 6)) <= 2 && (!b || turn(b, a, p) < 0.6)) { run.push(p); continue; }
    out.push({ pts: run }); run = [p];
  }
  // 画の始まりが、ほかの画の点から続いているなら、そこからの間隔もそろえる
  for (const s of out) {
    const [a, b] = s.pts;
    let best = null;
    for (const o of out) if (o !== s) for (const q of o.pts) { const e = far(q, a); if (e <= step && (!best || e < best.e) && (!b || turn(q, a, b) < 0.6)) best = { e, q }; }
    if (best && b) { s.from = best.q; s.join = true; }
  }
  for (const s of out) if (s.join) s.pts = [s.from, ...s.pts];
  return out;
}
// 点の並びを、画の両端を残したまま、間隔を lambda 倍に広げて置き直す
function thinned(part, lambda, min) {
  part._strokes ||= strokesOf(pointsOf(part));
  const out = [];
  part._strokes.forEach(({ pts, join }, i) => {
    const k = pts.length - 1;
    if (k < 1) { out.push(pts[0]); return; }
    const at = [0], big = Math.max(...pts.map((p) => snap(num(p[2], part._mm[0]))));
    for (let j = 1; j <= k; j++) at.push(at[j - 1] + hyp(pts[j][0] - pts[j - 1][0], pts[j][1] - pts[j - 1][1]));
    const need = (a, b) => { const u = snap(num(a[2], part._mm[0])), v = snap(num(b[2], part._mm[0])); return (u + v) / 2 + apart(a[0] - b[0], u, v, min) - 0.03; };
    const fits = pts.every((p, j) => !j || at[j] - at[j - 1] >= need(pts[j - 1], p)) ? k : Math.floor(at[k] / (big + apart(pts[0][0] - pts[k][0], big, big, min)) + 0.02); // 最小間隔を守って入る数
    const want = lambda > 1 ? Math.round(k / (lambda * (0.9 + 0.2 * ((i * 0.618) % 1)))) : k; // 同じ長さの画がいっせいに減らないよう、少しずつずらす
    const m = clamp(Math.min(want, fits), 1, k);
    if (m === k) { out.push(...(join ? pts.slice(1) : pts)); return; }
    for (let j = join ? 1 : 0; j <= m; j++) {
      const s = (at[k] * j) / m;
      let q = 1;
      while (q < k && at[q] < s) q++;
      const t = clamp((s - at[q - 1]) / Math.max(1e-9, at[q] - at[q - 1]), 0, 1), a = pts[q - 1], b = pts[q];
      out.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, (t < 0.5 ? a : b)[2]]);
    }
  });
  return out;
}
function placeHoles(board, part, index, take = Infinity, lambda = 0) {
  let count = 0;
  for (const p of (lambda ? thinned(part, lambda, board.o.minGap) : pointsOf(part)).slice(0, take)) {
    if (!Array.isArray(p)) continue;
    let k = DRILLS.indexOf(snap(num(p[2], part._mm[0])));
    const low = Math.min(num(part.min, 2), DRILLS[k]); // 「大きい穴」で作る図案では、入らなくても min より小さくはしない
    // ぶつかるときは、ひとまわり小さいドリルで試す
    for (; k >= 0 && DRILLS[k] >= low; k--) { const got = board.put(num(p[0]), num(p[1]), DRILLS[k], part._tf, index); if (got) { count += got; break; } if (part.fixed) break; }
  }
  return count;
}

/* ---------- まとめ ---------- */

function prepare(parts) {
  const list = (Array.isArray(parts) ? parts : []).filter((p) => p && typeof p === 'object').map((p) => {
    const mm = (Array.isArray(p.mm) ? p.mm : [p.mm]).map(Number).filter((v) => v > 0).map((v) => clamp(v, 2, 15));
    const k = p.k || (p.at ? 'hole' : p.r || p.rx ? 'ring' : 'line');
    const q = { ...p, k, _tf: transforms(p), _gap: clamp(num(p.gap, 1), 0.7, 2.5) };
    q._mm = mm.length ? mm : [6];
    if (k !== 'line') q._mm = q._mm.map(snap);
    q._tracks = k === 'line' || k === 'fill' || k === 'scatter' ? tracksOf(p).slice(0, 40) : [];
    q._poly = k === 'line' ? [] : coarse(q._tracks);
    return q;
  });
  // 線同士が交わる・突き当たるところに目印をつけ、そこに必ず穴が来るようにする
  const lines = [];
  for (const p of list) if (p.k === 'line') for (const t of p._tracks) {
    t.anchor = new Uint8Array(t.x.length);
    const every = Math.max(1, Math.round(1.25 / STEP)), at = [];
    for (let i = 0; i < t.x.length; i += every) at.push(i);
    if (!t.closed && at[at.length - 1] !== t.x.length - 1) at.push(t.x.length - 1);
    lines.push({ p, t, at });
  }
  const boxes = (x, y, n) => { // 折れ線を 16 区間ずつに区切った箱
    const out = [];
    for (let i = 0; i < n - 1; i += 16) {
      const o = { i, j: Math.min(n - 1, i + 16), a: Infinity, b: Infinity, c: -Infinity, d: -Infinity };
      for (let k = o.i; k <= o.j; k++) { o.a = Math.min(o.a, x[k]); o.c = Math.max(o.c, x[k]); o.b = Math.min(o.b, y[k]); o.d = Math.max(o.d, y[k]); }
      out.push(o);
    }
    return out;
  };
  for (const L of lines) {
    const { t, at } = L;
    L.x = at.map((k) => t.x[k]); L.y = at.map((k) => t.y[k]);
    if (t.closed) { L.x.push(L.x[0]); L.y.push(L.y[0]); }
    L.box = boxes(L.x, L.y, L.x.length);
  }
  // A の線上で、折れ線 (bx,by) と交わる点と、その端が触れる点に目印をつける
  const cross = (A, bx, by, bb, ends) => {
    const { t, at, x, y } = A, n = t.x.length;
    for (const p of A.box) for (const q of bb) {
      if (p.a > q.c || p.c < q.a || p.b > q.d || p.d < q.b) continue;
      for (let i = p.i; i < p.j; i++) for (let j = q.i; j < q.j; j++) {
        const dx = x[i + 1] - x[i], dy = y[i + 1] - y[i], ex = bx[j + 1] - bx[j], ey = by[j + 1] - by[j], den = dx * ey - dy * ex;
        if (!den) continue;
        const ox = bx[j] - x[i], oy = by[j] - y[i], u = (ox * ey - oy * ex) / den, v = (ox * dy - oy * dx) / den;
        if (u < 0 || u >= 1 || v < 0 || v >= 1 || Math.abs(den) < 0.3 * hyp(dx, dy) * hyp(ex, ey)) continue; // ほぼ平行なら交点とみなさない
        const a = at[i], b = at[(i + 1) % at.length];
        t.anchor[Math.round(a + u * ((b - a + n) % n)) % n] = 1;
      }
    }
    for (const [ex, ey] of ends) {
      let near = 3.2 * 3.2, k = -1;
      for (const p of A.box) {
        if (ex < p.a - 3.2 || ex > p.c + 3.2 || ey < p.b - 3.2 || ey > p.d + 3.2) continue;
        for (let i = at[p.i], e = p.j < at.length ? at[p.j] : n - 1; i <= e; i++) { const u = t.x[i] - ex, v = t.y[i] - ey, g = u * u + v * v; if (g < near) { near = g; k = i; } }
      }
      if (k >= 0) t.anchor[k] = 1;
    }
  };
  for (let i = 0; i < lines.length; i++) for (let j = i; j < lines.length; j++) {
    const A = lines[i], B = lines[j], m = B.x.length;
    for (const t of B.p._tf) {
      if (j === i && t.id) continue;
      if (t.id) { cross(A, B.x, B.y, B.box, B.t.closed ? [] : [[B.x[0], B.y[0]], [B.x[m - 1], B.y[m - 1]]]); continue; }
      const X = new Array(m), Y = new Array(m);
      for (let k = 0; k < m; k++) [X[k], Y[k]] = t.f(B.x[k], B.y[k]);
      cross(A, X, Y, boxes(X, Y, m), B.t.closed || j === i ? [] : [[X[0], Y[0]], [X[m - 1], Y[m - 1]]]);
    }
  }
  return list;
}

// はじめの upto 個の部品を、間隔 lambda 倍で並べる。extra は、そのあとに足す部品 {i, lam, take(点の数)}
function run(list, opt, lambda, upto, extra = []) {
  const board = new Board(opt), used = [];
  for (const h of opt.fixed || []) { // 手で置いた穴。縮小などで近づきすぎたら、小さい径にするか省く
    if (board.holes.length >= opt.cap) break;
    for (let k = DRILLS.indexOf(snap(h.d)); k >= 0; k--) {
      const g = { x: h.x, y: h.y, d: DRILLS[k], part: -1 }, r = g.d / 2;
      if (!(g.x >= r && g.y >= r && g.x <= opt.W - r && g.y <= opt.H - r) || board.b.hits(g.x, g.y, g.d, opt.minGap)) continue;
      board.holes.push(g); board.b.add(g);
      break;
    }
  }
  const place = (i, lam, take) => {
    const p = list[i];
    let n = 0;
    if (p.k === 'line') for (const t of p._tracks) n += placeLine(board, t, p, i, lam);
    else if (p.k === 'ring') n = placeRing(board, p, i, lam);
    else if (p.k === 'fill') n = placeFill(board, p, i, lam);
    else if (p.k === 'scatter') n = placeScatter(board, p, i, lam);
    else if (p.k === 'hole') n = placeHoles(board, p, i, take, opt.whole ? lam : 0);
    return n;
  };
  for (let i = 0; i < upto; i++) used.push(place(i, lambda));
  for (const e of extra) used[e.i] = place(e.i, e.lam, e.take);
  return { holes: board.holes, used };
}

/**
 * 設計データを穴の一覧にする。
 * opt: { W, H, cap, minGap, fixed:[{x,y,d}] 手で置いた穴, erase:[{x,y,r}] 手で消した場所 }
 * 上限を超えるときは、間隔を広げるか、後ろの部品(脇役)を省く。
 * 広げすぎると線が途切れて見えるので、「広げ具合」と「省く数」の釣り合いがいちばんよいところを選ぶ。
 * opt.whole なら、部品は省かず、全体の間隔を広げて数を減らす。両端だけにしても入らないときだけ、ふつうの選び方に戻る。
 * 大きな部品がひとつ入らないために、その後ろまで全部消えて寂しくなるときは、残りを大事な順に、入るだけ足す。
 */
export function layout(parts, opt) {
  const o = { minGap: MIN_GAP, cap: 180, ...opt };
  const list = prepare(parts), all = list.length;
  if (o.whole) {
    const done = (r, lam) => ({ holes: r.holes.map((h) => ({ x: Math.round(h.x * 100) / 100, y: Math.round(h.y * 100) / 100, d: h.d, part: h.part })), spread: lam, dropped: 0, used: r.used });
    let r = run(list, o, 1, all), lo = 1, hi = WIDEST;
    if (r.holes.length <= o.cap) return done(r, 1);
    r = run(list, o, hi, all);
    const kept = (q) => q.holes.length <= o.cap && q.used.every((n) => n > 0);
    if (kept(r)) {
      for (let k = 0; k < 10; k++) { const mid = Math.sqrt(lo * hi), q = run(list, o, mid, all); if (kept(q)) { hi = mid; if (q.holes.length >= r.holes.length) r = q; } else lo = mid; }
      return done(r, hi);
    }
  }
  const lonely = (n) => Math.max(0, 0.7 - n / o.cap); // 上限の 7 割に、どれだけ足りないか
  let best = null;
  for (let upto = all; upto >= 1; upto--) {
    const cost = (lam, n = o.cap) => (lam - 1) * 2.4 + (all - upto) * 0.13 + (upto < all ? lonely(n) * 20 : 0);
    if (best && cost(1) >= best.cost) break;
    let r = run(list, o, 1, upto), lam = 1;
    if (r.holes.length > o.cap) {
      let lo = 1, hi = upto === 1 ? 9 : best ? Math.min(2.1, 1 + (best.cost - (all - upto) * 0.13) / 2.4) : 2.1; // 最後の 1 つ(主役)は、思いきり間引いてでも残す
      r = run(list, o, hi, upto); lam = hi;
      if (r.holes.length > o.cap) { if (upto > 1 || best) continue; r.holes.length = o.cap; }
      else for (let k = 0; k < 8; k++) {
        const mid = (lo + hi) / 2, q = run(list, o, mid, upto);
        if (q.holes.length <= o.cap) { hi = mid; if (q.holes.length >= r.holes.length) { r = q; lam = mid; } } else lo = mid;
      }
    }
    const c = cost(lam, r.holes.length);
    if (!best || c < best.cost) best = { holes: r.holes, used: r.used, lam, upto, cost: c };
  }
  if (!best) best = { ...run([], o, 1, 0), lam: 1, upto: 0 };
  const extra = [], few = () => lonely(best.holes.length) > 0, gone = [];
  const whole = best.upto < all && few() ? run(list, o, 1, all).holes : []; // 省かずに並べたら、どこに来るか
  for (let i = best.upto; i < all && few(); i++) {
    const p = list[i], sets = p._tf.length, room = Math.floor((o.cap - best.holes.length) / sets), tries = [], own = whole.filter((h) => h.part === i);
    if (own.length && gone.some((g) => own.every((h) => h.x > g[0] - 9 && h.y > g[1] - 9 && h.x < g[2] + 9 && h.y < g[3] + 9))) continue; // 入らなかった輪郭の中の細部(目や模様)だけが、宙に浮かないように
    if (p.k === 'hole') { // 点の集まりは、回転や反転の形を崩さないよう、どの写しからも同じだけ点を減らす
      const n = pointsOf(p).length;
      if (room >= n || (room && sets > 1)) tries.push({ i, lam: best.lam, take: Math.min(n, room) });
    } else for (const lam of [best.lam, 1.15, 1.3, 1.5, 1.7, 1.9, 2.1, 2.35, 2.6, 3.2, 4.5, 6.5, 9]) if (lam >= best.lam && (lam < 3 || best.holes.length < o.cap * 0.35)) tries.push({ i, lam }); // 3 倍より広げるのは、ほとんど何もないときだけ
    for (const e of tries) {
      const r = run(list, o, best.lam, best.upto, [...extra, e]);
      if (r.holes.length > o.cap) continue;
      if (r.used[i]) { extra.push(e); best = { ...best, holes: r.holes, used: r.used }; }
      break;
    }
    if (own.length && extra.at(-1)?.i !== i) gone.push([Math.min(...own.map((h) => h.x)), Math.min(...own.map((h) => h.y)), Math.max(...own.map((h) => h.x)), Math.max(...own.map((h) => h.y))]);
  }
  const holes = best.holes.map((h) => ({ x: Math.round(h.x * 100) / 100, y: Math.round(h.y * 100) / 100, d: h.d, part: h.part }));
  return { holes, spread: best.lam, dropped: all - best.upto - extra.length, used: Array.from({ length: all }, (_, i) => best.used[i] || 0) };
}

// ドリル径ごとの数(大きい順)
export function tally(holes) {
  const m = new Map();
  for (const h of holes) m.set(h.d, (m.get(h.d) || 0) + 1);
  return [...m].sort((a, b) => b[0] - a[0]).map(([d, n]) => ({ d, n }));
}

// 決まりを破っている箇所を調べる。空なら合格
export function check(holes, opt) {
  const o = { minGap: MIN_GAP, cap: 180, ...opt }, bad = [];
  if (holes.length > o.cap) bad.push({ type: 'cap', n: holes.length });
  holes.forEach((h, i) => {
    if (!DRILLS.includes(h.d)) bad.push({ type: 'size', i });
    if (h.x - h.d / 2 < 0 || h.y - h.d / 2 < 0 || h.x + h.d / 2 > o.W || h.y + h.d / 2 > o.H) bad.push({ type: 'edge', i });
    for (let j = 0; j < i; j++) {
      const g = holes[j], e = hyp(g.x - h.x, g.y - h.y) - (g.d + h.d) / 2;
      if (e < apart(g.x - h.x, g.d, h.d, o.minGap) - 0.03) bad.push({ type: 'gap', i, j, gap: Math.round(e * 100) / 100 });
    }
  });
  return bad;
}

/**
 * 図案の形が、穴になっても残っているかを測る。
 * 主役(大事な順に、線の長さで全体の半分まで)の下絵のうち、そばに穴がある割合(0〜1)を返す。
 * opt.all なら、主役だけでなく全部の部品で測る。
 * 輪郭が欠けたり、間があきすぎたりすると下がる。線どうしが近くてつぶれて見えることまでは分からない。
 */
export const LEGIBLE = 0.8; // これを下回ると、何の絵か分からなくなる(実際の図案で確かめた値)
export function legible(parts, holes, opt = {}) {
  const min = opt.minGap ?? MIN_GAP, list = prepare(parts), rows = [], pitch = (d) => d + idealGap(d, min);
  const close = (x, y) => { let e = Infinity; for (const h of holes) e = Math.min(e, hyp(h.x - x, h.y - y) - 0.65 * pitch(h.d)); return e <= 0; };
  list.forEach((p, i) => {
    if (p.k === 'scatter') return;
    const n = p._tf.length, avg = p._mm.reduce((a, b) => a + b, 0) / p._mm.length;
    let len = 0, on = 0;
    const see = (x, y, w) => { for (const t of p._tf) { const [X, Y] = t.f(x, y); if (opt.erase?.some((e) => hyp(e.x - X, e.y - Y) < e.r + pitch(avg) * 0.65)) continue; len += w; if (close(X, Y)) on += w; } }; // 自分で消したところは数えない
    if (p.k === 'line') for (const t of p._tracks) for (let k = 0; k < t.x.length; k += 8) see(t.x[k], t.y[k], 8 * STEP);
    else if (p.k === 'hole') for (const q of pointsOf(p)) { if (Array.isArray(q)) see(num(q[0]), num(q[1]), 8); }
    else if (p.k === 'ring') { const rx = Math.abs(num(p.rx, num(p.r))), ry = Math.abs(num(p.ry, num(p.r, rx))), rot = (num(p.rot) * Math.PI) / 180; for (let k = 0; k < 36; k++) { const a = Math.cos((k * Math.PI) / 18) * rx, b = Math.sin((k * Math.PI) / 18) * ry; see(num(p.cx) + a * Math.cos(rot) - b * Math.sin(rot), num(p.cy) + a * Math.sin(rot) + b * Math.cos(rot), (Math.PI * (rx + ry)) / 36); } }
    else for (const t of p._poly) for (let k = 0; k < t.x.length; k += 2) { len += 2 * n; if (holes.some((h) => h.part === i)) on += 2 * n; }
    if (len) rows.push({ len, on });
  });
  const total = rows.reduce((a, r) => a + r.len, 0);
  let sum = 0, on = 0;
  for (const r of rows) { if (!opt.all && sum >= total / 2) break; sum += r.len; on += r.on; }
  return sum ? on / sum : 1;
}
