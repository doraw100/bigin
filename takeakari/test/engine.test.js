import test from 'node:test';
import assert from 'node:assert/strict';
import { DRILLS, LEVELS, CAP_MAX, readCap, layout, check, snap, tally, parsePath, scaleParts } from '../js/engine.js';

const S = { W: 200, H: 260 };
const rng = (seed) => () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
const ok = (r, opt) => assert.deepEqual(check(r.holes, opt), []);

test('使うドリルは 8 種類、穴の数は 40・70・100 と、好きな上限', () => {
  assert.deepEqual(DRILLS, [2, 4, 6, 8, 10, 12, 14, 15]);
  assert.deepEqual(LEVELS.map((l) => l.cap), [40, 70, 100]);
  assert.deepEqual([{ cap: 85 }, { cap: 3 }, { cap: 9999 }, { cap: 'x' }, { level: 'easy' }, { level: 'normal' }, { level: 'hard' }, { level: 'toString' }, {}].map(readCap), [85, 10, CAP_MAX, 70, 60, 120, 180, 70, 70], '前の版の作品は、そのときの上限で開く');
  assert.deepEqual([0, 3, 5, 9.2, 13, 14.4, 14.6, 99].map(snap), [2, 4, 6, 10, 14, 14, 15, 15]);
});

// でたらめな部品を作る
function randomPart(r) {
  const n = (a, b) => a + r() * (b - a), pick = (a) => a[Math.floor(r() * a.length)], mm = () => (r() < 0.5 ? n(1, 18) : Array.from({ length: 1 + Math.floor(r() * 4) }, () => n(1, 18)));
  const pt = () => [n(-20, 220), n(-20, 280)], p = {};
  if (r() < 0.3) p.spin = { n: Math.floor(n(1, 14)), cx: n(60, 140), cy: n(80, 180) };
  if (r() < 0.3) p.flip = n(90, 110);
  if (r() < 0.4) p.gap = n(0.3, 3);
  switch (pick(['line', 'pts', 'ring', 'fill', 'scatter', 'hole'])) {
    case 'line': return { ...p, k: 'line', mm: mm(), d: `M${pt()} L${pt()} C${pt()} ${pt()} ${pt()} Q${pt()} ${pt()} A${n(5, 60)} ${n(5, 60)} ${n(0, 180)} ${pick([0, 1])} ${pick([0, 1])} ${pt()}${pick(['', 'Z'])}` };
    case 'pts': return { ...p, k: 'line', mm: mm(), pts: Array.from({ length: 2 + Math.floor(r() * 7) }, pt), closed: r() < 0.4 };
    case 'ring': return { ...p, k: 'ring', mm: mm(), cx: n(20, 180), cy: n(20, 240), r: n(0, 90), ...(r() < 0.3 ? { rx: n(5, 80), ry: n(5, 80), rot: n(0, 180) } : {}), ...(r() < 0.5 ? { n: Math.floor(n(1, 60)) } : {}) };
    case 'fill': return { ...p, k: 'fill', mm: mm(), pts: Array.from({ length: 3 + Math.floor(r() * 4) }, pt), dir: pick(['out', 'down', 'right']) };
    case 'scatter': return { ...p, k: 'scatter', mm: mm(), n: Math.floor(n(1, 200)), box: [n(0, 60), n(0, 60), n(120, 220), n(120, 280)], clear: n(0, 14) };
    default: return { ...p, k: 'hole', at: Array.from({ length: 1 + Math.floor(r() * 12) }, () => [...pt(), n(1, 18)]) };
  }
}

for (const part of [0, 1, 2, 3]) test(`どんな設計データでも、径・上限・間隔・範囲の決まりを守る(${part + 1}/4)`, () => {
  for (let seed = part * 65 + 1; seed <= part * 65 + 65; seed++) {
    const r = rng(seed * 7919), cap = [10, 40, 70, 100, 180, CAP_MAX][seed % 6], W = seed % 4 ? 200 : 150;
    const parts = Array.from({ length: 1 + Math.floor(r() * 9) }, () => randomPart(r));
    const out = layout(parts, { W, H: 260, cap });
    assert.deepEqual(check(out.holes, { W, H: 260, cap }), [], `seed ${seed}`);
    for (const h of out.holes) assert.ok(Number.isFinite(h.x) && Number.isFinite(h.y), `seed ${seed}`);
  }
});

