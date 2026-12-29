// 図案 1 つ分のデータと、その直し方(画面に関係しない計算だけ)
//
// 図案は「部品(parts)」から穴を並べて作る。手で直した穴は、部品とは別に fixed(置いた穴)と erase(消した場所)に覚えておき、
// 大きさや難易度を変えて並べ直しても、直したところが残るようにする。
// 配列は書きかえずに新しく作り直す。こうしておくと、元に戻すための控えが軽くてすむ。

import { CAP_KEEP, MIN_GAP, OLD_GAP, readCap, layout, scaleParts, check, legible, LEGIBLE, CAP_MIN, CAP_MAX, CAP_STEP } from './engine.js';

export const W = 200, H = 260; // 型紙の大きさ(mm)。A4 に、説明を添えて収まる
const MARGIN = 4;
const r1 = (v) => Math.round(v * 10) / 10, mid = (a, b) => (a + b) / 2, clamp = (v, a, b) => Math.min(b, Math.max(a, v));

// cap = 穴の数の上限、gap = 穴のふち同士の最小間隔(mm)、whole = 部品を省かず間隔を広げて数を減らすか、hole = 作るときに選んだ穴の大きさ(small / mixed / large)
export const makeWork = ({ level, ...o }) => ({
  title: '', idea: '', motif: '', dir: '', label: '', hole: 'mixed', gap: MIN_GAP, whole: false, size: 100, bore: 1, center: false,
  parts: [], fixed: [], erase: [], holes: [], dropped: 0, state: 'ready', note: '', undo: [], redo: [], ...o, cap: readCap({ level, ...o }),
});

/** 穴の並びの枠。{x0,y0,x1,y1,w,h} */
export function boxOf(holes) {
  if (!holes.length) return { x0: 0, y0: 0, x1: W, y1: H, w: 0, h: 0 };
  const g = (f, k, s) => f(...holes.map((o) => o[k] + (s * o.d) / 2)), x0 = g(Math.min, 'x', -1), x1 = g(Math.max, 'x', 1), y0 = g(Math.min, 'y', -1), y1 = g(Math.max, 'y', 1);
  return { x0, y0, x1, y1, w: x1 - x0, h: y1 - y0 };
}
// 100% のときの枠。部品が変わるまで使い回す
export function fullBox(w) {
  if (w.boxFor !== w.parts || w.boxGap !== w.gap) { w.box = boxOf(layout(w.parts, { W, H, cap: CAP_KEEP, minGap: w.gap }).holes); w.boxFor = w.parts; w.boxGap = w.gap; }
  return w.box;
}
/** いまの大きさでの置き方。scaleParts に渡す形 */
export function frame(w) {
  if (w.size === 100 && !w.center) return { s: 1, cx: W / 2, cy: H / 2, dx: 0, dy: 0, bore: w.bore };
  const b = fullBox(w), s = w.size / 100, cx = mid(b.x0, b.x1), cy = mid(b.y0, b.y1);
  const keep = (c, half, max) => (half * 2 > max - MARGIN * 2 ? max / 2 : clamp(c, MARGIN + half, max - MARGIN - half)); // 紙からはみ出さないように寄せる
  const tx = w.center ? W / 2 : keep(cx, (b.w / 2) * s, W), ty = keep(cy, (b.h / 2) * s, H);
  return { s, cx, cy, dx: tx - cx, dy: ty - cy, bore: w.bore };
}
const toPaper = (f, p) => ({ ...p, x: f.cx + f.dx + (p.x - f.cx) * f.s, y: f.cy + f.dy + (p.y - f.cy) * f.s });
const toDesign = (f, p) => ({ ...p, x: f.cx + (p.x - f.cx - f.dx) / f.s, y: f.cy + (p.y - f.cy - f.dy) / f.s });

