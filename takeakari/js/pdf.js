// 型紙を A4・原寸の PDF にする(ライブラリなし)
//
// 円と線はベクター、日本語は 600dpi の白黒画像として埋め込む。
// ページの座標は mm、左上が (0,0)。印刷時に縮小されないよう PrintScaling を None にしている。

import { tally } from './engine.js';

export const COLORS = {
  15: '#e11d48', 14: '#ea580c', 12: '#ca8a04', 10: '#16a34a',
  8: '#0891b2', 6: '#2563eb', 4: '#9333ea', 2: '#db2777',
};
export const SHEET = { w: 210, h: 297, left: 5, top: 7 }; // A4 と、型紙の置き場所

const rgb = (hex, tint = 1) => [1, 3, 5].map((i) => (1 - (1 - parseInt(hex.slice(i, i + 2), 16) / 255) * tint).toFixed(3)).join(' ');
const f = (n) => (Math.round(n * 1000) / 1000).toString();
const K = 0.5523;

function circle(x, y, r) {
  const k = r * K;
  return `${f(x + r)} ${f(y)} m ${f(x + r)} ${f(y + k)} ${f(x + k)} ${f(y + r)} ${f(x)} ${f(y + r)} c ${f(x - k)} ${f(y + r)} ${f(x - r)} ${f(y + k)} ${f(x - r)} ${f(y)} c ${f(x - r)} ${f(y - k)} ${f(x - k)} ${f(y - r)} ${f(x)} ${f(y - r)} c ${f(x + k)} ${f(y - r)} ${f(x + r)} ${f(y - k)} ${f(x + r)} ${f(y)} c h`;
}
const line = (a, b, c, d) => `${f(a)} ${f(b)} m ${f(c)} ${f(d)} l S`;
// 数字用(PDF に最初から入っている Helvetica)。x は中央
const digits = (s, x, y, size) => `BT /F1 ${f(size)} Tf 1 0 0 -1 ${f(x - (s.length * size * 0.556) / 2)} ${f(y)} Tm (${s}) Tj ET`;

// 日本語の文字を 1 ビットの画像にする。items: {t, x, y(文字の下端), size(mm), bold, right}
async function textMask(items, w, h, dpi = 600) {
  const s = dpi / 25.4, cv = document.createElement('canvas');
  cv.width = Math.ceil((w * s) / 8) * 8;
  cv.height = Math.ceil(h * s);
  const g = cv.getContext('2d', { willReadFrequently: true });
  g.fillStyle = '#fff';
  g.fillRect(0, 0, cv.width, cv.height);
  g.fillStyle = '#000';
  for (const i of items) {
    g.font = `${i.bold ? 700 : 500} ${i.size * s}px "Zen Kaku Gothic New","Hiragino Sans","Yu Gothic UI","Noto Sans JP",sans-serif`;
    g.textAlign = i.right ? 'right' : 'left';
    g.fillText(i.t, i.x * s, i.y * s, (i.max || w) * s);
  }
  const px = g.getImageData(0, 0, cv.width, cv.height).data, row = cv.width / 8, bits = new Uint8Array(row * cv.height).fill(255);
  for (let y = 0, p = 0; y < cv.height; y++) for (let x = 0; x < cv.width; x++, p += 4) if (px[p] < 140) bits[y * row + (x >> 3)] &= ~(128 >> (x & 7));
  return { bits, pw: cv.width, ph: cv.height, w: cv.width / s, h: cv.height / s };
}

async function deflate(bytes) {
  try {
    const st = new Blob([bytes]).stream().pipeThrough(new CompressionStream('deflate'));
    return { data: new Uint8Array(await new Response(st).arrayBuffer()), filter: '/Filter /FlateDecode ' };
  } catch { return { data: bytes, filter: '' }; }
}

/**
 * 穴ごとの径の数字の置き場所。6mm 以上は輪の中、2mm と 4mm は輪のすぐ外の、いちばん空いている側に置く。
 * 戻り値は holes と同じ並びの { t, x(中央), y(文字の下端), size }
 */
export function holeLabels(holes) {
  const put = [];
  return holes.map((h) => {
    const r = h.d / 2, t = String(h.d);
    if (h.d >= 6) return { t, x: h.x, y: h.y + r * 0.83, size: Math.min(3.2, Math.max(2.1, h.d * 0.3)) };
    let best = null;
    for (let i = 0; i < 16; i++) { // 右下から順に調べ、ほかの穴と数字からいちばん離れるところ
      const a = Math.PI / 4 + (i * Math.PI) / 8, x = h.x + Math.cos(a) * (r + 1.15), y = h.y + Math.sin(a) * (r + 1.15);
      let room = 3;
      for (const o of holes) if (o !== h) room = Math.min(room, Math.hypot(o.x - x, o.y - y) - o.d / 2);
      for (const o of put) room = Math.min(room, Math.hypot(o[0] - x, o[1] - y) - 0.8);
      if (!best || room > best.room + 0.05) best = { room, x, y };
    }
    put.push([best.x, best.y]);
    return { t, x: best.x, y: best.y + 0.72, size: 2 };
  });
}
export const crossOf = (d) => Math.min(1.3, d * 0.15); // 中心の十字の、片側の長さ

