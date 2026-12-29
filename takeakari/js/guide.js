// 「穴の数」のバーの下に出す、見くらべ用の見本。絵は tools/make-guide.mjs で先に作ってある

import { DRILLS, CAP_MIN, CAP_STEP } from './engine.js';
import { DATA } from './guide-data.js';

export const SIZES = [
  { id: 'small', label: '小さい穴', mm: '2〜6mm', text: '細い線に見え、細かい形も描けます。光はひかえめです。' },
  { id: 'mixed', label: '大小まぜる', mm: '2〜14mm', text: '大きい穴に目が行き、主役と背景の差がつきます。' },
  { id: 'large', label: '大きい穴', mm: '8〜15mm', text: '明るく力強く見えます。細かい形は出にくくなります。' },
];
const RANGE = { small: [2, 6, 4], large: [8, 15, 10] };
/** 選んだ穴の大きさに、部品の径をそろえる(「大小まぜる」はそのまま) */
export function fitSizes(parts, hole) {
  const r = RANGE[hole];
  if (!r) return parts;
  const one = (d) => (Number.isFinite(+d) && +d > 0 ? Math.min(r[1], Math.max(r[0], +d)) : r[2]);
  return parts.map((p) => (p.k === 'hole' ? { ...p, ...(hole === 'large' && { min: r[0] }), at: Array.isArray(p.at) ? p.at.map((q) => (Array.isArray(q) ? [q[0], q[1], one(q[2])] : q)) : p.at } : { ...p, mm: Array.isArray(p.mm) ? p.mm.map(one) : one(p.mm) }));
}
export function guideHoles(id, cap) {
  const s = DATA[id][Math.floor((cap - CAP_MIN) / CAP_STEP)], out = [];
  for (let i = 0; i < s.length; i += 5) out.push({ x: parseInt(s.slice(i, i + 2), 36) / 4, y: parseInt(s.slice(i + 2, i + 4), 36) / 4, d: DRILLS[+s[i + 4]] });
  return out;
}
/** 穴の数の目安になることば */
export const guideText = (cap, hole) => (hole === 'large' && cap > 80 ? '大きい穴は、70穴くらいで紙がいっぱいになります。増やしても、これより細かくは描けません。' : cap < 60 ? '輪郭だけの素朴な絵になります。花ひとつ、顔ひとつなど、単純な形に向いています。' : cap < 90 ? '輪郭に、目や模様などの特徴を少し足せます。' : cap < 140 ? '主役を描き込み、月や草などの脇役も添えられます。' : '細部や背景まで描けます。そのぶん、開ける手間も増えます。');
