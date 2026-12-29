// 作品棚：図案を本人だけの保管場所に入れる
//
// Claude の画面の中では db の data/users/<本人の番号>/ に 1 作品 1 件で保存する(ほかの人からは見えない)。
// db が使えないときは、このブラウザの中(localStorage)に保存する。

import { CAP_KEEP, MIN_GAP, OLD_GAP, readCap, DRILLS, snap } from './engine.js';

const num = (v, d) => (Number.isFinite(+v) ? +v : d), str = (v, n) => (typeof v === 'string' ? v.slice(0, n) : '');
const list = (v) => { try { const a = typeof v === 'string' ? JSON.parse(v) : v; return Array.isArray(a) ? a : []; } catch { return []; } };

/** 作品 → 保存する形 */
export function pack(w) {
  return {
    v: 2, title: str(w.title, 60), idea: str(w.idea, 400), motif: str(w.motif, 400), dir: str(w.dir, 20), cap: w.cap, hole: w.hole, gap: w.gap, whole: w.whole, dia: w.dia, light: w.light, size: w.size, bore: w.bore, center: !!w.center,
    parts: JSON.stringify(w.parts), fixed: JSON.stringify(w.fixed), erase: JSON.stringify(w.erase),
    holes: w.holes.map((h) => [h.x, h.y, h.d, h.part ?? -1].join(',')).join(';'), at: Date.now(),
  };
}
/** 保存した形 → 作品。こわれた値は、使える値に直す */
export function unpack(o) {
  const spot = (h) => h && Number.isFinite(h.x) && Number.isFinite(h.y);
  return {
    title: str(o.title, 60) || '無題', idea: str(o.idea, 400), motif: str(o.motif, 400), dir: str(o.dir, 20), cap: readCap(o), gap: o.gap === MIN_GAP ? MIN_GAP : OLD_GAP, whole: o.whole === true, hole: ['small', 'large'].includes(o.hole) ? o.hole : 'mixed',
    dia: Math.min(150, Math.max(60, num(o.dia, 100))), light: str(o.light, 10) || 'candle', size: Math.min(400, Math.max(40, num(o.size, 100))), bore: num(o.bore, 1), center: o.center === true,
    parts: list(o.parts).filter((p) => p && typeof p === 'object'), fixed: list(o.fixed).filter(spot), erase: list(o.erase).filter(spot), at: num(o.at, 0),
    holes: str(o.holes, 20000).split(';').map((s) => s.split(',').map(Number)).filter((a) => a.length >= 3 && a.slice(0, 3).every(Number.isFinite)).slice(0, CAP_KEEP).map(([x, y, d, p]) => ({ x, y, d: DRILLS.includes(d) ? d : snap(d), part: num(p, -1) })),
  };
}

const KEY = 'takeakari.shelf';
function localShelf(onChange) {
  let all = {};
  try { all = JSON.parse(localStorage.getItem(KEY)) || {}; } catch { /* 使えなければ、開いている間だけ覚えておく */ }
  const tell = () => { try { localStorage.setItem(KEY, JSON.stringify(all)); } catch { /* 同上 */ } onChange(Object.entries(all).map(([id, o]) => ({ id, ...unpack(o) })).sort((a, b) => b.at - a.at)); };
  tell();
  return { where: 'local', async put(id, w) { all[id] = pack(w); tell(); }, async remove(id) { delete all[id]; tell(); } };
}

/** 棚を開く。onChange(作品の一覧) は、はじめと変わるたびに呼ばれる */
export async function openShelf(onChange, onTrouble) {
  if (!window.claude?.use) return localShelf(onChange);
  const [db, user] = await Promise.all([window.claude.use('db'), window.claude.use('user')]);
  const uid = db && user ? await user.id().catch(() => null) : null;
  if (!uid) return localShelf(onChange);
  const col = db.collection('data/users/' + uid);
  const timer = setTimeout(() => onTrouble('作品棚を読みこめません。通信を確かめて、開き直してください。'), 10000);
  col.orderBy('at', 'desc').limit(100).onSnapshot((snap) => {
    clearTimeout(timer);
    onTrouble('');
    onChange(snap.docs.map((d) => ({ id: d.id, ...unpack(d.data()) })));
  }, () => { clearTimeout(timer); onTrouble('作品棚を読みこめません。通信を確かめて、開き直してください。'); });
  return { where: 'db', put: (id, w) => db.doc(`data/users/${uid}/${id}`).set(pack(w)), remove: (id) => db.doc(`data/users/${uid}/${id}`).delete() };
}