/** 部品から穴を並べ直す */
export function build(w) {
  const f = frame(w), same = f.s === 1 && f.bore === 1 && !f.dx && !f.dy;
  const r = layout(same ? w.parts : scaleParts(w.parts, f), { W, H, cap: w.cap, minGap: w.gap, whole: w.whole, fixed: w.fixed.map((p) => toPaper(f, p)), erase: w.erase.map((p) => toPaper(f, p)) });
  w.holes = r.holes; w.dropped = r.dropped;
  return w;
}
const clear = (w, all) => { const f = frame(w); return w.holes.length ? legible(scaleParts(w.parts, f), w.holes, { all, minGap: w.gap, erase: w.erase.map((p) => toPaper(f, p)) }) : 1; };
/** 図案の形が、どれだけ残っているか(0〜1) */
export function health(w) {
  if (w.wellFor === w.holes && w.wellParts === w.parts) return w.well;
  w.well = clear(w);
  w.wellFor = w.holes; w.wellParts = w.parts;
  return w.well;
}
export const broken = (w) => w.holes.length > 0 && w.fine !== w.holes && health(w) < LEGIBLE;
/** 形がくずれた図案を直せる設定を、実際に並べて確かめてから返す。[{text, set}] を、変える量の少ない順に */
export function remedies(w) {
  const top = sizeRange(w)[1], out = [];
  const works = (set) => { const t = build({ ...w, ...set }); return !broken(t) && !(w.whole && t.dropped); };
  const caps = (w.whole ? [fewest(w), CAP_MAX] : [1.25, 1.5, 2, 3, 5].map((k) => Math.min(CAP_MAX, Math.ceil((w.cap * k) / 10) * 10))).filter((c, i, a) => c > w.cap && a.indexOf(c) === i);
  const cap = caps.find((c) => works({ cap: c }));
  if (cap) out.push({ text: `穴の数を${cap}穴までにする`, set: { cap } });
  const size = [0.35, 0.7, 1].map((k) => Math.floor(w.size + (top - w.size) * k)).find((v) => v >= w.size + 5 && works({ size: v }));
  if (size) out.push({ text: '図案を大きくする', set: { size } });
  if (w.bore > 0.75) { const bore = [1, 0.75].find((b) => b < w.bore && works({ bore: b })); if (bore) out.push({ text: bore === 1 ? '穴の大きさをもとに戻す' : '穴を小さめにする', set: { bore } }); }
  if (!out.length && caps.length && top >= w.size + 5 && works({ cap: CAP_MAX, size: top })) out.push({ text: `図案を大きくして、${CAP_MAX}穴までにする`, set: { cap: CAP_MAX, size: top } });
  return out;
}
/** 部品を省かず、形も読めるまま、どこまで穴を減らせるか。減らせなければ、いまの数 */
export function fewest(w) {
  const all = build({ ...w, whole: true, cap: CAP_MAX }).holes.length;
  let lo = Math.floor(CAP_MIN / CAP_STEP) - 1, hi = Math.ceil(all / CAP_STEP);
  while (hi - lo > 1) { const m = (lo + hi) >> 1, t = build({ ...w, whole: true, cap: m * CAP_STEP }); if (!t.dropped && !broken(t) && clear(t, true) >= LEGIBLE) hi = m; else lo = m; }
  return Math.max(CAP_MIN, hi * CAP_STEP);
}
/** 選べる大きさの範囲(%)。大きいほうは、紙からはみ出さないところまで */
export function sizeRange(w) {
  const b = fullBox(w), k = b.w && b.h ? Math.min((W - MARGIN * 2) / b.w, (H - MARGIN * 2) / b.h) : 1;
  return [40, Math.max(100, Math.floor(k * 100))];
}
/** 正面から一度に見える幅(mm)。左右 72 度まで。それより外は、横へ回り込んで細く見える */
export const frontWidth = (dia) => Math.round(dia * 1.25);
/** 図案の左右を、正面から見える幅に収める */
export function fitFront(w, dia) {
  const b = fullBox(w), [lo, hi] = sizeRange(w);
  w.center = true;
  w.size = clamp(Math.min(w.size, Math.floor((frontWidth(dia) / Math.max(1, b.w)) * 100)), lo, hi);
  return build(w);
}

/* ---------- 手での直し(i は穴の番号) ---------- */

// 手で置いた穴は part が -1。並べ直しのときに元の穴が戻ってこないよう、部品から出た穴は、もとの場所を erase に覚える
const forget = (w, h) => {
  const f = frame(w), p = toDesign(f, h);
  if (h.part === -1) { w.fixed = w.fixed.filter((q) => Math.hypot(q.x - p.x, q.y - p.y) > 0.3 / f.s); return; }
  w.erase = [...w.erase, { x: p.x, y: p.y, r: h.d / 2 + 1.5 }]; // r は紙の上での mm
};
const place = (w, h) => { w.fixed = [...w.fixed, toDesign(frame(w), { x: h.x, y: h.y, d: h.d })]; };
const swap = (w, i, h) => { forget(w, w.holes[i]); place(w, h); w.holes = w.holes.map((o, j) => (j === i ? h : o)); };
export const changeHole = (w, i, d) => swap(w, i, { ...w.holes[i], d, part: -1 });
export const moveHole = (w, i, x, y) => swap(w, i, { ...w.holes[i], x: r1(x), y: r1(y), part: -1 });
export const removeHole = (w, i) => { forget(w, w.holes[i]); w.holes = w.holes.filter((_, j) => j !== i); };
export const addHole = (w, x, y, d) => { const h = { x: r1(x), y: r1(y), d, part: -1 }; place(w, h); w.holes = [...w.holes, h]; };

/* ---------- 元に戻す ---------- */

const KEYS = ['title', 'idea', 'cap', 'gap', 'whole', 'size', 'bore', 'center', 'parts', 'fixed', 'erase', 'holes', 'dropped'];
const shot = (w) => Object.fromEntries(KEYS.map((k) => [k, w[k]]));
/** 変える前に呼ぶ */
export function remember(w) { w.undo = [...w.undo, shot(w)].slice(-80); w.redo = []; }
export function undo(w) { const s = w.undo.at(-1); if (!s) return false; w.redo = [...w.redo, shot(w)]; w.undo = w.undo.slice(0, -1); Object.assign(w, s); return true; }
export function redo(w) { const s = w.redo.at(-1); if (!s) return false; w.undo = [...w.undo, shot(w)]; w.redo = w.redo.slice(0, -1); Object.assign(w, s); return true; }

/** 前の版の作品を、いまの広い間隔で並べ直す */
export function widen(w) { w.gap = MIN_GAP; w.whole = true; return build(w); }
/** 棚から出した図案を使える形にする。穴の決まりに合わなければ、部品から並べ直す */
export function revive(o) {
  const w = makeWork({ ...o, gap: o.gap === MIN_GAP ? MIN_GAP : OLD_GAP }); // 間隔の記録がないものは、前の版の作品
  if (!w.holes.length || check(w.holes, { W, H, cap: w.cap, minGap: w.gap }).length) build(w);
  return w;
}
