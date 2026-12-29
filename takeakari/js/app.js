// 画面のまとめ役。押されたことを図案(work.js)に伝え、舞台(scene.js / sheet.js)と操作欄を描き直す

import { MIN_GAP, CAP_MIN, CAP_MAX, CAP_STEP, CAP_FIRST, check, tally } from './engine.js';
import { W, H, makeWork, build, boxOf, fullBox, frontWidth, fitFront, sizeRange, changeHole, moveHole, removeHole, addHole, remember, undo, redo, revive, widen, health, broken, remedies, fewest } from './work.js';
import { Scene } from './scene.js';
import { Sheet } from './sheet.js';
import { LIGHTS, drawFlat, drawBamboo } from './glow.js';
import { SAMPLES } from './samples.js';
import { DIRECTIONS, REDRAWS, POLISH, designPrompt, againNote, revisePrompt, draw, sorry, gone } from './ai.js';
import { maskOf, thickness, traceParts, readImage, sizedSvg, textImage, dotText } from './trace.js';
import { templatePdf, COLORS } from './pdf.js';
import { sheetCanvas, sheetSvg, saveFile, saveSorry } from './export.js';
import { openShelf, arrange, groupsOf, freshId } from './store.js';
import { SIZES, guideHoles, guideText, fitSizes } from './guide.js';
import { ideasFor } from './ideas.js';

const $ = (id) => document.getElementById(id);
const el = (name, at = {}, ...kids) => { // 文字はすべて文字として入れる(タグとして読ませない)
  const e = document.createElement(name);
  for (const [k, v] of Object.entries(at)) if (k.startsWith('on')) e.addEventListener(k.slice(2), v); else if (v !== false && v != null) e.setAttribute(k, v === true ? '' : v);
  e.append(...kids);
  return e;
};
const toast = (t) => { $('toast').textContent = t; $('toast').hidden = false; clearTimeout(toast.timer); toast.timer = setTimeout(() => { $('toast').hidden = true; }, 2600); };
const say = (t) => { toast(t); $('say').textContent = ''; setTimeout(() => { $('say').textContent = t; }, 60); }; // 短い知らせ。画面の下にしばらく出し、読み上げもする
const inClaude = !!window.claude?.use;

// 画面の状態。works = いま並んでいる案、prev = ひとつ前に並んでいた案
const S = { tab: 'word', view: 'light', dia: 100, light: 'candle', works: [], cur: 0, prev: null, making: false, follow: false, live: null };
const now = () => S.works[S.cur];

const wanted = () => ({ cap: +$('many').value, hole: document.querySelector('[name=hole]:checked')?.value || 'mixed' }); // これから作る図案の、穴の数の上限と穴の大きさ

/* ---------- 画面の切りかえとポップアップ ---------- */

const PAGES = ['home', 'make', 'work', 'shelf'];
/** 画面を切りかえる。戻るボタンでも前の画面に戻れるように、履歴に残す */
function go(page, keep = true) {
  shut();
  if (document.body.dataset.page === page) { scrollTo(0, 0); return; }
  document.body.dataset.page = page;
  scene.sway = page === 'home'; scene.phase = 0;
  if (page === 'home' && !S.show) pickShow();
  if (page === 'work' && keep) faceFront();
  for (const b of document.querySelectorAll('[data-go]')) if (b.dataset.go === page) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
  if (keep) try { history.pushState({ page }, ''); } catch { /* 履歴が使えない画面では、切りかえだけ */ }
  scrollTo(0, 0); scene.dirty = true; scene.wake(); paint();
}
addEventListener('popstate', (e) => go(PAGES.includes(e.state?.page) ? e.state.page : 'home', false));
for (const b of document.querySelectorAll('[data-go]')) b.addEventListener('click', () => go(b.dataset.go));

let opener = null; // ポップアップを開いたボタン
const FULL = ['d-guide', 'd-save', 'd-keep', 'd-tidy']; // うしろを暗くするもの。ほかは、竹を見ながら使う
function shut() { document.querySelectorAll('dialog[open]').forEach((d) => d.close()); }
function pop(id, by) {
  shut();
  const d = $(id); opener = by;
  if (id === 'd-guide') paintCompare();
  if (FULL.includes(id)) { d.showModal(); return; }
  d.show();
  document.body.dataset.sheet = id; if (id === 'd-knobs') paintFewest(now()); fitSheet(); scrollTo(0, 0);
}
const fitSheet = () => { const d = document.querySelector('dialog[open]'); if (d) document.body.style.setProperty('--sheet', `${d.offsetHeight}px`); };
for (const b of document.querySelectorAll('[data-open]')) b.addEventListener('click', () => pop(b.dataset.open, b));
for (const d of document.querySelectorAll('dialog')) {
  d.querySelector('.shut').addEventListener('click', () => d.close());
  d.addEventListener('close', () => { delete document.body.dataset.sheet; if (opener?.offsetParent && d.contains(document.activeElement) || document.activeElement === document.body) opener?.focus({ preventScroll: true }); opener = null; });
  d.addEventListener('click', (e) => { if (e.target === d && FULL.includes(d.id)) { const r = d.getBoundingClientRect(); if (e.clientY < r.top || e.clientY > r.bottom || e.clientX < r.left || e.clientX > r.right) d.close(); } }); // 外側を押したら閉じる
}
addEventListener('keydown', (e) => { if (e.key === 'Escape') shut(); });

/* ---------- 舞台 ---------- */

const scene = new Scene($('lamp'));
const edit = (f) => { const w = now(); if (w.ctl) return; remember(w); f(w); paint(); };
const sheet = new Sheet($('mat'), $('bar'), {
  change: (i, d) => edit((w) => changeHole(w, i, d)),
  move: (i, x, y) => edit((w) => moveHole(w, i, x, y)),
  remove: (i) => edit((w) => removeHole(w, i)),
  add: (x, y, d) => edit((w) => addHole(w, x, y, d)),
});

let turned = false; // 一度でも回したか(回し方の案内を消す)
{ // 竹を回す
  const box = $('lampbox');
  let x = 0, t = 0;
  const step = () => 1 / (box.clientHeight * 0.17);
  const move = (e) => {
    const a = (e.clientX - x) * step();
    scene.turn += a; scene.dirty = true;
    scene.vel = scene.still ? 0 : scene.vel * 0.6 + (a / Math.max(0.008, (e.timeStamp - t) / 1000)) * 0.4;
    x = e.clientX; t = e.timeStamp;
    turned ||= Math.abs(scene.turn) > 0.2;
  };
  const end = (e) => { scene.drag = false; scene.rest = 3; if (e.timeStamp - t > 90) scene.vel = 0; for (const [k, f] of [['pointermove', move], ['pointerup', end], ['pointercancel', end]]) box.removeEventListener(k, f); scene.wake(); };
  box.addEventListener('pointerdown', (e) => {
    if (e.button) return;
    x = e.clientX; t = e.timeStamp; scene.drag = true; scene.aim = null; scene.vel = 0;
    box.setPointerCapture(e.pointerId);
    for (const [k, f] of [['pointermove', move], ['pointerup', end], ['pointercancel', end]]) box.addEventListener(k, f);
    scene.wake();
  });
  box.addEventListener('keydown', (e) => { const d = { ArrowLeft: -0.3, ArrowRight: 0.3 }[e.key]; if (d) { e.preventDefault(); scene.face((scene.aim ?? scene.turn) + d); } });
}
const faceFront = () => { scene.turn = Math.atan2(Math.sin(scene.turn), Math.cos(scene.turn)); scene.face(0); };

/* ---------- 描き直し ---------- */

