import test from 'node:test';
import assert from 'node:assert/strict';
import { ideasFor } from '../js/ideas.js';
import { SIZES, fitSizes } from '../js/guide.js';
import { SAMPLES } from '../js/samples.js';
import { designPrompt, DIRECTIONS } from '../js/ai.js';
import { makeWork, build, W, H } from '../js/work.js';
import { check } from '../js/engine.js';

test('どの穴の数・大きさ・月でも、題材が十分にあり、くり返さない', () => {
  for (let m = 0; m < 12; m++) for (const s of SIZES) for (let cap = 40; cap <= 200; cap += 5) {
    const list = ideasFor(cap, s.id, new Date(2026, m, 15));
    assert.ok(list.length >= 5, `${m + 1}月 ${s.id} ${cap}穴 ${list}`); assert.equal(new Set(list).size, list.length);
  }
});

test('穴の数と大きさで、題材が入れかわる', () => {
  const d = new Date(2026, 6, 1), at = (c, h) => ideasFor(c, h, d);
  assert.ok(at(40, 'large').includes('ハート') && !at(200, 'large').includes('ハート') && !at(40, 'small').includes('ハート'));
  assert.ok(at(200, 'small').includes('雲をのぼる龍') && !at(40, 'small').includes('雲をのぼる龍') && !at(200, 'large').includes('雲をのぼる龍'));
});

test('選んだ穴の大きさに径がそろい、頼む文にも入る', () => {
  for (const [hole, lo, hi] of [['small', 2, 6], ['large', 8, 15]]) for (const s of SAMPLES) {
    const w = build(makeWork({ parts: fitSizes(s.parts, hole), cap: 100, hole }));
    assert.ok(w.holes.length > 10 && w.holes.every((h) => h.d >= lo && h.d <= hi), `${hole} ${s.title}`);
    assert.deepEqual(check(w.holes, { W, H, cap: 100 }), []);
  }
  const tight = [{ k: 'hole', at: [[50, 50, 8], [57, 50, 4], [80, 50, 4]] }]; // 近すぎて 8mm では入らない穴は、小さくせずに省く
  assert.deepEqual(build(makeWork({ parts: fitSizes(tight, 'large'), cap: 100 })).holes.map((h) => h.d), [8, 8]);
  assert.equal(fitSizes(SAMPLES[0].parts, 'mixed'), SAMPLES[0].parts);
  const ask = (hole) => designPrompt({ motif: 'x', dir: DIRECTIONS[0], cap: 200, hole, W, H });
  assert.ok(ask('small').includes('2,4,6 だけ') && ask('large').includes('8,10,12,14,15 だけ') && !ask('mixed').includes('依頼主の希望') && !ask('large').includes('undefined'));
});
