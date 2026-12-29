import test from 'node:test';
import assert from 'node:assert/strict';
import { maskOf, thickness, traceParts } from '../js/trace.js';
import { layout, check } from '../js/engine.js';

/** 計算で描いた絵。on(x,y) が真のところを ink、それ以外を paper の色にする */
function picture(w, h, on, { ink = [20, 20, 20, 255], paper = [255, 255, 255, 255] } = {}) {
  const data = new Uint8ClampedArray(w * h * 4);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) data.set(on(x, y) ? ink : paper, (y * w + x) * 4);
  return { data, width: w, height: h };
}
const ring = (x, y) => Math.abs(Math.hypot(x - 150, y - 150) - 90) < 9, disc = (x, y) => Math.hypot(x - 150, y - 150) < 90;
const holesOf = (m, how, cap) => { const r = layout(traceParts(m, how, { W: 200, H: 260, cap }), { W: 200, H: 260, cap }); assert.deepEqual(check(r.holes, { W: 200, H: 260, cap }), [], how); return r.holes; };

test('濃い絵も、うすい絵も、暗い地の絵も、透明な絵も、同じ形に読める', () => {
  const area = Math.PI * (99 ** 2 - 81 ** 2) / 90000;
  for (const c of [{}, { ink: [205, 215, 235, 255] }, { ink: [250, 250, 240, 255], paper: [15, 20, 30, 255] }, { paper: [0, 0, 0, 0] }, { ink: [255, 255, 255, 255], paper: [0, 0, 0, 0] }]) {
    const m = maskOf(picture(300, 300, ring, c));
    assert.ok(Math.abs(m.area - area) < area * 0.25, `${JSON.stringify(c)} ${m.area} ${area}`);
    assert.ok(Math.abs(m.box[0] - 51) < 4 && Math.abs(m.box[2] - 249) < 4, String(m.box));
  }
});

test('何もない画像は、形なしと答える', () => assert.equal(maskOf(picture(200, 150, () => false)).box, null));

test('離れたところの小さな写りこみは拾わない', () => {
  const m = maskOf(picture(300, 300, (x, y) => ring(x, y) || (x > 285 && y < 8)));
  assert.ok(m.box[2] < 256 && m.box[1] > 40, String(m.box));
});

test('太さで、線の絵と塗られた形を見分ける', () => {
  const thin = thickness(maskOf(picture(300, 300, ring))), solid = thickness(maskOf(picture(300, 300, disc)));
  assert.ok(thin < 0.12 && solid > 0.3, `${thin} ${solid}`);
});

test('写しとった穴は、元の形の上に並ぶ', () => {
  const m = maskOf(picture(300, 300, ring));
  for (const cap of [40, 70, 100, 180, 300]) {
    const line = holesOf(m, 'line', cap), n = line.length, cx = line.reduce((s, h) => s + h.x, 0) / n, cy = line.reduce((s, h) => s + h.y, 0) / n, rs = line.map((h) => Math.hypot(h.x - cx, h.y - cy)), avg = rs.reduce((a, b) => a + b) / n;
    assert.ok(n > 24 && n <= cap, `${cap} ${n}穴`); assert.ok(Math.max(...rs.map((r) => Math.abs(r - avg))) < 3, '輪の線の上に並ぶ');
    assert.ok(Math.abs(cx - 100) < 4 && Math.abs(cy - 130) < 4, '紙の中央に置く');
    for (const how of ['edge', 'pack']) assert.ok(holesOf(m, how, cap).length > 20, `${how} ${cap}`);
  }
});

test('塗られた形は、ふちどりで外側の形になる', () => {
  const hs = holesOf(maskOf(picture(300, 300, disc)), 'edge', 120), rs = hs.map((h) => Math.hypot(h.x - 100, h.y - 130));
  assert.ok(Math.max(...rs) - Math.min(...rs) < 8, '円のふちだけに並ぶ');
});