let queued = 0, shown = null;
const paint = () => { queued ||= requestAnimationFrame(() => { queued = 0; if (!S.works.length) return; paintLive(); paintStage(); paintStrip(); paintNote(); paintWork(); }); };

// 写真や文字から作っている間は、スマホの「つくる」画面にも 3 案の小さな絵を出す
/** 穴の数のバーの横に、いま実際にあいている数と上限を並べて出す。n がなければ上限だけ */
function countOut(id, cap, n) {
  $(`${id}out`).replaceChildren(...(n ? [el('b', {}, `いま${n}穴`), `／上限${cap}穴`] : [`上限${cap}穴`]));
  $(id).setAttribute('aria-valuetext', n ? `上限${cap}穴、いま${n}穴` : `上限${cap}穴`);
}
const paintMany = () => countOut('many', wanted().cap, S.tab !== 'word' && S.live === S.works ? now().holes.length : 0); // 写真や文字からの図案は、つくる画面でもすぐに並ぶ
function paintLive() { paintMany(); const live = S.tab !== 'word' && S.live === S.works; document.body.toggleAttribute('data-live', live); $('look').hidden = !live; }
const DARK = { title: '', holes: [], undo: [], redo: [] }; // 作品棚を開くまでの、まだ灯っていない竹
function paintStage() {
  const home = document.body.dataset.page === 'home', w = home ? S.show || DARK : now(), light = home || S.view === 'light', o = scene.o, dia = home && S.show ? S.show.dia : S.dia, glow = home && S.show ? S.show.light : S.light;
  if (home) paintHero();
  $('lampbox').hidden = !light; $('mat').hidden = light;
  $('see-light').setAttribute('aria-pressed', light); $('see-sheet').setAttribute('aria-pressed', !light);
  $('front').hidden = !light;
  $('tip').textContent = light ? (turned ? '' : '横になぞると回ります') : sheet.sel ? '' : '穴を押すと直せます'; $('tip').classList.toggle('up', !light);
  for (const id of ['undo', 'redo', 'zoom']) $(id).hidden = light;
  $('undo').disabled = !w.undo.length || !!w.ctl; $('redo').disabled = !w.redo.length || !!w.ctl;
  $('zoom').textContent = sheet.zoom > 1 ? '全体' : '拡大';
  $('name').textContent = light ? w.title : ''; $('name').style.setProperty('--n', Math.max(5, [...w.title].length));
  if (o.holes !== w.holes || o.dia !== dia || o.light !== glow) {
    if (shown !== w) scene.relight();
    scene.instant = shown === w && w.state !== 'drawing'; // 案を切りかえたときと Claude が描いている間だけ、ひとつずつ灯す
    scene.set({ holes: w.holes, W, H, dia, light: glow });
    scene.instant = false;
  }
  if (shown !== w) sheet.sel = null;
  if (!light) sheet.show({ holes: w.holes, W, H, cap: w.cap, gap: w.gap }); else if (sheet.sel) sheet.pick(null);
  $('lampbox').setAttribute('aria-label', `竹あかりの立体の絵。${w.title || '図案'}、穴は${w.holes.length}個。左右の矢印キーで回せます`);
  shown = w;
}

/* ---------- ホーム：作品棚から選んだ一点を灯す ---------- */

let deck = []; // これから見せる作品の順番(混ぜたもの)
const shows = () => (stock.length ? stock.map((o) => ({ ...o, from: 'shelf' })) : SHOWN.map((w, i) => ({ ...w, dia: 100, light: 'candle', from: 'sample', i })));
/** 次に見せる一点を選ぶ。ひと回りするまで、同じ作品は出さない */
function pickShow() {
  if (!stocked) return; // 作品棚を読んでいる間は、灯さずに待つ
  if (!deck.length) deck = shows().map((o) => [Math.random(), o]).sort((a, b) => a[0] - b[0]).map((p) => p[1]).filter((o, i, a) => a.length < 2 || i || o.id !== S.show?.id || o.i !== S.show?.i);
  const o = deck.shift();
  S.show = o ? { ...o, undo: [], redo: [] } : null; paint();
}
function paintHero() {
  const o = S.show;
  $('heroline').textContent = !o ? '作品棚を開いています' : o.from === 'work' ? `いまの図案「${o.title || '無題'}」・${o.holes.length}穴` : `${o.from === 'shelf' ? '作品棚から' : '見本から'}「${o.title}」・${o.holes.length}穴`;
  $('heroopen').hidden = !o; $('heroopen').textContent = o?.from === 'work' ? '図案の画面へ戻る' : 'この図案を開く';
  $('heronext').hidden = !o || shows().length < 2;
}
$('heronext').addEventListener('click', () => { faceFront(); scene.phase = 0; pickShow(); });
$('heroopen').addEventListener('click', () => {
  const o = S.show;
  if (o.from === 'shelf') openWork(o);
  else if (o.from === 'sample' && !S.works[o.i]?.sample) { replaceWorks(SHOWN.map((w) => ({ ...w, undo: [], redo: [] }))); S.cur = o.i; go('work'); } else { if (o.from === 'sample') S.cur = o.i; go('work'); }
});
$('gaze').addEventListener('click', () => { S.show = { ...now(), dia: S.dia, light: S.light, from: 'work' }; deck = []; S.view = 'light'; go('home'); });

const thumbs = new WeakMap(); // 小さな絵は、穴が変わったときだけ描き直す
const WAITING = [-1, 0, 1].map((i) => ({ x: W / 2 + i * 26, y: H / 2, d: 10 })), NONE = []; // まだ穴のない案は、3 つの点で「考え中」を表す。届かなかった案は空のまま
function paintStrip() {
  const box = $('strip'), list = S.works, back = S.prev && !S.making;
  if (box.childElementCount !== list.length + (back ? 1 : 0) || box.dataset.back !== String(!!back)) {
    box.dataset.back = !!back;
    box.replaceChildren(...list.map((_, i) => el('button', { type: 'button', role: 'tab', id: `case${i}`, onclick: () => choose(i), onkeydown: (e) => { const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (d) { e.preventDefault(); choose((S.cur + d + S.works.length) % S.works.length); $(`case${S.cur}`).focus(); } } }, el('canvas', { 'aria-hidden': 'true' }), el('span'))));
    if (back) box.append(el('button', { type: 'button', class: 'back', id: 'back', onclick: swapBack }, '前の案に戻す'));
  }
  list.forEach((w, i) => {
    const b = $(`case${i}`), cv = b.firstChild, on = i === S.cur, r = cv.getBoundingClientRect(), k = Math.min(2, devicePixelRatio || 1), cw = Math.round(r.width * k), ch = Math.round(r.height * k);
    b.setAttribute('aria-selected', on); b.tabIndex = on ? 0 : -1;
    b.classList.toggle('busy', !!w.ctl);
    b.lastChild.textContent = w.state === 'thinking' && !w.holes.length ? '考え中' : (!w.ctl && broken(w) ? 'くずれ・' : '') + (w.label || w.title || `案${i + 1}`);
    const was = thumbs.get(cv), holes = w.holes.length ? w.holes : w.ctl ? WAITING : NONE;
    if (cw && (was?.holes !== holes || was.light !== S.light || cv.width !== cw || cv.height !== ch)) { cv.width = cw; cv.height = ch; drawFlat(cv, { holes, W, H, light: S.light, bg: '#0a1412', fit: w.holes.length > 8 ? 8 : 0, room: w.size < 100 ? fullBox(w) : null }); thumbs.set(cv, { holes, light: S.light }); }
  });
}
function choose(i) { S.cur = i; S.follow = false; paint(); if (document.body.dataset.page === 'make' && innerWidth < 680) go('work'); }
function swapBack() { const p = S.prev; S.prev = { works: S.works, cur: S.cur }; S.works = p.works; S.cur = p.cur; S.live = null; paint(); }
function replaceWorks(works) { S.prev = { works: S.works, cur: S.cur }; S.works = works; S.cur = 0; }