function drawHole(h, ox, oy) {
  const c = COLORS[h.d], x = ox + h.x, y = oy + h.y, r = h.d / 2, out = [];
  if (h.d === 2) return `${rgb(c)} rg ${circle(x, y, r)} f`;
  out.push(`${rgb(c, 0.14)} rg ${rgb(c)} RG 0.35 w ${circle(x, y, r - 0.17)} B`);
  const m = crossOf(h.d);
  out.push(`0.1 0.1 0.1 RG 0.16 w ${line(x - m, y, x + m, y)} ${line(x, y - m, x, y + m)}`);
  return out.join('\n');
}

/**
 * 型紙 PDF を作る。work: { title, holes, W, H, label(ひとこと), bamboo(竹の直径mm) }
 * 戻り値は Uint8Array
 */
export async function templatePdf(work) {
  const { holes, W, H } = work, ox = (SHEET.w - W) / 2, oy = SHEET.top, foot = oy + H + 3, tl = tally(holes);
  const c = ['q', `2.834646 0 0 -2.834646 0 ${f(SHEET.h * 2.834646)} cm`, '1 J 1 j'];
  // 型紙の枠と中心線
  c.push(`0.72 0.72 0.72 RG 0.15 w ${f(ox)} ${f(oy)} ${f(W)} ${f(H)} re S`);
  c.push(`[2 2] 0 d ${line(SHEET.w / 2, oy, SHEET.w / 2, oy + H)} [] 0 d`);
  for (const y of [oy, oy + H]) { const s = y === oy ? 3 : -3; c.push(`0.35 0.35 0.35 rg ${f(SHEET.w / 2)} ${f(y + s)} m ${f(SHEET.w / 2 - 1.6)} ${f(y)} l ${f(SHEET.w / 2 + 1.6)} ${f(y)} l h f`); }
  for (const h of holes) c.push(drawHole(h, ox, oy));
  holeLabels(holes).forEach((l, i) => c.push(`${rgb(COLORS[holes[i].d])} rg ${digits(l.t, ox + l.x, oy + l.y, l.size)}`));
  // 下の欄：ドリル別の数(原寸の丸)と、縮尺を確かめる物差し
  const items = [
    { t: work.title || '竹あかりの型紙', x: 0, y: 4.4, size: 4.2, bold: 1, max: 100 },
    { t: `全部で ${holes.length} 穴${work.label ? `（${work.label}）` : ''}${work.bamboo ? `　竹の直径 ${work.bamboo}mm 用` : ''}`, x: 0, y: 8.4, size: 2.7, max: 100 },
    { t: '「実際のサイズ（100%）」で印刷し、この線が 5cm か定規で確認', x: 200, y: 4.2, size: 2.7, right: 1 },
    { t: '数字はドリルの径（mm）。十字か点の中心に刃先を当てます', x: 200, y: 13.4, size: 2.5, right: 1 },
    { t: '中央の点線を竹の正面に合わせて巻きつけます', x: 200, y: 19.5, size: 2.5, right: 1 },
  ];
  let x = 5;
  for (const { d, n } of tl) {
    const r = d / 2, cy = foot + 17;
    c.push(drawHole({ x: x + r, y: cy, d }, 0, 0));
    x += d + 1.2;
    items.push({ t: `${d}mm`, x: x - 5, y: 16.6, size: 2.4, bold: 1 }, { t: `×${n}`, x: x - 5, y: 20, size: 3, bold: 1 });
    x += 8.2;
  }
  const rx = 155, ry = foot + 9;
  c.push(`0 0 0 RG 0.3 w ${line(rx, ry, rx + 50, ry)}`);
  for (let i = 0; i <= 5; i++) c.push(line(rx + i * 10, ry - (i % 5 ? 1.2 : 2.2), rx + i * 10, ry));
  const mask = await textMask(items.filter((i) => i.size > 0.1), 200, 22);
  c.push(`q 0.08 0.08 0.08 rg ${f(mask.w)} 0 0 ${f(-mask.h)} 5 ${f(foot + mask.h)} cm /T Do Q`, 'Q');

  const enc = new TextEncoder(), body = await deflate(enc.encode(c.join('\n'))), img = await deflate(mask.bits);
  const chunks = [], at = [];
  let pos = 0;
  const put = (v) => { const b = typeof v === 'string' ? enc.encode(v) : v; chunks.push(b); pos += b.length; };
  const obj = (n, head, stream) => { at[n] = pos; put(`${n} 0 obj\n${head}\n`); if (stream) { put('stream\n'); put(stream); put('\nendstream\n'); } put('endobj\n'); };
  put('%PDF-1.7\n');
  put(new Uint8Array([37, 226, 227, 207, 211, 10]));
  obj(1, '<< /Type /Catalog /Pages 2 0 R /ViewerPreferences << /PrintScaling /None >> >>');
  obj(2, '<< /Type /Pages /Kids [3 0 R] /Count 1 >>');
  obj(3, `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595.276 841.89] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> /XObject << /T 6 0 R >> >> >>`);
  obj(4, `<< ${body.filter}/Length ${body.data.length} >>`, body.data);
  obj(5, '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>');
  obj(6, `<< /Type /XObject /Subtype /Image /Width ${mask.pw} /Height ${mask.ph} /ImageMask true /BitsPerComponent 1 ${img.filter}/Length ${img.data.length} >>`, img.data);
  const xref = pos;
  put(`xref\n0 7\n0000000000 65535 f \n${[1, 2, 3, 4, 5, 6].map((n) => String(at[n]).padStart(10, '0') + ' 00000 n \n').join('')}trailer\n<< /Size 7 /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`);
  const out = new Uint8Array(pos);
  let o = 0;
  for (const b of chunks) { out.set(b, o); o += b.length; }
  return out;
}
