import test from 'node:test';
import assert from 'node:assert/strict';
import { layout, check, strokesOf } from '../js/engine.js';
import { SAMPLES } from '../js/samples.js';
import { makeWork, build, fewest, widen, broken } from '../js/work.js';

const row = (x0, y0, x1, y1, n, d = 4) => Array.from({ length: n }, (_, i) => [x0 + ((x1 - x0) * i) / (n - 1), y0 + ((y1 - y0) * i) / (n - 1), d]);
// 点で書いた「ヒ」を 3 行 3 列
const hi = (x, y) => [...row(x, y, x, y + 24, 4), ...row(x + 8, y + 8, x + 32, y + 8, 4), ...row(x + 8, y + 24, x + 32, y + 24, 4)];
const words = [0, 1, 2].map((r) => ({ k: 'hole', name: `${r}行目`, at: [0, 1, 2].flatMap((c) => hi(20 + c * 52, 20 + r * 45)) }));
const parts = [{ k: 'line', name: '口', pts: [[20, 170], [100, 190], [180, 170]], mm: 10 }, ...words];

test('点の文字を、画に分ける', () => { const s = strokesOf(hi(20, 20)); assert.deepEqual(s.map((o) => [o.pts.length, !!o.join]), [[4, false], [5, true], [5, true]]); });

test('穴の数を減らしても、文字の行を省かず、画の両端を残す', () => {
  const full = layout(parts, { W: 200, H: 260, cap: 200, whole: true });
  assert.deepEqual(full.holes, layout(parts, { W: 200, H: 260, cap: 200 }).holes);
  let last = full.holes.length;
  for (let cap = 115; cap >= 80; cap -= 5) {
    const r = layout(parts, { W: 200, H: 260, cap, whole: true });
    assert.ok(r.holes.length <= cap && r.holes.length >= cap * 0.75 && r.holes.length <= last, `${cap} ${r.holes.length}`); last = r.holes.length;
    assert.equal(r.dropped, 0); assert.deepEqual(check(r.holes, { W: 200, H: 260, cap }), []);
    for (const w of words) for (let c = 0; c < 3; c++) for (const i of [0, 3, 7, 11]) { const [x, y] = w.at[c * 12 + i]; assert.ok(r.holes.some((h) => Math.hypot(h.x - x, h.y - y) < 0.1), `${cap} ${w.name} ${c} ${i}`); }
  }
});

test('線の図案も、部品を省かずに減らせる。無理な数では省いて上限を守る', () => {
  for (const s of SAMPLES) for (let cap = 200; cap >= 40; cap -= 20) { const r = layout(s.parts, { W: 200, H: 260, cap, whole: true }); assert.ok(r.holes.length <= cap); assert.deepEqual(check(r.holes, { W: 200, H: 260, cap }), []); if (cap >= 60) assert.equal(r.dropped, 0); }
  const w = build(makeWork({ parts, cap: 40, whole: true })); assert.ok(w.dropped && w.holes.length <= 40);
});

test('目安の数までは読めて、間隔を広げても文字が歯抜けにならない', () => {
  const w = build(makeWork({ parts, cap: 200 })), n = fewest(w), t = build({ ...w, whole: true, cap: n });
  assert.ok(n < w.holes.length && !t.dropped && !broken(t), String(n));
  const tight = build(makeWork({ gap: 3, cap: 200, parts: words.map((p) => ({ ...p, at: p.at.map(([x, y, d]) => [x * 0.9, y * 0.9, d]) })) })); widen(tight);
  assert.deepEqual(check(tight.holes, { W: 200, H: 260, cap: 200 }), []); assert.ok(!broken(tight) && !tight.dropped);
});