let clock = 0;
function paintNote() {
  const w = now(), busy = !!w.ctl;
  $('note').hidden = !busy && !w.note;
  $('notetext').textContent = busy ? (w.state === 'drawing' ? `穴を並べています（${w.holes.length}穴）` : w.wait) : w.note;
  $('notetime').textContent = busy ? `${Math.floor((performance.now() - w.t0) / 1000)}秒` : '';
  $('stop').hidden = !busy; $('again').hidden = busy || w.state !== 'error' || !w.again; $('hush').hidden = busy || w.state === 'error';
  const any = S.works.some((o) => o.ctl);
  document.querySelector('nav [data-go=work]').classList.toggle('busy', any);
  if (any && !clock) clock = setInterval(paintNote, 1000); else if (!any && clock) { clearInterval(clock); clock = 0; }
}

const put = (id, v) => { const e = $(id); if (document.activeElement !== e && e.value !== String(v)) e.value = v; };
function paintWork() {
  const w = now(), n = w.holes.length, busy = !!w.ctl, cap = w.cap, b = boxOf(w.holes), front = frontWidth(S.dia), round = Math.round(Math.PI * S.dia);
  put('title', w.title); $('workhead').textContent = w.sample && !w.undo.length ? '見本の図案' : 'いまの図案';
  $('idea').textContent = w.idea; $('idea').hidden = !w.idea;
  $('total').textContent = n; $('cap').textContent = `穴は${n}個（上限${cap}個）`;
  const list = tally(w.holes);
  if (sheet.only && !list.some((t) => t.d === sheet.only)) sheet.only = 0;
  $('drills').replaceChildren(...list.map(({ d, n: m }) => el('li', {}, el('button', { type: 'button', style: `--c:${COLORS[d]};--d:${d}`, 'aria-pressed': String(sheet.only === d), 'aria-label': `${d}mmの穴が${m}個`, onclick: () => only(d) }, el('i'), el('span', {}, `${d}mm`), el('b', {}, m)))));
  $('drillhint').hidden = !n;
  const bad = check(w.holes, { W, H, cap, minGap: w.gap }).length, hurt = !busy && broken(w), less = w.dropped && !busy && !hurt;
  $('warn').hidden = !(bad || less);
  $('warn').textContent = bad ? '近すぎる穴か、多すぎる穴があります。「図案の大きさ」を動かすと並べ直します。' : w.whole ? `${cap}穴では間隔を広げても全体が入らないため、後ろの部品を${w.dropped}個省きました。穴の数を増やすと戻ります。` : `穴の数に収めるため、後ろの部品を${w.dropped}個省きました。「大きさと穴」で穴の数を動かすと、省かずに間隔を広げて並べ直します。`;
  paintHurt(w, busy); paintFewest(w);
  $('knobs').disabled = busy || !n;
  $('narrow').hidden = w.gap >= MIN_GAP;
  for (const id of ['pdf', 'png', 'svg', 'photoout', 'keep', 'saver', 'byhand', 'send', 'polish']) $(id).disabled = busy || !n;
  $('another').hidden = !w.again || w.state === 'error'; $('another').disabled = busy;
  const held = shelf ? !!kin(w) : !!w.sid, same = held && w.kept === w.holes && w.keptTitle === w.title;
  $('keep').textContent = same ? '作品棚に入れました' : held ? '作品棚を更新する' : '作品棚に入れる';
  if (same) $('keep').disabled = true;
  if (n) { const [lo, hi] = sizeRange(w); $('size').min = lo; $('size').max = hi; }
  $('size').value = w.size;
  $('sizeout').textContent = n ? `幅${Math.round(b.w)}×高さ${Math.round(b.h)}mm` : '';
  $('dia').value = S.dia; $('diaout').textContent = `${S.dia}mm`;
  $('wide').textContent = !n ? '' : b.w > round - 6 ? `直径${S.dia}mmの竹は、ひと回りが${round}mmです。この図案では左右の端が重なるので、小さくするか太い竹をお使いください。` : b.w > front ? `直径${S.dia}mmの竹で、正面から一度に見えるのは約${front}mmです。図案の左右は横へ回り込みます。` : `直径${S.dia}mmの竹なら、図案の全体が正面から見えます。`;
  $('fit').hidden = !n || b.w <= front + 1;
  for (const r of document.getElementsByName('bore')) r.checked = +r.value === w.bore;
  $('many2').value = cap; countOut('many2', cap, n);
  for (const r of document.getElementsByName('light')) r.checked = r.value === S.light;
  $('go').textContent = S.making ? '止める' : S.tab === 'photo' ? 'Claudeに描き起こしてもらう' : $('motif').value.trim() ? '図案を3つ考えてもらう' : 'おまかせで3つ考えてもらう';
  $('go').classList.toggle('main', !S.making);
}
/** 穴の数のバーの下に、どこまで減らせるかの目安を出す */
function paintFewest(w) {
  const key = [w.parts, w.size, w.bore, w.gap, w.center, w.fixed, w.erase], old = paintFewest.key;
  if (document.body.dataset.sheet !== 'd-knobs' || w.ctl || !w.holes.length || old && key.every((v, i) => v === old[i])) return;
  paintFewest.key = null; $('fewest').textContent = '減らすときは、部品を省かずに間隔を広げます。';
  clearTimeout(paintFewest.timer);
  paintFewest.timer = setTimeout(() => { if (w !== now() || w.ctl) return; paintFewest.key = key; const n = fewest(w); $('fewest').textContent = n < w.holes.length ? `減らすときは、部品を省かずに間隔を広げます。この図案の形が読めるのは、${n}穴くらいまでです。` : '減らすときは、部品を省かずに間隔を広げます。この図案は、いまより減らすと形が読みにくくなります。'; }, 400);
}
/** 形がくずれた図案では、そう伝えて、直る設定を提案する */
function paintHurt(w, busy) {
  const hurt = !busy && broken(w), box = $('hurt');
  box.hidden = $('hurt2').hidden = !hurt;
  if (!hurt) { box.of = null; return; }
  const part = `主役の輪郭の約${Math.max(1, Math.round((1 - health(w)) * 10))}割が欠けて`, text = health(w) < 0.6 ? `形がくずれています。${part}いて、このままでは何の絵か伝わりません。` : `形がくずれているかもしれません。${part}います。`;
  $('hurttext').textContent = $('hurt2').textContent = text;
  if (box.of === w.holes) return;
  box.of = w.holes; $('cures').replaceChildren(); $('hurtnext').textContent = '直せる設定を調べています。';
  clearTimeout(paintHurt.timer);
  paintHurt.timer = setTimeout(() => { // つまみを動かしている間は、調べるのを待つ
    if (box.of !== w.holes) return;
    const list = remedies(w).map(({ text: t, set }) => el('button', { type: 'button', onclick: () => { edit((q) => build(Object.assign(q, set))); say('設定を変えて並べ直しました'); } }, t));
    if (w.again) list.push(el('button', { type: 'button', onclick: () => $('another').click() }, 'Claudeに描き直してもらう'));
    list.push(el('button', { type: 'button', onclick: () => { w.fine = w.holes; paint(); } }, 'このままでよい'));
    $('hurtnext').textContent = list.length > 1 ? '次のどれかで直せます。' : '題材を単純にするか、穴の数を増やして作り直してください。';
    $('cures').replaceChildren(...list);
  }, 350);
}
function only(d) { const on = sheet.highlight(d); if (on) see('sheet'); else paint(); }
function see(v) { S.view = v; paint(); if (v === 'sheet') requestAnimationFrame(paintStage); }

