import test from 'node:test';
import assert from 'node:assert/strict';
import { check } from '../js/engine.js';
import { W, H, makeWork, build, boxOf, sizeRange, frontWidth, fitFront, changeHole, moveHole, removeHole, addHole, remember, undo, redo, revive } from '../js/work.js';
import { SAMPLES } from '../js/samples.js';
import { pack, unpack, openShelf } from '../js/store.js';

const good = (w) => assert.deepEqual(check(w.holes, { W, H, cap: w.cap }), []);
const fish = () => build(makeWork({ ...structuredClone(SAMPLES.find((s) => s.id === 'kingyo')), cap: 130 }));
const near = (w, x, y, d, r = 0.2) => w.holes.some((h) => h.d === d && Math.hypot(h.x - x, h.y - y) < r);

test('見本は、難易度の上限と穴の決まりを守っている', () => {
  for (const s of SAMPLES) {
    const w = build(makeWork(structuredClone(s)));
    good(w);
    assert.equal(w.dropped, 0, s.title);
    assert.ok(w.holes.length > w.cap * 0.6, `${s.title} ${w.holes.length}穴`);
    assert.ok(new Set(w.holes.map((h) => h.d)).size >= 3, `${s.title} の径の種類`);
  }
});

test('見本の難易度を下げても、絵が寂しくならない', () => {
  for (const s of SAMPLES) for (const cap of [40, 70]) {
    const w = build(makeWork({ ...structuredClone(s), cap }));
    good(w);
    assert.ok(!w.dropped || w.holes.length >= w.cap * 0.5, `${s.title} ${cap}穴まで ${w.holes.length}穴`);
  }
});

test('大きさ・穴の大きさ・難易度を変えても、決まりを守る', () => {
  const w = fish(), full = boxOf(w.holes);
  for (const size of [40, 55, 80, sizeRange(w)[1]]) for (const bore of [0.75, 1, 1.3]) { Object.assign(w, { size, bore }); build(w); good(w); assert.ok(w.holes.length > 20); }
  Object.assign(w, { size: 50, bore: 1 }); build(w);
  assert.ok(Math.abs(boxOf(w.holes).h / full.h - 0.5) < 0.06, '半分の高さになる');
  Object.assign(w, { size: 100, cap: 40 }); build(w); good(w);
  assert.ok(w.holes.length <= 40);
});

test('正面から見える幅に収めると、中央に寄って幅に入る', () => {
  for (const dia of [70, 100, 130]) { const w = fitFront(fish(), dia), b = boxOf(w.holes); good(w); assert.ok(b.w <= frontWidth(dia) + 3, `${dia} ${b.w}`); assert.ok(Math.abs((b.x0 + b.x1) / 2 - W / 2) < 6); }
});

test('手で直した穴は、大きさや難易度を変えても残る', () => {
  const w = fish(), n = w.holes.length, i = w.holes.findIndex((h) => h.d === 14), eye = { ...w.holes[i] };
  changeHole(w, i, 8); assert.ok(near(w, eye.x, eye.y, 8)); assert.equal(w.holes.length, n);
  moveHole(w, i, eye.x + 6, eye.y); assert.ok(near(w, eye.x + 6, eye.y, 8));
  addHole(w, 170, 100, 15);
  const gone = { ...w.holes[0] }; removeHole(w, 0);
  build(w); good(w);
  assert.ok(near(w, eye.x + 6, eye.y, 8) && !near(w, eye.x, eye.y, 14) && near(w, 170, 100, 15), '並べ直しても残る');
  assert.ok(!near(w, gone.x, gone.y, gone.d), '消した穴は戻らない');
  w.size = 60; build(w); good(w);
  assert.ok(w.holes.some((h) => h.d === 15 && h.part === -1), '縮めても残る');
  w.size = 100; build(w);
  assert.ok(near(w, 170, 100, 15), '元の大きさに戻すと、元の場所にある');
});

