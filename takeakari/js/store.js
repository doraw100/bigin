// 作品棚：図案を、みんなで使う共通の保管場所に入れる
//
// Claude の画面の中では db の shelf/ に 1 作品 1 件で保存する(ページを開ける人みんなに見える)。
// db が使えない人や、書く権限のない人が入れた作品は、このブラウザの中(localStorage)に保存する。

import { CAP_KEEP, MIN_GAP, OLD_GAP, readCap, DRILLS, snap } from './engine.js';

const num = (v, d) => (Number.isFinite(+v) ? +v : d), str = (v, n) => (typeof v === 'string' ? v.slice(0, n) : '');
const list = (v) => { try { const a = typeof v === 'string' ? JSON.parse(v) : v; return Array.isArray(a) ? a : []; } catch { return []; } };

/** 作品 → 保存する形 */
export function pack(w) {
  return {
    v: 2, title: str(w.title, 60), group: str(w.group, 20), star: w.star === true, gone: 0, idea: str(w.idea, 400), motif: str(w.motif, 400), dir: str(w.dir, 20), cap: w.cap, hole: w.hole, gap: w.gap, whole: w.whole, dia: w.dia, light: w.light, size: w.size, bore: w.bore, center: !!w.center,
    parts: JSON.stringify(w.parts), fixed: JSON.stringify(w.fixed), erase: JSON.stringify(w.erase),
    holes: w.holes.map((h) => [h.x, h.y, h.d, h.part ?? -1].join(',')).join(';'), at: Date.now(),
  };
}
/** 保存した形 → 作品。こわれた値は、使える値に直す */
export function unpack(o) {
  const spot = (h) => h && Number.isFinite(h.x) && Number.isFinite(h.y);
  return {
    title: str(o.title, 60) || '無題', group: str(o.group, 20).trim(), star: o.star === true, gone: num(o.gone, 0), idea: str(o.idea, 400), motif: str(o.motif, 400), dir: str(o.dir, 20), cap: readCap(o), gap: o.gap === MIN_GAP ? MIN_GAP : OLD_GAP, whole: o.whole === true, hole: ['small', 'large'].includes(o.hole) ? o.hole : 'mixed',
    dia: Math.min(150, Math.max(60, num(o.dia, 100))), light: str(o.light, 10) || 'candle', size: Math.min(400, Math.max(40, num(o.size, 100))), bore: num(o.bore, 1), center: o.center === true,
    parts: list(o.parts).filter((p) => p && typeof p === 'object'), fixed: list(o.fixed).filter(spot), erase: list(o.erase).filter(spot), at: num(o.at, 0),
    holes: str(o.holes, 20000).split(';').map((s) => s.split(',').map(Number)).filter((a) => a.length >= 3 && a.slice(0, 3).every(Number.isFinite)).slice(0, CAP_KEEP).map(([x, y, d, p]) => ({ x, y, d: DRILLS.includes(d) ? d : snap(d), part: num(p, -1) })),
  };
}

/** 棚の並べ方。view = {find: 名前, group: 'all'|'star'|'trash'|'none'|'g:分類名', sort: 'new'|'name'|'few'|'many'} */
export function arrange(list, view = {}) {
  const { find = '', group = 'all', sort = 'new' } = view, flat = (t) => t.normalize('NFKC').toLowerCase().replace(/[ァ-ヶ]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 96)).replace(/\s+/g, '');
  const key = flat(find), inGroup = (o) => (group === 'trash' ? o.gone : !o.gone && (group === 'all' || (group === 'star' ? o.star : group === 'none' ? !o.group : o.group === group.slice(2))));
  const order = { new: (a, b) => b.at - a.at, name: (a, b) => a.title.localeCompare(b.title, 'ja', { numeric: true }), few: (a, b) => a.holes.length - b.holes.length, many: (a, b) => b.holes.length - a.holes.length };
  return list.filter((o) => inGroup(o) && (!key || flat(o.title + ' ' + (o.group || '')).includes(key))).sort((a, b) => (order[sort] || order.new)(a, b) || b.at - a.at || (a.id < b.id ? -1 : 1));
}
/** 使われている分類の名前(ゴミ箱の中は数えない) */
export const groupsOf = (list) => [...new Set(list.filter((o) => !o.gone && o.group).map((o) => o.group))].sort((a, b) => a.localeCompare(b, 'ja', { numeric: true }));