/* ---------- Claude に頼む ---------- */

let ask = null;
const asking = inClaude ? window.claude.use('sample').catch(() => null).then((f) => { ask = f; if (!f) noClaude(); return f; }) : Promise.resolve(null);
function noClaude(why) {
  $('noai').hidden = false;
  $('noai').textContent = why || (inClaude ? 'この画面ではClaudeを呼び出せません。Claudeにログインして開くと使えます。写真・ロゴや文字からの図案づくり、手直し、型紙の保存は、このまま使えます。' : 'Claudeに考えてもらう機能は、このページをClaudeの中で開くと使えます。写真・ロゴや文字からの図案づくり、手直し、型紙の保存は、このまま使えます。');
  $('call').hidden = true; $('askform').hidden = true; $('open-ask').hidden = true;
}

/** Claude に 1 案を頼み、届いた部品から順に穴を並べる。old があれば、直す前の部品を残しながら入れかえていく */
async function request(w, prompt, { images, old, wait }) {
  const ctl = w.ctl = new AbortController();
  Object.assign(w, { state: 'thinking', note: '', wait, t0: performance.now() });
  paint();
  let timer = 0, last = 0;
  const grow = () => { timer = 0; last = performance.now(); build(w); paint(); };
  try {
    const f = ask || await asking;
    if (!f) throw { code: 'sampling_disabled' };
    const r = await draw(f, prompt, {
      images, signal: ctl.signal,
      onUpdate: (d) => {
        if (ctl.signal.aborted) return;
        w.title = d.title || w.title; w.idea = d.idea || w.idea;
        if (!d.parts.length) { paint(); return; }
        w.state = 'drawing';
        w.parts = old ? [...d.parts, ...old.slice(d.parts.length)] : fitSizes([...d.parts], w.hole);
        if (S.follow && S.works.includes(w)) { S.cur = S.works.indexOf(w); S.follow = false; } // はじめに描き始めた案を舞台に出す
        timer ||= setTimeout(grow, Math.max(0, 180 - (performance.now() - last)));
      },
    });
    clearTimeout(timer);
    w.parts = old ? r.parts : fitSizes(r.parts, w.hole); w.state = 'ready'; w.note = r.truncated ? '長くなりすぎたため、途中までの図案です。' : '';
    build(w);
    return true;
  } catch (e) {
    clearTimeout(timer);
    if (!e?.code) console.warn(e);
    const why = sorry(e);
    if (old) { undo(w); w.redo = []; w.state = 'ready'; w.note = why; } // 直す前に戻す
    else if (w.parts.length) { w.state = 'ready'; w.note = why ? '途中で切れたため、届いたところまでの図案です。' : '止めたところまでの図案です。'; build(w); }
    else { w.state = 'error'; w.stopped = !why; w.note = why || '止めました。'; }
    if (gone(e)) noClaude(why);
    return false;
  } finally { w.ctl = null; paint(); }
}
const stopAll = (list = S.works) => list.forEach((w) => w.ctl?.abort());

/** 新しい案をまとめて頼む。jobs: [{dir, motif, ask(avoid)→頼む文}] */
async function create(jobs, base, images) {
  stopAll();
  const set = jobs.map((j) => makeWork({ ...base, motif: j.motif || '', dir: j.dir.id, label: j.dir.label, ...wanted() }));
  replaceWorks(set);
  Object.assign(S, { making: true, follow: true, view: 'light', live: null });
  faceFront(); toStage();
  set.forEach((w, i) => { w.again = async (avoid) => {
    const text = jobs[i].ask(avoid), ok = await request(w, text, { images, wait: 'Claudeが構図を考えています' });
    if (!ok || !broken(w)) return ok;
    // 並べたら形がくずれた。一度だけ、理由を伝えて描き直してもらい、よいほうを残す
    const first = { title: w.title, idea: w.idea, parts: w.parts }, keep = health(w);
    const more = await request(w, text + againNote(w.title, keep), { images, wait: '形がくずれたので、もう一度描き直しています' });
    if (!more || health(w) < keep) { Object.assign(w, first, { state: 'ready', note: '' }); build(w); paint(); }
    return true;
  }; });
  const done = await Promise.all(set.map((w) => w.again()));
  S.making = false;
  const n = done.filter(Boolean).length;
  if (S.works === set && set.every((w) => w.stopped) && S.prev) { swapBack(); S.prev = null; } // 何も届かないうちに止めたら、元の案に戻す
  else if (S.works === set && set[S.cur].state === 'error' && n) S.cur = done.indexOf(true);
  const bad = set.filter((w) => broken(w)).length;
  if (n) say(!bad ? `図案が${n}つできました` : bad < n ? `図案が${n}つできました。${bad}つは形がくずれています` : '形がくずれてしまいました。直し方を提案します');
  paint();
}
const toStage = () => go('work'); // 図案の画面へ

const picked = (w) => new Promise((ok) => { const cv = document.createElement('canvas'); cv.width = 600; cv.height = 780; drawFlat(cv, { holes: w.holes, W, H, light: 'bulb', bg: '#0a1412' }); cv.toBlob(ok, 'image/png'); });
async function revise(text, look) {
  const w = now();
  if (w.ctl || !w.holes.length) return;
  remember(w); toStage(); S.view = 'light';
  const images = look && ask && (await ask.limits?.().catch(() => null))?.images ? [await picked(w)] : undefined;
  const ok = await request(w, revisePrompt({ work: w, ask: text, cap: w.cap, hole: w.hole, W, H, n: w.holes.length, look: !!images }), { images, old: w.parts, wait: look ? 'Claudeが仕上がりを見ています' : 'Claudeが直し方を考えています' });
  if (ok) say('図案を直しました');
  return ok;
}

$('go').addEventListener('click', async () => {
  if (S.making) { stopAll(); return; }
  if (S.tab === 'photo') {
    if (!photo.file) { hint('先に、写真かロゴを選んでください。'); return; }
    const blob = await photoBlob(), motif = '', { cap, hole } = wanted();
    create(REDRAWS.map((dir) => ({ dir, ask: (avoid) => designPrompt({ motif, dir, cap, hole, W, H, picture: true, avoid }) })), { title: '' }, [blob]);
    return;
  }
  const typed = $('motif').value.trim(), { cap, hole } = wanted(), list = shownIdeas(); // 空なら、いま出ているアイデアから 1 案ずつ
  hint('');
  create(DIRECTIONS.map((dir, i) => { const motif = typed || list[i % list.length]; return { dir, motif, ask: (avoid) => designPrompt({ motif, dir, cap, hole, W, H, avoid }) }; }), {});
});
const hint = (t) => { $('callhint').textContent = t; };
$('stop').addEventListener('click', () => (S.making ? stopAll() : now().ctl?.abort()));
$('again').addEventListener('click', () => now().again?.());
$('hush').addEventListener('click', () => { now().note = ''; paint(); });
$('another').addEventListener('click', () => { const w = now(), old = w.title; if (w.ctl) return; remember(w); Object.assign(w, { parts: [], holes: [], fixed: [], erase: [], title: '', idea: '', size: 100, bore: 1, center: false, dropped: 0 }); S.view = 'light'; toStage(); w.again(old).then((ok) => { if (!ok && !w.holes.length) { undo(w); w.redo = []; w.state = 'ready'; paint(); } }); });
$('askform').addEventListener('submit', (e) => { e.preventDefault(); const t = $('wish').value.trim(); if (!t) { $('wish').focus(); return; } revise(t).then((ok) => { if (ok) $('wish').value = ''; }); });
$('polish').addEventListener('click', () => revise(POLISH, true));