test('前の版で保存した作品は、穴を減らさずに開く', () => {
  const at = Array.from({ length: 150 }, (_, i) => [15 + (i % 15) * 12, 20 + Math.floor(i / 15) * 12, 4]), big = build(makeWork({ cap: 180, parts: [{ k: 'hole', at }] }));
  const { cap, ...o } = pack({ ...big, dia: 100, light: 'candle' }), r = revive(unpack({ ...o, v: 1, level: 'hard' }));
  assert.equal(r.holes.length, 150); assert.deepEqual([r.cap, r.own], [180, true]);
  remember(r); Object.assign(r, { cap: 70, own: false }); build(r); good(r); assert.ok(undo(r)); assert.deepEqual([r.cap, r.own, r.holes.length], [180, true, 150]);
});

test('元に戻す・やり直す', () => {
  const w = fish(), was = JSON.stringify(w.holes);
  remember(w); removeHole(w, 3); remember(w); addHole(w, 170, 100, 6); const last = JSON.stringify(w.holes);
  assert.ok(undo(w) && undo(w)); assert.equal(JSON.stringify(w.holes), was); assert.equal(undo(w), false);
  assert.ok(redo(w) && redo(w)); assert.equal(JSON.stringify(w.holes), last); assert.equal(redo(w), false);
  undo(w); remember(w); w.title = '別の名前'; assert.equal(redo(w), false, '新しく直したら、やり直しは消える');
});

test('棚に入れて出しても、同じ図案になる', () => {
  const w = fish(); changeHole(w, w.holes.findIndex((h) => h.d === 14), 8); addHole(w, 170, 100, 15);
  const o = JSON.parse(JSON.stringify(pack({ ...w, dia: 120, light: 'bulb' }))), r = revive({ ...unpack(o), id: 'a' });
  assert.deepEqual(r.holes, w.holes); assert.deepEqual(r.parts, w.parts);
  assert.deepEqual([r.title, r.cap, r.dia, r.light, r.size], [w.title, 130, 120, 'bulb', 100]);
  r.size = 70; build(r); good(r); assert.ok(r.holes.some((h) => h.d === 15), '出したあとも続きから直せる');
  assert.ok(JSON.stringify(o).length < 60000, '1 件は小さくすむ');
});

test('こわれた保存データでも、使える図案になる', () => {
  for (const o of [{}, { holes: 'x', parts: '{', level: 'zzz', size: 'abc', dia: 9999 }, { holes: '1,2;a,b,c;100,100,9,0;101,101,8,0', parts: '[null,1,{"k":"line"}]' }, { holes: '100,100,7,0', parts: '[]', title: 5 }, { parts: JSON.stringify([{ k: 'ring', cx: 100, cy: 100, r: 40, mm: 6 }]) }]) {
    const w = revive(unpack(o)); good(w); assert.equal(typeof w.title, 'string'); assert.ok(w.dia >= 60 && w.dia <= 150);
  }
  assert.ok(revive(unpack({ parts: JSON.stringify([{ k: 'ring', cx: 100, cy: 100, r: 40, mm: 6 }]) })).holes.length > 20, '穴がなければ部品から並べる');
});

test('Claude の外では、このブラウザの中の棚を使う', async () => {
  const mem = new Map();
  globalThis.window = {}; globalThis.localStorage = { getItem: (k) => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, v) };
  let seen = null; const s = await openShelf((l) => { seen = l; }, () => {});
  assert.equal(s.where, 'local'); assert.equal(seen.length, 0);
  await s.put('a', { ...fish(), dia: 100, light: 'candle' }); assert.equal(seen[0].title, '金魚'); assert.equal(seen[0].holes.length, fish().holes.length);
  await (await openShelf((l) => { seen = l; }, () => {})).remove('a'); assert.equal(seen.length, 0);
  delete globalThis.window; delete globalThis.localStorage;
});
