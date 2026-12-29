import test from 'node:test';
import assert from 'node:assert/strict';
import { CAP_MIN, CAP_MAX, CAP_STEP } from '../js/engine.js';
import { SIZES, guideHoles, guideText } from '../js/guide.js';

test('見くらべの見本は、どの穴の数でも上限と説明の径を守る', () => {
  for (const s of SIZES) {
    const [lo, hi] = s.mm.match(/\d+/g).map(Number);
    for (let cap = CAP_MIN; cap <= CAP_MAX; cap += CAP_STEP) {
      const h = guideHoles(s.id, cap);
      assert.ok(h.length <= cap && h.length >= 38, `${s.id} ${cap} ${h.length}穴`);
      assert.ok(h.every((o) => o.d >= lo && o.d <= hi && o.x > 0 && o.x < 200 && o.y > 0 && o.y < 260), `${s.id} ${cap}`);
      assert.ok(guideText(cap, s.id));
    }
  }
});
