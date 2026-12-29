// 「穴の数」のバーの下に出す見本(js/guide-data.js)を作り直す。使い方: node tools/make-guide.mjs
//
// 同じうさぎの絵を、小さい穴・大小まぜる・大きい穴の 3 通りで、40〜200 穴まで並べておく。
// 本物の図案と同じ engine.js で並べるので、実際に起きること(間が広がる、細部が省かれる)がそのまま見える。
// 画面で毎回計算すると、スマホではバーの動きが引っかかるため、先に作っておく。

import fs from 'node:fs';
import { layout, check, DRILLS, CAP_MIN, CAP_MAX, CAP_STEP } from '../js/engine.js';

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
const VARY = { small: (d) => (d >= 10 ? 6 : d >= 6 ? 4 : 2), mixed: (d) => d, large: (d) => (d >= 12 ? 15 : d >= 8 ? 12 : d >= 6 ? 10 : 8) };
const guideHoles = (id, cap) => {
  const f = VARY[id], size = (m) => (Array.isArray(m) ? m.map(f) : f(m));
  return layout(PARTS.map((p) => (p.k === 'hole' ? { ...p, at: p.at.map(([x, y, d]) => [x, y, f(d)]) } : { ...p, mm: size(p.mm) })), { W: 200, H: 260, cap }).holes;
};

const two = (v) => Math.round(v * 4).toString(36).padStart(2, '0'); // 0.25mm きざみ
const out = {};
for (const id of Object.keys(VARY)) {
  out[id] = [];
  for (let cap = CAP_MIN; cap <= CAP_MAX; cap += CAP_STEP) {
    const holes = guideHoles(id, cap);
    if (check(holes, { W: 200, H: 260, cap }).length) throw new Error(`${id} ${cap}`);
    out[id].push(holes.map((h) => two(h.x) + two(h.y) + DRILLS.indexOf(h.d)).join(''));
  }
}
fs.writeFileSync(new URL('../js/guide-data.js', import.meta.url), `// tools/make-guide.mjs が作るファイル。1 穴 5 文字(x, y, 径の番号)\nexport const DATA = ${JSON.stringify(out, null, 1)};\n`);