/* ---------- 題材のアイデア ---------- */

let turn = 0, asked = '';
const PER = 4;
function shownIdeas() { const { cap, hole } = wanted(), all = ideasFor(cap, hole); return Array.from({ length: Math.min(PER, all.length) }, (_, i) => all[(turn * PER + i) % all.length]); }
/** 穴の数や大きさを変えるたびに、それに合う題材へ入れかえる */
function paintIdeas() {
  const { cap, hole } = wanted(), list = shownIdeas(), key = list.join();
  $('ideahead').textContent = `${cap}穴・${SIZES.find((s) => s.id === hole).label}に向く題材`;
  if (key === asked) return;
  asked = key;
  $('ideas').replaceChildren(...list.map((t) => el('button', { type: 'button', onclick: () => { $('motif').value = t; hint(''); paint(); } }, t)), el('button', { type: 'button', class: 'more', onclick: () => { turn++; paintIdeas(); $('ideas').lastChild.focus(); } }, 'ほかのアイデア'));
}
$('motif').addEventListener('input', () => paint());
const WISHES = ['もっと単純に、輪郭をはっきり', '主役をひとまわり大きく', 'まわりに小さな星を散らす', '余白を広く、静かな感じに'];
$('wishes').replaceChildren(...WISHES.map((t) => el('button', { type: 'button', onclick: () => { $('wish').value = t; $('wish').focus(); } }, t)));

/* ---------- 写真・ロゴ、文字(Claude を使わない) ---------- */

const HOWS = { line: '線', edge: 'ふち', pack: '大小の穴' };
/** AI を使わない案を並べる。つまみを動かしている間は同じ場所に入れかえ、手直しした案は「前の案」に残す。fresh = 別の画像になった */
function lay(list, fresh) {
  const set = list.map((o) => { const w = wanted(); return build(makeWork({ ...w, ...o, whole: true, parts: o.dir === 'dot' && w.hole === 'large' ? o.parts : fitSizes(o.parts, w.hole) })); });
  if (!set.some((w) => w.holes.length)) return false;
  const again = S.live === S.works && !S.works.some((w) => w.undo.length || w.sid), dir = fresh ? '' : now().dir;
  stopAll();
  if (again) { S.works = set; S.cur = Math.max(0, set.findIndex((w) => w.dir === dir)); } else { replaceWorks(set); faceFront(); }
  S.live = set; shown = again && !fresh ? set[S.cur] : null;
  paint();
  return true;
}
const photo = { file: null, crop: null, img: null, turn: 0 };
async function retrace(fresh) {
  const id = ++photo.turn;
  try {
    if (fresh || !photo.img) photo.img = await readImage(photo.file, { crop: photo.crop || undefined });
    if (id !== photo.turn) return;
    const m = maskOf(photo.img, { cut: +$('depth').value, invert: $('invert').checked }), { cap } = wanted();
    const ok = m.box && lay((thickness(m) > 0.14 ? ['edge', 'pack', 'line'] : ['line', 'edge', 'pack']).map((how) => ({ dir: how, label: HOWS[how], title: '写しとった図案', // 塗られた形なら、ふちどりを先頭に
      parts: traceParts(m, how, { W, H, cap }) })), fresh);
    hint(ok ? ($('noai').hidden ? '写しとりで形がくずれるときは、Claudeが要点を選んで描き直します。画像がClaudeに送られるのは、上のボタンを押したときだけです。' : '') : '形を見つけられませんでした。「読みとる濃さ」を動かすか、形のところだけを囲んでください。');
    return ok;
  } catch (e) { console.warn(e); hint('この画像は読めませんでした。JPEGかPNGの画像でお試しください。'); }
}
async function takePhoto(f) {
  if (!f) return;
  if (!f.type.startsWith('image/')) { tab('photo'); hint('このファイルは読めません。JPEGやPNGなどの画像を選んでください。'); return; }
  if (f.type === 'image/svg+xml') f = await sizedSvg(f).catch(() => f);
  if (photo.url) URL.revokeObjectURL(photo.url);
  Object.assign(photo, { file: f, crop: null, img: null, url: URL.createObjectURL(f) });
  $('pic').src = photo.url; $('drop').hidden = true; $('photo').hidden = false;
  $('depth').value = 0; $('invert').checked = false; paintDepth(); paintCrop();
  tab('photo');
  await retrace(true);
}
/** Claude に見せる画像。囲んだ範囲だけを、長い辺 1200px までに縮める */
async function photoBlob() {
  const i = $('pic'), c = photo.crop || [0, 0, 1, 1];
  await i.decode().catch(() => {});
  const w = (c[2] - c[0]) * i.naturalWidth, h = (c[3] - c[1]) * i.naturalHeight, k = Math.min(1, 1200 / Math.max(w, h)), cv = document.createElement('canvas');
  cv.width = Math.max(1, Math.round(w * k)); cv.height = Math.max(1, Math.round(h * k));
  const g = cv.getContext('2d');
  g.fillStyle = '#fff'; g.fillRect(0, 0, cv.width, cv.height); g.imageSmoothingQuality = 'high';
  g.drawImage(i, c[0] * i.naturalWidth, c[1] * i.naturalHeight, w, h, 0, 0, cv.width, cv.height);
  return new Promise((ok) => cv.toBlob(ok, 'image/jpeg', 0.9));
}
const paintDepth = () => { const v = +$('depth').value; $('depthout').textContent = v < -1 ? 'うすい線まで' : v < 0 ? 'ややうすい線も' : v === 0 ? 'ふつう' : v <= 1 ? 'やや濃いところ' : '濃いところだけ'; };
function paintCrop() {
  const c = photo.crop, s = $('crop').style;
  $('crop').hidden = !c; $('uncut').hidden = !c;
  if (c) { s.left = `${c[0] * 100}%`; s.top = `${c[1] * 100}%`; s.width = `${(c[2] - c[0]) * 100}%`; s.height = `${(c[3] - c[1]) * 100}%`; }
}
const cutting = (on) => { $('cut').setAttribute('aria-pressed', on); $('picbox').classList.toggle('cutting', on); $('cut').textContent = on ? '画像の上をなぞって囲む' : '使う範囲を囲む'; };
$('file').addEventListener('change', (e) => { takePhoto(e.target.files[0]); e.target.value = ''; });
$('cut').addEventListener('click', () => cutting($('cut').getAttribute('aria-pressed') !== 'true'));
$('uncut').addEventListener('click', () => { photo.crop = null; paintCrop(); retrace(true); });
$('picbox').addEventListener('pointerdown', (e) => {
  if ($('cut').getAttribute('aria-pressed') !== 'true' || e.button) return;
  e.preventDefault();
  const box = $('picbox'), i = $('pic').getBoundingClientRect(), at = (q) => [Math.min(1, Math.max(0, (q.clientX - i.left) / i.width)), Math.min(1, Math.max(0, (q.clientY - i.top) / i.height))], [x, y] = at(e), was = photo.crop;
  box.setPointerCapture(e.pointerId);
  const move = (q) => { const [a, b] = at(q); photo.crop = [Math.min(x, a), Math.min(y, b), Math.max(x, a), Math.max(y, b)]; paintCrop(); };
  const end = (q) => {
    for (const [k, f] of [['pointermove', move], ['pointerup', end], ['pointercancel', end]]) box.removeEventListener(k, f);
    const c = photo.crop;
    if (q.type !== 'pointerup' || !c || c === was || c[2] - c[0] < 0.04 || c[3] - c[1] < 0.04) photo.crop = was; else { cutting(false); retrace(true); }
    paintCrop();
  };
  for (const [k, f] of [['pointermove', move], ['pointerup', end], ['pointercancel', end]]) box.addEventListener(k, f);
});
$('depth').addEventListener('input', () => { paintDepth(); if (photo.file) retrace(); });
$('invert').addEventListener('change', () => { if (photo.file) retrace(); });
for (const k of ['dragover', 'drop']) addEventListener(k, (e) => { if (!e.dataTransfer?.types.includes('Files')) return; e.preventDefault(); if (k === 'drop') takePhoto(e.dataTransfer.files[0]); });
addEventListener('paste', (e) => { const f = [...(e.clipboardData?.files || [])].find((q) => q.type.startsWith('image/')); if (f) { e.preventDefault(); takePhoto(f); } });

