import test from 'node:test';
import assert from 'node:assert/strict';
import { holeLabels } from '../js/pdf.js';
import { SAMPLES } from '../js/samples.js';
import { makeWork, build } from '../js/work.js';

test('型紙のすべての穴に径の数字が付き、ほかの穴に重ならない', () => {
  const crowd = { cap: 300, parts: [{ k: 'fill', d: 'M20 20 H180 V120 H20 Z', mm: [4, 2] }, { k: 'line', d: 'M20 150 H180', mm: [15, 2] }] };
  for (const s of [...SAMPLES, crowd]) {
    const { holes } = build(makeWork(structuredClone(s))), ls = holeLabels(holes);
    assert.equal(ls.length, holes.length);
    ls.forEach((l, i) => {
      assert.equal(l.t, String(holes[i].d));
      if (holes[i].d < 6) holes.forEach((h, j) => assert.ok(Math.hypot(h.x - l.x, h.y - l.y + 0.72) > h.d / 2 + 0.5, `${i} ${j}`));
    });
  }
});
