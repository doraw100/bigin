// 「穴の数」のバーの下に出す見本(js/guide-data.js)を作り直す。使い方: node tools/make-guide.mjs
//
// 同じうさぎの絵を、小さい穴・大小まぜる・大きい穴の 3 通りで、40〜200 穴まで並べておく。
// 本物の図案と同じ engine.js で並べるので、実際に起きること(間が広がる、細部が省かれる)がそのまま見える。
// 画面で毎回計算すると、スマホではバーの動きが引っかかるため、先に作っておく。

import fs from 'node:fs';
import { layout, check, legible, scaleParts, DRILLS, CAP_MIN, CAP_MAX, CAP_STEP } from '../js/engine.js';

const at = (x, y) => [Math.round((x - 86) * 1.45 + 42), Math.round((y - 135) * 1.45 + 76)];
const PARTS = [ // 大事な順
  { k: 'line', pts: [[86, 200], [91, 186], [99, 178], [94, 160], [95, 143], [101, 135], [109, 146], [112, 162], [114, 176], [121, 161], [131, 147], [141, 141], [142, 155], [135, 171], [127, 183], [134, 192], [152, 198], [167, 212], [173, 230], [167, 246], [152, 253], [130, 254], [106, 254], [97, 246], [107, 236], [107, 222], [100, 213], [90, 210]].map((p) => at(...p)), closed: true, mm: 6 },
  { k: 'hole', at: [[...at(103, 194), 10]] },
  { k: 'hole', at: [[182, 226, 14]] },
  { k: 'line', pts: [[172, 14], [152, 16], [139, 30], [138, 48], [149, 61], [168, 65]], mm: [2, 8, 12, 12, 8, 2] },
  { k: 'line', pts: [at(158, 241), at(152, 226), at(138, 221), at(127, 230)], mm: [8, 6, 4] },
  { k: 'line', pts: [[14, 252], [20, 222], [14, 190], [20, 160]], mm: [6, 4, 4, 2] },
  { k: 'hole', at: [[24, 40, 6], [62, 24, 4], [98, 40, 6], [28, 96, 4], [176, 110, 6], [110, 16, 2]] },
  { k: 'line', pts: [[166, 28], [156, 34], [155, 46], [165, 52]], mm: [2, 4, 4, 2] },
  { k: 'line', pts: [at(122, 246), at(121, 232), at(118, 218)], mm: 4 },
  { k: 'line', pts: [[30, 252], [30, 232], [26, 214]], mm: [4, 4, 2] },
  { k: 'line', pts: [at(142, 207), at(154, 212), at(160, 222)], mm: 4 },
  { k: 'line', pts: [at(121, 199), at(130, 205), at(134, 214)], mm: [4, 2] },
  { k: 'scatter', box: [12, 12, 188, 120], n: 26, mm: [2, 4, 2], clear: 8 },
];
// 大きい穴や、少ない穴の数で使う、耳の太い単純なうさぎ。細かい線は、この条件では形にならない
const SIMPLE = (d, more, eye = d + 4) => [
  { k: 'line', pts: [[46, 198], [36, 178], [42, 154], [58, 138], [50, 110], [52, 82], [66, 70], [80, 86], [86, 116], [94, 128], [104, 104], [122, 82], [138, 90], [130, 120], [116, 142], [144, 158], [164, 184], [168, 218], [152, 244], [110, 247], [66, 246], [54, 232], [64, 214]], closed: true, mm: d },
  { k: 'hole', at: [[68, 164, eye]] },
  ...(more ? [
    { k: 'hole', at: [[189, 232, 14]] },
    { k: 'line', pts: [[180, 14], [160, 18], [150, 36], [158, 56], [178, 62]], mm: [8, 12, 15, 12, 8] },
    { k: 'hole', at: [[24, 30, 10], [64, 24, 8], [108, 44, 8], [20, 84, 8], [106, 14, 8]] },
    { k: 'line', pts: [[14, 250], [18, 222], [12, 196]], mm: 8 },
  ] : []),
];
const VARY = { small: (d) => (d >= 10 ? 6 : d >= 6 ? 4 : 2), mixed: (d) => d };
const drawn = (parts, cap) => { // 主役の輪郭が欠けた見本は作らない
  const { holes } = layout(parts, { W: 200, H: 260, cap }), keep = legible(parts, holes);
  if (keep < 0.9) throw new Error(`見本の形がくずれている ${cap}穴 ${keep}`);
  return holes;
};
const guideHoles = (id, cap) => {
  if (id === 'large') return drawn(SIMPLE(8, true), cap);
  if (cap < 60) return drawn(scaleParts(SIMPLE(6, false, id === 'small' ? 6 : 10), { s: 0.8, cx: 102, cy: 158, dx: 0, dy: -20, bore: 1 }), cap);
  const f = VARY[id], size = (m) => (Array.isArray(m) ? m.map(f) : f(m));
  return drawn(PARTS.map((p) => (p.k === 'hole' ? { ...p, at: p.at.map(([x, y, d]) => [x, y, f(d)]) } : { ...p, mm: size(p.mm) })), cap);
};

const two = (v) => Math.round(v * 4).toString(36).padStart(2, '0'); // 0.25mm きざみ
const out = {};
for (const id of ['small', 'mixed', 'large']) {
  out[id] = [];
  for (let cap = CAP_MIN; cap <= CAP_MAX; cap += CAP_STEP) {
    const holes = guideHoles(id, cap);
    if (check(holes, { W: 200, H: 260, cap }).length) throw new Error(`${id} ${cap}`);
    out[id].push(holes.map((h) => two(h.x) + two(h.y) + DRILLS.indexOf(h.d)).join(''));
  }
}
fs.writeFileSync(new URL('../js/guide-data.js', import.meta.url), `// tools/make-guide.mjs が作るファイル。1 穴 5 文字(x, y, 径の番号)\nexport const DATA = ${JSON.stringify(out, null, 1)};\n`);