let texting = 0;
async function letters() {
  const t = $('words').value.trim(), id = ++texting, tall = document.querySelector('[name=tall]:checked').value === '1', { cap } = wanted(), sans = '"Zen Kaku Gothic New","Hiragino Sans","Yu Gothic UI","Noto Sans JP",sans-serif';
  if (!t) return;
  const wait = (f) => Promise.race([document.fonts.load(f, t), new Promise((ok) => setTimeout(ok, 4000, []))]).catch(() => []);
  const [dot] = await Promise.all([wait('16px "DotGothic16"'), wait('500 40px "Zen Kaku Gothic New"'), wait('900 40px "Zen Kaku Gothic New"')]);
  if (id !== texting) return;
  const list = [], trace = (weight, how) => { const m = maskOf(textImage(t, { font: `${weight} $ ${sans}`, tall })); return m.box ? traceParts(m, how, { W, H, cap }) : []; };
  const d = dot.length ? dotText(t, { W, H, tall }) : { need: 1e9 };
  if (d.need <= cap && d.pitch >= MIN_GAP + 2) list.push({ dir: 'dot', label: '点', parts: d.parts });
  list.push({ dir: 'line', label: '線', parts: trace(500, 'line') }, { dir: 'edge', label: 'ふち', parts: trace(900, 'edge') });
  if (!list.some((o) => o.dir === 'dot')) list.push({ dir: 'pack', label: '大小の穴', parts: trace(900, 'pack') });
  lay(list.map((o) => ({ ...o, title: t.replace(/\s+/g, ' ').slice(0, 24) })));
}
$('words').addEventListener('input', () => { clearTimeout(letters.timer); letters.timer = setTimeout(letters, 250); });
for (const r of document.getElementsByName('tall')) r.addEventListener('change', letters);

/* ---------- 操作欄 ---------- */

const TABS = ['word', 'photo', 'text'];
function tab(t) {
  S.tab = t;
  for (const k of TABS) { const on = k === t; $(`tab-${k}`).setAttribute('aria-selected', on); $(`tab-${k}`).tabIndex = on ? 0 : -1; $(`by-${k}`).hidden = !on; }
  $('call').hidden = !$('noai').hidden || t === 'text' || (t === 'photo' && !photo.file);
  if (t !== 'photo') hint('');
  paint();
}
TABS.forEach((t, i) => {
  $(`tab-${t}`).addEventListener('click', () => tab(t));
  $(`tab-${t}`).addEventListener('keydown', (e) => { const d = { ArrowLeft: 2, ArrowRight: 1 }[e.key]; if (d) { e.preventDefault(); const n = TABS[(i + d) % 3]; tab(n); $(`tab-${n}`).focus(); } });
});
$('lights').append(...Object.entries(LIGHTS).map(([k, o]) => el('label', {}, el('input', { type: 'radio', name: 'light', value: k }), el('i', { style: o.hue ? 'background:conic-gradient(#f66,#fd6,#7e8,#6bf,#c7f,#f66)' : `background:rgb(${o.mid})` }), o.label)));