test('こわれた設計データでも止まらない', () => {
  const junk = [null, 1, 'x', {}, { k: 'line' }, { k: 'line', d: 'M 10' }, { k: 'line', d: 'M10 10 L 20' }, { k: 'line', d: 'hello' }, { k: 'line', pts: [[1]] }, { k: 'line', pts: 'abc', mm: 'big' }, { k: 'ring' }, { k: 'ring', cx: 'a', cy: null, r: 'NaN' },
    { k: 'fill', d: '' }, { k: 'scatter', n: 1e9, box: [1, 2] }, { k: 'hole' }, { k: 'hole', at: [[1, 2], null, ['a', 'b', 'c']] }, { k: 'line', d: 'M10 10 L190 250', spin: 5, flip: 'x', gap: 'wide' }, { k: 'ring', cx: 100, cy: 100, r: 40, spin: { n: 1e6 } }, { k: 'nazo' }];
  for (const j of [junk, ...junk.map((p) => [p]), 'x', null, undefined, {}]) ok(layout(j, { ...S, cap: 180 }), { ...S, cap: 180 });
});

test('線の上の穴は等間隔に並び、端と角には必ず穴がある', () => {
  const { holes } = layout([{ k: 'line', d: 'M30 30 L170 30 L170 200 L30 200 Z', mm: 6 }], { ...S, cap: 180 });
  for (const [x, y] of [[30, 30], [170, 30], [170, 200], [30, 200]]) assert.ok(holes.some((h) => Math.hypot(h.x - x, h.y - y) < 0.6), `角 ${x},${y}`);
  const curve = layout([{ k: 'line', pts: [[20, 200], [60, 80], [120, 160], [180, 60]], mm: 4 }], { ...S, cap: 180 }).holes;
  const gaps = curve.slice().sort((a, b) => a.x - b.x).map((h, i, a) => (i ? Math.hypot(h.x - a[i - 1].x, h.y - a[i - 1].y) : 0)).slice(1);
  const avg = gaps.reduce((a, b) => a + b) / gaps.length;
  assert.ok(Math.max(...gaps.map((g) => Math.abs(g - avg))) < 0.6, `ばらつき ${gaps.map((g) => g.toFixed(1))}`);
  for (const [x, y] of [[20, 200], [180, 60]]) assert.ok(curve.some((h) => Math.hypot(h.x - x, h.y - y) < 0.6));
});

test('左右反転と回転の写しは、ぴったり対称になる', () => {
  const twin = (hs, f) => hs.every((h) => { const [x, y] = f(h); return hs.some((g) => g.d === h.d && Math.hypot(g.x - x, g.y - y) < 0.1); });
  const a = layout([{ k: 'line', pts: [[100, 40], [150, 90], [120, 180], [100, 220]], mm: [10, 4], flip: 100 }, { k: 'ring', cx: 60, cy: 60, r: 14, mm: 4, flip: 100 }], { ...S, cap: 180 });
  assert.ok(a.holes.length > 20 && twin(a.holes, (h) => [200 - h.x, h.y]));
  const b = layout([{ k: 'line', d: 'M100 120 Q120 90 100 60', mm: [4, 8], spin: { n: 6, cx: 100, cy: 130 } }], { ...S, cap: 180 });
  const c = Math.cos(Math.PI / 3), s = Math.sin(Math.PI / 3);
  assert.ok(b.holes.length >= 18 && twin(b.holes, (h) => [100 + (h.x - 100) * c - (h.y - 130) * s, 130 + (h.x - 100) * s + (h.y - 130) * c]));
});

test('多すぎるときは間隔を広げ、それでも多ければ後ろの部品から省く', () => {
  const main = { k: 'line', d: 'M100 130 m-60 0 a60 60 0 1 0 120 0 a60 60 0 1 0 -120 0', mm: 6 };
  const many = Array.from({ length: 12 }, (_, i) => ({ k: 'line', d: `M10 ${15 + i * 20} H190`, mm: 2 }));
  const r = layout([main, ...many], { ...S, cap: 60 });
  ok(r, { ...S, cap: 60 });
  assert.ok(r.dropped > 0 && r.holes.filter((h) => h.part === 0).length >= 15, '主役は残る');
  for (const cap of [30, 12]) {
    const s = layout([main], { ...S, cap });
    assert.ok(s.spread > 1 && s.holes.length <= cap && s.holes.length >= cap * 0.7, `${s.holes.length}/${cap}`);
  }
});

