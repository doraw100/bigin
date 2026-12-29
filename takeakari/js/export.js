// 書き出し：A4 の型紙を画像(PNG)と SVG にする。PDF は pdf.js

import { COLORS, SHEET, holeLabels, crossOf } from './pdf.js';
import { tally } from './engine.js';

const FONT = '"Zen Kaku Gothic New","Hiragino Sans","Yu Gothic UI","Noto Sans JP",sans-serif';

/** A4 の型紙を canvas に描く。300dpi なら 2480×3508 画素で、原寸で印刷できる */
export function sheetCanvas(work, dpi = 300) {
  const { holes, W, H } = work, s = dpi / 25.4, cv = document.createElement('canvas'), ox = (SHEET.w - W) / 2, oy = SHEET.top, foot = oy + H + 3;
  cv.width = Math.round(SHEET.w * s); cv.height = Math.round(SHEET.h * s);
  const g = cv.getContext('2d');
  g.fillStyle = '#fff'; g.fillRect(0, 0, cv.width, cv.height);
  g.scale(s, s);
  const line = (a, b, c, d, w, col) => { g.strokeStyle = col; g.lineWidth = w; g.beginPath(); g.moveTo(a, b); g.lineTo(c, d); g.stroke(); };
  const text = (t, x, y, size, { bold, right, center, color = '#141414', max } = {}) => { g.fillStyle = color; g.font = `${bold ? 700 : 500} ${size}px ${FONT}`; g.textAlign = right ? 'right' : center ? 'center' : 'left'; g.fillText(t, x, y, max); };
  const hole = (x, y, d) => {
    const c = COLORS[d], r = d / 2;
    g.beginPath(); g.arc(x, y, d === 2 ? r : r - 0.17, 0, 7);
    if (d === 2) { g.fillStyle = c; g.fill(); return; }
    g.fillStyle = c + '24'; g.fill(); g.strokeStyle = c; g.lineWidth = 0.35; g.stroke();
    const m = crossOf(d);
    line(x - m, y, x + m, y, 0.16, '#1a1a1a'); line(x, y - m, x, y + m, 0.16, '#1a1a1a');
  };
  g.strokeStyle = '#b8b8b8'; g.lineWidth = 0.15; g.strokeRect(ox, oy, W, H);
  g.setLineDash([2, 2]); line(SHEET.w / 2, oy, SHEET.w / 2, oy + H, 0.15, '#b8b8b8'); g.setLineDash([]);
  for (const h of holes) hole(ox + h.x, oy + h.y, h.d);
  holeLabels(holes).forEach((l, i) => text(l.t, ox + l.x, oy + l.y, l.size, { bold: 1, center: 1, color: COLORS[holes[i].d] }));
  text(work.title || '竹あかりの型紙', 5, foot + 4.4, 4.2, { bold: 1, max: 100 });
  text(`全部で ${holes.length} 穴${work.label ? `（${work.label}）` : ''}${work.bamboo ? `　竹の直径 ${work.bamboo}mm 用` : ''}`, 5, foot + 8.4, 2.7, { max: 100 });
  text('原寸で印刷し、この線が 5cm か定規で確認', 205, foot + 4.2, 2.7, { right: 1 });
  text('数字はドリルの径（mm）。十字か点の中心に刃先を当てます', 205, foot + 13.4, 2.5, { right: 1 });
  let x = 5;
  for (const { d, n } of tally(holes)) { hole(x + d / 2, foot + 17, d); x += d + 1.2; text(`${d}mm`, x, foot + 16.6, 2.4, { bold: 1 }); text(`×${n}`, x, foot + 20, 3, { bold: 1 }); x += 8.2; }
  line(155, foot + 9, 205, foot + 9, 0.3, '#000');
  for (let i = 0; i <= 5; i++) line(155 + i * 10, foot + 9 - (i % 5 ? 1.2 : 2.2), 155 + i * 10, foot + 9, 0.3, '#000');
  return cv;
}

/** 図案だけの SVG(単位は mm)。レーザー加工やお絵かきソフト用 */
export function sheetSvg({ holes, W, H }) {
  const groups = tally(holes).map(({ d }) => `<g id="d${d}" fill="none" stroke="${COLORS[d]}" stroke-width="0.2">${holes.filter((h) => h.d === d).map((h) => `<circle cx="${h.x}" cy="${h.y}" r="${d / 2}"/>`).join('')}</g>`);
  return `<?xml version="1.0" encoding="UTF-8"?>\n<svg xmlns="http://www.w3.org/2000/svg" width="${W}mm" height="${H}mm" viewBox="0 0 ${W} ${H}">\n${groups.join('\n')}\n</svg>\n`;
}

const safe = (name) => (name || '竹あかり').replace(/[\\/:*?"<>|\u0000-\u001f]/g, ' ').trim().slice(0, 40) || '竹あかり';

/** ファイルを手渡す。Claude の画面の中では downloads 機能、それ以外では普通のダウンロードを使う */
export async function saveFile(name, ext, data) {
  const filename = `${safe(name)}.${ext}`;
  if (window.claude?.use) {
    const d = await window.claude.use('downloads');
    if (!d) throw { code: 'unavailable' };
    return d.save({ filename, data });
  }
  const a = document.createElement('a'), u = URL.createObjectURL(data instanceof Blob ? data : new Blob([data]));
  a.href = u; a.download = filename; document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(u), 10000);
  return { status: 'saved' };
}
export const saveSorry = (e) => (e?.code === 'declined' ? '' : e?.code === 'rate_limited' ? '保存の確認画面がすでに開いています。そちらを閉じてから押してください。' : e?.code === 'host_unavailable' ? 'このアプリからは保存できません。ブラウザかパソコンで開いてお試しください。' : 'この画面では保存できませんでした。ブラウザで開き直してお試しください。');
