import test from 'node:test';
import assert from 'node:assert/strict';
import { layout, check, MIN_GAP, OLD_GAP } from '../js/engine.js';
import { SAMPLES } from '../js/samples.js';
import { pack, unpack } from '../js/store.js';
import { makeWork, build, revive, widen, undo, remember } from '../js/work.js';

const P = { W: 200, H: 260, cap: 200 }, edge = (a, b) => Math.hypot(a.x - b.x, a.y - b.y) - (a.d + b.d) / 2;

test('穴のふち同士は 4mm 以上、8mm 以上の穴が縦に並ぶところは 5mm 以上', () => {
  for (const mm of [2, 4, 8, 12, 15]) for (const d of ['M100 20 L100 240', 'M20 130 L180 130', 'M30 40 L170 220']) {
    const h = layout([{ k: 'line', d, mm }], P).holes, least = Math.min(...h.slice(1).map((o) => Math.min(...h.filter((q) => q !== o).map((q) => edge(o, q)))));
    assert.ok(h.length > 5 && least >= (mm >= 8 && d.startsWith('M100') ? 5 : 4) - 0.03, `${mm} ${d} ${h.length} ${least}`);
    assert.ok(least < 8, `間が空きすぎない ${mm} ${d} ${least}`); assert.deepEqual(check(h, P), []);
  }
  const two = (dx, dy, d) => check([{ x: 50, y: 50, d }, { x: 50 + dx, y: 50 + dy, d }], P).length;
  assert.deepEqual([two(0, 12.5, 8), two(12.5, 0, 8), two(0, 13, 8), two(0, 8, 4), two(0, 7.5, 4)], [1, 0, 0, 0, 1]);
});

test('回して写しても、縦に並んだところの間隔を守る', () => {
  for (const mm of [8, 12, [8, 4]]) for (const n of [4, 5, 6, 8]) assert.deepEqual(check(layout([{ k: 'ring', cx: 100, cy: 70, r: 18, mm, spin: { n, cx: 100, cy: 130 } }, { k: 'line', pts: [[100, 120], [120, 60]], mm, spin: { n, cx: 100, cy: 130 } }], P).holes, P), []);
});

test('前の間隔で作った作品は、頼まれるまで並びが変わらない', () => {
  const w = build(makeWork({ parts: SAMPLES[0].parts, cap: 100, gap: OLD_GAP, title: '前' })), o = pack({ ...w, dia: 100, light: 'candle' }); delete o.gap;
  const r = revive(unpack(o)); assert.equal(r.gap, OLD_GAP); assert.deepEqual(r.holes, w.holes);
  remember(r); widen(r); assert.equal(r.gap, MIN_GAP); assert.deepEqual(check(r.holes, { ...P, cap: 100 }), []); assert.equal(revive(unpack(pack({ ...r, dia: 100, light: 'candle' }))).gap, MIN_GAP);
  assert.ok(undo(r)); assert.equal(r.gap, OLD_GAP); assert.deepEqual(r.holes, w.holes);
});