$('lights').addEventListener('change', (e) => { S.light = e.target.value; paint(); });
for (const r of document.getElementsByName('bore')) r.addEventListener('change', () => edit((w) => { w.bore = +r.value; w.whole = true; build(w); }));
{ // つまみは、動かし始めの 1 回だけ控えをとる
  let sliding = false;
  $('size').addEventListener('input', (e) => { const w = now(); if (w.ctl) return; if (!sliding) { remember(w); sliding = true; } w.size = +e.target.value; w.whole = true; build(w); paint(); });
  $('size').addEventListener('change', () => { sliding = false; });
}
{ // 穴の数。並べ直しに時間がかかる図案でも、つまみは止まらないように、まとめて並べ直す
  let sliding = false, timer = 0;
  $('many2').addEventListener('input', (e) => {
    const w = now(); if (w.ctl) return;
    if (!sliding) { remember(w); sliding = true; }
    w.cap = +e.target.value; w.whole = true; countOut('many2', w.cap, w.holes.length);
    timer ||= setTimeout(() => { timer = 0; build(w); paint(); }, 40);
  });
  $('many2').addEventListener('change', () => { sliding = false; });
}
for (const id of ['many', 'many2']) Object.assign($(id), { min: CAP_MIN, max: CAP_MAX, step: CAP_STEP, value: CAP_FIRST });
const face = (s, id) => el('canvas', { id: `${id}-${s.id}`, width: 220, height: 286, 'aria-hidden': 'true' });
$('guide').append(...SIZES.map((s) => el('label', {}, el('input', { type: 'radio', name: 'hole', value: s.id, checked: s.id === 'mixed' }), face(s, 'guide'), s.label, el('small', {}, s.mm))));
$('compare').append(...SIZES.map((s) => el('figure', {}, face(s, 'big'), el('figcaption', {}, el('b', {}, s.label), el('small', {}, s.mm), el('span', {}, s.text)))));
const faces = (id) => { for (const s of SIZES) drawFlat($(`${id}-${s.id}`), { holes: guideHoles(s.id, wanted().cap), W, H, bg: '#0a1412' }); };
const paintCompare = () => faces('big');
function paintGuide() {
  const { cap } = wanted();
  paintMany(); $('guidetext').textContent = guideText(cap, wanted().hole);
  faces('guide'); paintIdeas();
}
const reshape = () => { clearTimeout(reshape.timer); reshape.timer = setTimeout(() => { if (S.tab === 'photo' && photo.file) retrace(); if (S.tab === 'text') letters(); }, 120); };
$('many').addEventListener('input', () => { turn = 0; paintGuide(); reshape(); });
$('guide').addEventListener('change', () => { turn = 0; paintGuide(); reshape(); });
$('look').addEventListener('click', () => go('work'));
$('widen').addEventListener('click', () => { edit(widen); say('穴の間隔を広げました'); });
$('dia').addEventListener('input', (e) => { S.dia = +e.target.value; paint(); });
$('fit').addEventListener('click', () => edit((w) => fitFront(w, S.dia)));
{
  let typing = null;
  $('title').addEventListener('input', (e) => { const w = now(); if (typing !== w) { remember(w); typing = w; } w.title = e.target.value; paint(); });
  $('title').addEventListener('blur', () => { typing = null; paint(); });
}
$('see-light').addEventListener('click', () => see('light'));
$('see-sheet').addEventListener('click', () => see('sheet'));
$('byhand').addEventListener('click', () => { see('sheet'); toStage(); });
$('front').addEventListener('click', faceFront);
$('undo').addEventListener('click', () => { const w = now(); if (!w.ctl && undo(w)) { sheet.sel = null; paint(); } });
$('redo').addEventListener('click', () => { const w = now(); if (!w.ctl && redo(w)) { sheet.sel = null; paint(); } });
$('zoom').addEventListener('click', () => { sheet.setZoom(sheet.zoom > 1 ? 1 : 2.7); paint(); });
addEventListener('keydown', (e) => { // Ctrl+Z / Ctrl+Shift+Z(文字を書いているときは、入力欄にまかせる)
  if (!(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== 'z' || /^(INPUT|TEXTAREA)$/.test(e.target.tagName) && e.target.type !== 'range') return;
  e.preventDefault(); $(e.shiftKey ? 'redo' : 'undo').hidden = false; $(e.shiftKey ? 'redo' : 'undo').click();
});

/* ---------- 保存 ---------- */

const told = (t, by) => { if (by) $(by).closest('.row').after($('saved')); $('saved').textContent = t; $('saved').hidden = !t; }; // 知らせは、押したボタンのすぐ下に出す
async function save(btn, ext, make) {
  const b = $(btn), was = b.textContent, w = now();
  b.disabled = true; b.textContent = '用意しています'; told('', btn);
  try { await saveFile(w.title || '竹あかり', ext, await make(w)); told('保存しました。', btn); }
  catch (e) { if (!e?.code) console.warn(e); told(saveSorry(e), btn); }
  b.textContent = was; b.disabled = false; paint();
}
const sheetOf = (w) => ({ title: w.title, holes: w.holes, W, H, bamboo: S.dia });
const blobOf = (cv) => new Promise((ok) => cv.toBlob(ok, 'image/png'));
$('pdf').addEventListener('click', () => save('pdf', 'pdf', async (w) => new Blob([await templatePdf(sheetOf(w))], { type: 'application/pdf' })));
$('png').addEventListener('click', () => save('png', 'png', (w) => blobOf(sheetCanvas(sheetOf(w)))));
$('svg').addEventListener('click', () => save('svg', 'svg', (w) => new Blob([sheetSvg({ holes: w.holes, W, H })], { type: 'image/svg+xml' })));
$('photoout').addEventListener('click', () => save('photoout', 'png', () => scene.picture(1200, 1600)));
if (inClaude) window.claude.use('downloads').catch(() => null).then((d) => { if (d) return; for (const id of ['pdf', 'printhint', 'others']) $(id).hidden = true; told('この画面では型紙を保存できません。Claudeにログインして開くと保存できます。'); });

/* ---------- 作品棚 ---------- */

let shelf = null, onShelf = [], rights = { may: null, signed: true, loose: 0 };
let stock = [], stocked = false; // ホームで灯せる作品と、棚を読み終えたか
const look = { find: '', group: 'all', sort: 'new' }; // 棚の見せ方
const SHOWN = SAMPLES.map((s) => build(makeWork({ ...s, label: s.title, sample: true })));
const ready = () => { if (stocked) return; stocked = true; if (document.body.dataset.page === 'home' && !S.show) pickShow(); };
const cards = new Map();
drawBamboo($('empty').firstChild, { holes: [], W: 140, H: 180, dia: 90, power: 0.12 });
const kin = (w) => (w.sid ? onShelf.find((o) => o.id === w.sid && !o.gone) : null); // この図案のもとになった、棚の作品
const mine = (o) => o.place === 'here' || rights.may !== false; // この人が直せる作品か
async function keep(copy) {
  const w = now(), old = copy ? null : kin(w);
  if (!shelf) { told('作品棚を開いているところです。少し待ってから、もう一度押してください。', 'keep'); return; }
  $('keep').disabled = true;
  try {
    const r = await shelf.put(old?.id || freshId(), { ...w, group: (old || kin(w))?.group, star: !!old?.star, dia: S.dia, light: S.light });
    Object.assign(w, { sid: r.id, sidAt: r.at, kept: w.holes, keptTitle: w.title }); told(''); say(r.place === 'all' ? '共通の作品棚に入れました' : 'この端末の作品棚に入れました');
  } catch (e) { console.warn(e); told('作品棚に入れられませんでした。通信を確かめて、もう一度押してください。', 'keep'); }
  paint();
}
$('keep').addEventListener('click', () => {
  const o = kin(now());
  if (!o) { keep(); return; }
  $('keepnote').textContent = !mine(o) ? '共通の棚の作品は、見るだけです。別の作品として、この端末に残せます。' : now().sidAt && o.at !== now().sidAt ? '開いたあとに、ほかの人がこの作品を直しています。上書きすると、その直しは消えます。' : 'この図案は、作品棚から開いて直したものです。';
  $('keepover').hidden = !mine(o); pop('d-keep', $('keep'));
});
$('keepcopy').addEventListener('click', () => { shut(); keep(true); });
$('keepover').addEventListener('click', () => { shut(); keep(); });
const shelfNote = (t) => { $('shelfnote').textContent = t; $('shelfnote').hidden = !t; };
function openWork(o) {
  const w = revive({ ...o, label: o.title, state: 'ready' });
  Object.assign(w, { sid: o.id, sidAt: o.at, kept: w.holes, keptTitle: w.title });
  replaceWorks([w]); S.live = null; S.dia = o.dia; if (LIGHTS[o.light]) S.light = o.light;
  S.view = 'light'; faceFront(); paint(); toStage();
}
/** 棚の作品に手を入れる。だめなら、理由を棚の上に出す */
async function handle(f, done) {
  try { await f(); shelfNote(''); if (done) say(done); return true; } catch (e) {
    console.warn(e); shelfNote(rights.may === false ? 'この棚の作品を整理できるのは、持ち主から編集を許された人だけです。' : 'うまくいきませんでした。通信を確かめて、もう一度押してください。'); return false;
  }
}
const release = (id) => { for (const w of [...S.works, ...(S.prev?.works || [])]) if (w.sid === id) w.sid = null; paint(); };

function makeCard(o) {
  const c = { o }, cv = el('canvas', { width: 264, height: 360, 'aria-hidden': 'true' }), name = el('b'), date = el('span');
  const open = el('button', { type: 'button', class: 'open', onclick: () => (c.o.gone ? null : openWork(c.o)) }, cv, name, date); // 竹が棚板の上に立ち、名前はその下
  const star = el('button', { type: 'button', class: 'star', onclick: () => handle(() => shelf.tidy(c.o.id, { star: !c.o.star })) });
  const tidy = el('button', { type: 'button', class: 'del', onclick: () => openTidy(c.o, tidy) }, '整理');
  const back = el('button', { type: 'button', class: 'del', onclick: () => handle(() => shelf.tidy(c.o.id, { gone: 0 }), '作品棚に戻しました') }, '戻す');
  const wipe = el('button', { type: 'button', class: 'del', onclick: async () => {
    if (wipe.dataset.sure !== '1') { wipe.dataset.sure = 1; wipe.textContent = '本当に消す'; setTimeout(() => { wipe.dataset.sure = 0; wipe.textContent = '完全に消す'; }, 4000); return; }
    wipe.disabled = true; if (!await handle(() => shelf.remove(c.o.id), '完全に消しました')) wipe.disabled = false;
  } }, '完全に消す');
  return Object.assign(c, { li: el('li', {}, open, star, el('div', { class: 'acts' }, tidy, back, wipe)), cv, name, date, open, star, tidy, back, wipe, at: null });
}
/** 棚の一覧が変わったとき */
function paintShelf(list, r) {
  onShelf = list; rights = r;
  stock = list.filter((o) => o.holes.length && !o.gone); deck = deck.filter((o) => o.from !== 'shelf' || stock.some((q) => q.id === o.id)); ready();
  for (const [id, c] of cards) if (!list.some((o) => o.id === id)) { c.li.remove(); cards.delete(id); }
  $('loose').hidden = !r.loose; $('loosetext').textContent = `共通の棚に入っていない、あなたの作品が${r.loose}点あります。`;
  $('who').textContent = !inClaude || !r.signed ? (inClaude ? 'Claudeにログインして開くと、みんなの作品が見られます。いまは、この端末の作品だけです。' : '') : r.may === false ? 'みんなで使う棚です。あなたは見るだけなので、入れた作品はこの端末だけに残ります。' : 'みんなで使う棚です。入れた作品は、このページを開ける人みんなに見えます。';
  layShelf(); paint();
}
/** 選んだ分類・並び順・さがす名前で、棚に並べる */
function layShelf() {
  const gone = onShelf.filter((o) => o.gone).length, live = onShelf.length - gone, names = groupsOf(onShelf), n = (g) => arrange(onShelf, { group: g }).length;
  const tabs = [['all', 'すべて', live], ['star', '★ お気に入り', n('star')], ...names.map((g) => ['g:' + g, g, n('g:' + g)]), ['none', '分類なし', names.length ? n('none') : 0], ['trash', 'ゴミ箱', gone]].filter(([g, , c]) => c || g === 'all');
  if (!tabs.some(([g]) => g === look.group)) look.group = 'all';
  const key = JSON.stringify([tabs, look.group]);
  if (layShelf.key !== key) {
    layShelf.key = key; const held = $('groups').contains(document.activeElement);
    $('groups').replaceChildren(...tabs.map(([g, t, c]) => el('button', { type: 'button', 'aria-pressed': String(g === look.group), onclick: () => { look.group = g; layShelf(); } }, el('span', {}, t), el('small', {}, String(c)))));
    if (held) $('groups').querySelector('[aria-pressed=true]').focus();
  }
  const shown = arrange(onShelf, look), trash = look.group === 'trash';
  $('finder').hidden = !onShelf.length; $('empty').hidden = !!onShelf.length;
  $('none').hidden = !onShelf.length || !!shown.length; $('trashnote').hidden = !trash;
  const keepOn = new Set(shown.map((o) => o.id));
  for (const [id, c] of cards) if (!keepOn.has(id)) c.li.remove();
  shown.forEach((o, i) => {
    let c = cards.get(o.id); if (!c) cards.set(o.id, c = makeCard(o));
    const d = new Date(o.at), can = mine(o);
    c.o = o; c.name.textContent = o.title;
    c.date.textContent = [`${o.holes.length}穴`, o.group || `${d.getMonth() + 1}月${d.getDate()}日`, o.place === 'here' && rights.signed && inClaude ? 'この端末だけ' : ''].filter(Boolean).join('・');
    c.open.setAttribute('aria-label', trash ? `${o.title}（ゴミ箱の中）` : `${o.title}を開く`); c.open.disabled = trash;
    c.star.textContent = o.star ? '★' : '☆'; c.star.setAttribute('aria-pressed', String(o.star)); c.star.setAttribute('aria-label', `${o.title}をお気に入りにする`); c.star.hidden = trash || !can;
    c.tidy.hidden = trash || !can; c.back.hidden = c.wipe.hidden = !trash || !can;
    for (const [b, t] of [[c.tidy, 'を整理する'], [c.back, 'を棚に戻す'], [c.wipe, 'を完全に消す']]) b.setAttribute('aria-label', o.title + t);
    if (c.at !== o.at) { c.at = o.at; drawBamboo(c.cv, { holes: o.holes, W, H, dia: o.dia, light: o.light }); }
    if ($('items').children[i] !== c.li) $('items').insertBefore(c.li, $('items').children[i] || null);
  });
}
$('find').addEventListener('input', (e) => { look.find = e.target.value; layShelf(); });
$('sort').addEventListener('change', (e) => { look.sort = e.target.value; layShelf(); });
$('gather').addEventListener('click', async () => { $('gather').disabled = true; await handle(() => shelf.gather(), '共通の作品棚へ移しました'); $('gather').disabled = false; });

let tidying = null; // 整理している作品と、選んだ分類
function openTidy(o, by) {
  tidying = { id: o.id, group: o.group }; $('t-name').value = o.title; $('t-new').value = '';
  const names = ['', ...groupsOf(onShelf)];
  $('t-groups').replaceChildren(...names.map((g) => el('button', { type: 'button', 'aria-pressed': String(g === o.group), onclick: (e) => { tidying.group = g; $('t-new').value = ''; for (const b of $('t-groups').children) b.setAttribute('aria-pressed', String(b === e.currentTarget)); } }, g || '分類なし')));
  pop('d-tidy', by);
}
$('t-new').addEventListener('input', () => { const t = $('t-new').value.trim(); for (const [i, b] of [...$('t-groups').children].entries()) b.setAttribute('aria-pressed', String(!t && ['', ...groupsOf(onShelf)][i] === tidying.group)); });
$('d-tidy').querySelector('form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const { id, group } = tidying, title = $('t-name').value.trim() || '無題', to = $('t-new').value.trim().slice(0, 20) || group;
  shut();
  if (await handle(() => shelf.tidy(id, { title, group: to }), '整理しました')) for (const w of S.works) if (w.sid === id && w.keptTitle === w.title) w.title = w.keptTitle = w.label = title;
  paint();
});
$('t-trash').addEventListener('click', async () => { const { id } = tidying; shut(); if (await handle(() => shelf.tidy(id, { gone: Date.now() }), 'ゴミ箱に入れました')) release(id); });

