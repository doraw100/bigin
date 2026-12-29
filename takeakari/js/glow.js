// あかりの絵を 2D で描く(一覧の小さな絵、WebGL が使えないときの代わり、画像の書き出し用)

// 光の色。core=穴の中心, mid=まわり, halo=にじみ, wall=竹の内側の照り返し
export const LIGHTS = {
  candle: { label: 'ろうそく', core: [255, 238, 196], mid: [255, 186, 84], halo: [255, 122, 28], flicker: 1 },
  bulb: { label: '電球色', core: [255, 246, 226], mid: [255, 214, 140], halo: [255, 160, 74], flicker: 0 },
  white: { label: '白', core: [250, 253, 255], mid: [205, 228, 255], halo: [120, 170, 235], flicker: 0 },
  rainbow: { label: '虹色', core: [255, 255, 255], mid: [255, 200, 200], halo: [255, 120, 120], flicker: 0, hue: 1 },
};
const rgba = (c, a = 1) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${a})`;

// 色相 h(0〜1) の明るい色
function hue(h, s, l) {
  const f = (n) => { const k = (n + h * 12) % 12; return Math.round(255 * (l - s * Math.min(l, 1 - l) * Math.max(-1, Math.min(k - 3, 9 - k, 1)))); };
  return [f(0), f(8), f(4)];
}
// 虹色のときは高さによって色が変わる
export function lightAt(name, t) {
  const L = LIGHTS[name] || LIGHTS.candle;
  return L.hue ? { ...L, core: hue(t, 1, 0.9), mid: hue(t, 1, 0.68), halo: hue(t, 0.95, 0.5) } : L;
}

const sprites = new Map();
function sprite(c) {
  const key = c.join();
  let s = sprites.get(key);
  if (s) return s;
  s = document.createElement('canvas');
  s.width = s.height = 128;
  const g = s.getContext('2d'), r = g.createRadialGradient(64, 64, 0, 64, 64, 64);
  for (let i = 0; i <= 10; i++) r.addColorStop(i / 10, rgba(c, Math.pow(1 - i / 10, 2.4)));
  g.fillStyle = r;
  g.fillRect(0, 0, 128, 128);
  if (sprites.size > 60) sprites.clear();
  sprites.set(key, s);
  return s;
}

// 穴 1 つ分の光。b=明るさ、rx,ry=見た目の半径(px)
function spot(g, x, y, rx, ry, L, b, k) {
  const h = ry * 2.1 + 3.2 * k;
  g.globalCompositeOperation = 'lighter';
  g.globalAlpha = 0.62 * b;
  g.drawImage(sprite(L.halo), x - h * (0.55 + 0.45 * rx / ry), y - h, 2 * h * (0.55 + 0.45 * rx / ry), 2 * h);
  g.globalCompositeOperation = 'source-over';
  g.globalAlpha = 1;
  const c = g.createRadialGradient(x, y, 0, x, y, ry);
  const m = (a, p) => rgba(a.map((v, i) => v * p + [24, 12, 4][i] * (1 - p)));
  const p = Math.min(1, 0.3 + b * 0.8);
  c.addColorStop(0, m(L.core, p));
  c.addColorStop(0.5, m(L.core.map((v, i) => (v * 2 + L.mid[i]) / 3), p));
  c.addColorStop(0.84, m(L.mid, p));
  c.addColorStop(1, m(L.mid.map((v, i) => (v + L.halo[i]) / 2), p));
  g.fillStyle = c;
  g.beginPath();
  g.ellipse(x, y, Math.max(0.4, rx), ry, 0, 0, 7);
  g.fill();
}

/** 平らに広げた絵。枠いっぱいに描く。fit: 図案のまわり(mm)だけを大きく見せる、room: 少なくともこの大きさ({w,h})が入る縮尺にする */
export function drawFlat(cv, { holes, W, H, light = 'candle', bg = '#141a12', fit = 0, room }) {
  const g = cv.getContext('2d'), w = cv.width, h = cv.height;
  let x0 = 0, y0 = 0, x1 = W, y1 = H;
  if (fit && holes.length) {
    x0 = Math.min(...holes.map((o) => o.x - o.d)) - fit; x1 = Math.max(...holes.map((o) => o.x + o.d)) + fit;
    y0 = Math.min(...holes.map((o) => o.y - o.d)) - fit; y1 = Math.max(...holes.map((o) => o.y + o.d)) + fit;
  }
  const k = Math.min(w / Math.max(x1 - x0, room?.w || 0), h / Math.max(y1 - y0, room?.h || 0)), ox = w / 2 - ((x0 + x1) / 2) * k, oy = h / 2 - ((y0 + y1) / 2) * k;
  g.globalCompositeOperation = 'source-over';
  g.globalAlpha = 1;
  g.clearRect(0, 0, w, h);
  if (bg) { g.fillStyle = bg; g.fillRect(0, 0, w, h); }
  for (const o of holes) spot(g, ox + o.x * k, oy + o.y * k, (o.d / 2) * k, (o.d / 2) * k, lightAt(light, o.y / H), 0.95, k);
}

function rnd(seed) { return () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; }; }

/** 竹に巻いて、正面から見た絵。dia=竹の直径(mm)、turn=回した角度(ラジアン)、power=明るさ */
export function drawBamboo(cv, { holes, W, H, dia = 100, turn = 0, light = 'candle', power = 1, floor = true }) {
  const g = cv.getContext('2d'), w = cv.width, h = cv.height, R = dia / 2, cut = R * 0.72, foot = 34, head = 20;
  const k = Math.min((h * 0.95) / (H + cut * 2 + foot + head), (w * 0.8) / dia), cx = w / 2, L0 = lightAt(light, 0.6);
  const top = (h - (H + foot + head + cut * 2) * k) / 2 + cut * k, y0 = top + (cut + head) * k, base = y0 + (H + foot) * k, r = R * k;
  g.globalCompositeOperation = 'source-over';
  g.globalAlpha = 1;
  const sky = g.createLinearGradient(0, 0, 0, h);
  sky.addColorStop(0, '#060a0b'); sky.addColorStop(0.7, '#0b1211'); sky.addColorStop(1, '#0a0d0a');
  g.fillStyle = sky;
  g.fillRect(0, 0, w, h);
  if (floor) { // 足もとの明かり
    g.save();
    g.translate(cx, base - 2 * k); g.scale(1, 0.24);
    const p = g.createRadialGradient(0, 0, r * 0.6, 0, 0, r * 4.2);
    p.addColorStop(0, rgba(L0.halo, 0.42 * power)); p.addColorStop(0.35, rgba(L0.halo, 0.15 * power)); p.addColorStop(1, rgba(L0.halo, 0));
    g.fillStyle = p;
    g.fillRect(-r * 5, -r * 5, r * 10, r * 10);
    g.restore();
  }
  // 胴
  const body = () => { g.beginPath(); g.moveTo(cx - r, top); g.lineTo(cx - r, base); g.ellipse(cx, base, r, r * 0.16, 0, Math.PI, 0, true); g.lineTo(cx + r, top); g.ellipse(cx, top, r, cut * k, 0, 0, Math.PI, false); g.closePath(); };
  const skin = g.createLinearGradient(cx - r, 0, cx + r, 0);
  for (const [p, c] of [[0, '#0c110b'], [0.12, '#1b2418'], [0.38, '#333c26'], [0.6, '#2f3823'], [0.88, '#192116'], [1, '#0a0e09']]) skin.addColorStop(p, c);
  body();
  g.fillStyle = skin;
  g.fill();
  g.save();
  body(); g.clip();
  const q = rnd(77); // たての繊維
  for (let i = 0; i < 70; i++) { const a = (q() - 0.5) * Math.PI, x = cx + r * Math.sin(a); g.fillStyle = q() > 0.5 ? 'rgba(180,190,130,.035)' : 'rgba(0,0,0,.10)'; g.fillRect(x, top, Math.max(0.6, (0.3 + q()) * k * Math.cos(a)), base - top); }
  for (const y of [y0 - 9 * k, y0 + (H + 11) * k]) { // 節
    for (const [o, c, t] of [[0, 'rgba(0,0,0,.5)', 2.2], [1.7, 'rgba(196,204,150,.22)', 1.2], [3.4, 'rgba(0,0,0,.34)', 1.6]]) { g.strokeStyle = c; g.lineWidth = t * k; g.beginPath(); g.ellipse(cx, y + o * k, r, r * 0.07, 0, 0, Math.PI); g.stroke(); }
  }
  g.restore();
  // 斜めに切った口：内側が下から照らされる
  g.save();
  g.beginPath(); g.ellipse(cx, top, r, cut * k, 0, 0, 7);
  g.fillStyle = '#a08a5c'; g.fill();
  const rim = g.createLinearGradient(0, top - cut * k, 0, top + cut * k);
  rim.addColorStop(0, 'rgba(14,14,8,.86)'); rim.addColorStop(1, 'rgba(24,18,8,.42)');
  g.fillStyle = rim; g.fill();
  g.beginPath(); g.ellipse(cx, top, r - 7 * k, (cut - 7) * k, 0, 0, 7); g.clip();
  const inn = g.createLinearGradient(0, top - cut * k, 0, top + cut * k);
  inn.addColorStop(0, '#0e0905'); inn.addColorStop(0.4, rgba(L0.halo.map((v) => v * 0.2 * power))); inn.addColorStop(0.8, rgba(L0.halo.map((v) => v * 0.55 * power))); inn.addColorStop(1, rgba(L0.mid.map((v) => v * 0.8 * power)));
  g.fillStyle = '#140d06'; g.fillRect(cx - r, top - cut * k, 2 * r, 2 * cut * k);
  g.fillStyle = inn; g.fillRect(cx - r, top - cut * k, 2 * r, 2 * cut * k);
  g.restore();
  // 穴
  const list = [];
  for (const o of holes) { const a = (o.x - W / 2) / R + turn, c = Math.cos(a); if (c > 0.03) list.push([o, Math.sin(a), c]); }
  list.sort((a, b) => a[2] - b[2]);
  for (const [o, s, c] of list) spot(g, cx + r * s, y0 + o.y * k, (o.d / 2) * k * c, (o.d / 2) * k, lightAt(light, o.y / H), (0.22 + 0.78 * c) * power * (0.9 + 0.1 * (o.y / H)), k);
  g.globalAlpha = 1;
  g.globalCompositeOperation = 'source-over';
}