test('部品がひとつ入りきらなくても、穴だけが寂しく残らない', () => {
  const o = { ...S, cap: 60 }, turn = (h, n) => { const c = Math.cos((2 * Math.PI) / n), s = Math.sin((2 * Math.PI) / n); return [100 + (h.x - 100) * c - (h.y - 92) * s, 92 + (h.x - 100) * s + (h.y - 92) * c]; };
  // 花火：芯 1 + 光の筋 5 点×12 方向 = 61 で、上限をひとつだけ超える
  const fire = [{ k: 'hole', at: [[100, 92, 15]] }, { k: 'hole', at: [[100, 73, 4], [101, 63, 6], [102.5, 51, 8], [104, 37, 12], [106, 23, 4]], spin: { n: 12, cx: 100, cy: 92 } }];
  const r = layout(fire, o), rays = r.holes.filter((h) => h.part === 1);
  ok(r, o);
  assert.equal(rays.length, 48);
  assert.ok(rays.every((h) => { const [x, y] = turn(h, 12); return rays.some((g) => g.d === h.d && Math.hypot(g.x - x, g.y - y) < 0.1); }), '回転の形は崩れない');
  // 入らなかった絵(b)の目(c)だけが宙に浮かず、離れたところの星(d)は入る
  const at = Array.from({ length: 56 }, (_, i) => [20 + (i % 8) * 14, 100 + Math.floor(i / 8) * 14, 4]);
  const q = layout([{ k: 'hole', at: [[100, 30, 15], [60, 30, 8]] }, { k: 'line', d: 'M20 60 H180', mm: 4 }, { k: 'hole', at }, { k: 'hole', at: [[69, 149, 2]] }, { k: 'hole', at: [[185, 240, 6]] }], o), has = (i) => q.holes.some((h) => h.part === i);
  ok(q, o);
  assert.deepEqual([0, 1, 2, 3, 4].map(has), [true, true, false, false, true]);
  assert.equal(q.dropped, 2);
});

test('手で置いた穴は残り、消した場所には置かない', () => {
  const line = { k: 'line', d: 'M20 100 H180', mm: 6 }, fixed = [{ x: 100, y: 130, d: 15 }], erase = [{ x: 60, y: 100, r: 12 }];
  const r = layout([line], { ...S, cap: 120, fixed, erase });
  assert.ok(r.holes.some((h) => h.x === 100 && h.y === 130 && h.d === 15));
  assert.ok(!r.holes.some((h) => Math.hypot(h.x - 60, h.y - 100) < 11));
  ok(r, { ...S, cap: 120 });
  const crowd = Array.from({ length: 90 }, (_, i) => ({ x: 90 + (i % 10) * 4, y: 100 + Math.floor(i / 10) * 4, d: 15 })); // 縮めて重なった手直しでも、決まりは守る
  for (const parts of [[], [line]]) ok(layout(parts, { ...S, cap: 60, fixed: [...crowd, { x: -5, y: 9, d: 4 }, { x: NaN, y: 9, d: 4 }] }), { ...S, cap: 60 });
});

test('拡大・縮小しても同じ形になる(絶対座標・相対座標のどちらのパスでも)', () => {
  const o = { s: 0.6, cx: 100, cy: 130, dx: 5, dy: -8 }, f = (x, y) => [105 + (x - 100) * 0.6, 122 + (y - 130) * 0.6];
  const d = 'm60 60 l40 10 h20 v30 q10 20 30 10 t-20 30 c0 10 -20 20 -30 10 s-20 -10 -30 0 a20 30 15 0 1 -30 -20 z m90 90 L170 200 H150 V180 C140 170 130 190 120 200 S100 210 90 200 Q80 190 70 200 T50 210 A10 20 0 1 0 40 180';
  const a = parsePath(d), b = parsePath(scaleParts([{ k: 'line', d }], o)[0].d);
  assert.equal(a.length, b.length);
  a.forEach((t, i) => { for (const u of [0, 0.31, 0.77, 1]) { const p = Math.round(u * (t.x.length - 1)), [x, y] = f(t.x[p], t.y[p]); let near = 1e9; b[i].x.forEach((v, k) => { near = Math.min(near, Math.hypot(v - x, b[i].y[k] - y)); }); assert.ok(near < 0.25, `${i} ${u} ${near}`); } });
  const [r, h, s2] = scaleParts([{ k: 'ring', cx: 100, cy: 130, r: 50, mm: [12, 4], spin: { n: 3, cx: 100, cy: 30 }, flip: 100 }, { k: 'hole', at: [[110, 130, 8]] }, { k: 'scatter', box: [0, 0, 200, 260], mm: 4 }], { ...o, bore: 0.5 });
  assert.deepEqual([r.cx, r.cy, r.r, r.mm, r.spin.cy, r.flip], [105, 122, 30, [6, 2], 62, 105]);
  assert.deepEqual([h.at, s2.box], [[[111, 122, 4]], [45, 44, 165, 200]]);
  for (const j of [null, 'x', [null, 1, {}, { k: 'line', d: 'M10' }, { k: 'line', pts: [1, null] }, { k: 'hole', at: [null] }]]) assert.ok(Array.isArray(scaleParts(j, o)));
});

test('数え方は大きい順', () => {
  assert.deepEqual(tally([{ d: 2 }, { d: 15 }, { d: 2 }]), [{ d: 15, n: 1 }, { d: 2, n: 2 }]);
  assert.equal(parsePath('M0 0 h10 v10 h-10 z').length, 1);
});