/* ---------- はじまり ---------- */

const plain = (w) => { const { ctl, again, undo: u, redo: r, box, boxFor, boxGap, well, wellFor, wellParts, fine, kept, keptTitle, state, note, wait, t0, stopped, ...o } = w; return { ...o, clean: kept === w.holes }; };
function start(d) {
  for (const id of ['motif', 'words', 'wish']) if (typeof d[id] === 'string') $(id).value = d[id];
  if (Number.isFinite(d.cap)) $('many').value = d.cap;
  for (const r of document.getElementsByName('hole')) if (r.value === d.hole) r.checked = true;
  paintGuide();
  if (LIGHTS[d.light]) S.light = d.light;
  if (d.dia >= 60 && d.dia <= 150) S.dia = d.dia;
  const old = Array.isArray(d.works) ? d.works.filter((w) => w?.holes?.length).map((o) => { const w = revive(o); if (o.clean) Object.assign(w, { kept: w.holes, keptTitle: w.title }); return w; }) : [];
  S.works = old.length ? old : SHOWN.map((w) => ({ ...w }));
  S.cur = Math.min(d.cur | 0, S.works.length - 1);
  tab(TABS.includes(d.tab) ? d.tab : 'word');
  go(PAGES.includes(d.page) ? d.page : 'home', false);
  setTimeout(ready, 3500); // 作品棚が遅いときは、見本を灯す
  if (!inClaude) noClaude();
  if (!scene.still) scene.turn = -0.75;
  scene.start(); paint();
  openShelf(paintShelf, (t) => { shelfNote(t); if (t) ready(); }).then((s) => { shelf = s; }, (e) => { console.warn(e); ready(); shelfNote('作品棚を開けませんでした。ページを開き直してください。'); });
  document.fonts?.ready.then(paint);
}
new IntersectionObserver(([e]) => (e.isIntersecting ? scene.start() : scene.stop())).observe($('view'));
new ResizeObserver(() => { scene.dirty = true; scene.wake(); paint(); }).observe($('view'));
for (const d of document.querySelectorAll('dialog')) new ResizeObserver(fitSheet).observe(d);

const hot = window.claude?.hot;
hot?.snapshot?.(() => ({ motif: $('motif').value, words: $('words').value, wish: $('wish').value, tab: S.tab, page: document.body.dataset.page, ...wanted(), dia: S.dia, light: S.light, cur: S.cur, works: S.works.filter((w) => w.holes.length).map(plain) }));
if (hot?.ready) hot.ready((d) => start(d || {})); else start(hot?.data || {});
