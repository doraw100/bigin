import test from 'node:test';
import assert from 'node:assert/strict';
import { layout, legible, LEGIBLE, MIN_GAP, CAP_MIN, CAP_MAX, CAP_STEP } from '../js/engine.js';
import { SAMPLES } from '../js/samples.js';
import { fitSizes, SIZES, guideHoles } from '../js/guide.js';
import { makeWork, build, broken, remedies, health, removeHole } from '../js/work.js';

const P = { W: 200, H: 260, cap: 200 };
const wavy = (n, deep) => ({ k: 'line', closed: true, pts: Array.from({ length: n * 2 }, (_, i) => { const a = (Math.PI * i) / n, r = i % 2 ? 80 : 80 - deep; return [100 + r * Math.cos(a), 130 + r * Math.sin(a)]; }) });

test('曲がりの多い輪郭でも、線が丸ごと消えない', () => {
  for (const n of [5, 8, 12]) for (const deep of [10, 30, 50]) for (const mm of [2, 4, 6, 8, 10]) {
    const r = layout([{ ...wavy(n, deep), mm }], P);
    assert.ok(r.used[0] >= 12, `山${n} 深さ${deep} ${mm}mm ${r.used[0]}穴`);
  }
  for (const s of SAMPLES) for (const { id } of SIZES) { const q = fitSizes(s.parts, id), r = layout(q, P); q.forEach((p, i) => assert.ok(p.k !== 'line' || r.used[i], `${s.title} ${id} ${p.name}`)); }
});

test('輪郭が残っていれば合格、欠けたら不合格', () => {
  for (const s of SAMPLES) for (const { id } of SIZES) { const q = fitSizes(s.parts, id), r = layout(q, P); assert.ok(legible(q, r.holes) >= LEGIBLE, `${s.title} ${id}`); assert.ok(legible(q, r.holes.filter((h, i) => i % 3 === 0)) < LEGIBLE || s.id === 'yuki' && id === 'large', `間引き ${s.title} ${id}`); assert.equal(legible(q, []), 0); }
});

test('くずれた図案には、実際に直る設定だけを提案する', () => {
  const w = build(makeWork({ parts: SAMPLES[2].parts, cap: 40 })), was = w.holes;
  assert.ok(broken(w)); const list = remedies(w); assert.ok(list.length); assert.equal(w.holes, was);
  for (const { set, text } of list) { const t = build({ ...w, ...set }); assert.ok(!broken(t), text); assert.ok(t.holes.length <= t.cap && t.cap <= CAP_MAX); }
  assert.ok(!broken(build(makeWork({ parts: SAMPLES[2].parts, cap: 70 }))));
});

test('自分で穴を消しても、くずれたとは言わない', () => {
  const w = build(makeWork({ parts: SAMPLES[0].parts, cap: 100 }));
  for (let i = 0; i < 30; i++) removeHole(w, 0);
  assert.ok(health(w) >= LEGIBLE, String(health(w)));
});