const KEY = 'takeakari.shelf';
function localPart() {
  let all = {};
  try { all = JSON.parse(localStorage.getItem(KEY)) || {}; } catch { /* 使えなければ、開いている間だけ覚えておく */ }
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(all)); } catch { /* 同上 */ } };
  return {
    has: (id) => Object.hasOwn(all, id), raw: (id) => all[id], ids: () => Object.keys(all),
    list: () => Object.entries(all).map(([id, o]) => ({ id, place: 'here', ...unpack(o) })),
    put(id, o) { all[id] = o; save(); }, merge(id, f) { Object.assign(all[id], f); save(); }, remove(id) { delete all[id]; save(); },
  };
}
const SLOW = '作品棚を読みこめません。通信を確かめて、開き直してください。';

/**
 * 棚を開く。onChange(作品の一覧, {may, loose, signed}) は、はじめと変わるたびに呼ばれる。
 * may = 共通の棚に書けるか(false は見るだけ、null はまだ分からない)、loose = 共通の棚に入っていない自分の作品の数
 */
export async function openShelf(onChange, onTrouble) {
  const here = localPart();
  const [db, user] = window.claude?.use ? await Promise.all([window.claude.use('db'), window.claude.use('user')]) : [null, null];
  let may = db ? (await user?.can?.('data.write')) ?? null : false, shared = [], own = [], read = !db;
  const uid = db && user ? await user.id().catch(() => null) : null;
  const loose = () => (may === false ? [] : own.filter((o) => !shared.some((q) => q.id === o.id)));
  const tell = () => { if (read) onChange([...shared, ...here.list()], { may, signed: !!db, loose: may === false ? 0 : loose().length + here.ids().length }); };
  // 書けないと分かったら、見るだけの棚に切りかえる
  const write = async (f) => { try { await f(); if (may === null) may = true; } catch (e) { if (e?.code === 'invalid_argument') { may = false; tell(); } throw e; } };
  if (db) {
    const timer = setTimeout(() => { onTrouble(SLOW); }, 10000);
    db.collection('shelf').limit(500).onSnapshot((snap) => {
      if (!snap.metadata?.fromCache) { clearTimeout(timer); onTrouble(''); }
      shared = snap.docs.map((d) => ({ id: d.id, place: 'all', ...unpack(d.data()) })); read = true; tell();
    }, () => { clearTimeout(timer); read = true; tell(); onTrouble(SLOW); });
    // 棚が1人ずつだったころの作品。勝手には見せず、本人が移すまで待つ
    if (uid) db.collection('data/users/' + uid).get().then((snap) => { own = snap.docs.map((d) => ({ id: d.id, data: d.data() })); tell(); }, () => {});
  } else tell();
  return {
    /** 入れる。共通の棚に書けない人の作品は、このブラウザに残す */
    async put(id, w) {
      const o = pack(w), done = (id, place) => { tell(); return { id, place, at: o.at }; };
      if (may !== false && !here.has(id)) {
        try { await write(() => db.doc('shelf/' + id).set(o)); return done(id, 'all'); } catch (e) { if (may !== false) throw e; }
      }
      if (shared.some((q) => q.id === id)) id = freshId(); // 共通の棚の作品とは別の一点にする
      here.put(id, o); return done(id, 'here');
    },
    /** 名前・分類・お気に入り・ゴミ箱だけを変える */
    async tidy(id, f) { if (here.has(id)) { here.merge(id, f); tell(); } else await write(() => db.doc('shelf/' + id).update(f)); },
    async remove(id) {
      if (here.has(id)) { here.remove(id); tell(); return; }
      await write(() => db.doc('shelf/' + id).delete());
      if (own.some((o) => o.id === id)) { own = own.filter((o) => o.id !== id); db.doc(`data/users/${uid}/${id}`).delete().catch(() => {}); tell(); }
    },
    /** 共通の棚に入っていない自分の作品を、共通の棚へ移す */
    async gather() {
      for (const o of loose()) await write(() => db.doc('shelf/' + o.id).set({ ...o.data }));
      for (const id of here.ids()) { await write(() => db.doc('shelf/' + id).set(here.raw(id))); here.remove(id); }
      tell();
    },
  };
}
export const freshId = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
