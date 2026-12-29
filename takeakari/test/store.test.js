import test from 'node:test';
import assert from 'node:assert/strict';
import { pack, unpack, arrange, groupsOf } from '../js/store.js';
import { SAMPLES } from '../js/samples.js';
import { makeWork, build } from '../js/work.js';

const o = (id, title, n, at, f = {}) => ({ id, title, at, holes: Array(n).fill({}), group: '', star: false, gone: 0, ...f });
const list = [o('a', 'ロゴ大', 137, 5, { group: 'ロゴ' }), o('b', '金魚', 92, 3, { star: true, group: '見本' }), o('c', 'うさぎ', 66, 9), o('d', '古い', 10, 1, { gone: 7, group: '昔' })];
const ids = (v) => arrange(list, v).map((x) => x.id).join('');

test('分類・お気に入り・ゴミ箱でしぼり、並べかえる', () => {
  assert.equal(ids(), 'cab'); assert.equal(ids({ group: 'star' }), 'b'); assert.equal(ids({ group: 'trash' }), 'd'); assert.equal(ids({ group: 'none' }), 'c'); assert.equal(ids({ group: 'g:ロゴ' }), 'a');
  assert.equal(ids({ sort: 'few' }), 'cba'); assert.equal(ids({ sort: 'many' }), 'abc'); assert.deepEqual(groupsOf(list), ['ロゴ', '見本'].sort((a, b) => a.localeCompare(b, 'ja')));
});
test('ひらがなとカタカナを区別せずにさがす', () => { assert.equal(ids({ find: 'ウサギ' }), 'c'); assert.equal(ids({ find: ' ろご ' }), 'a'); assert.equal(ids({ find: 'ない' }), ''); });
test('整理の情報も保存され、前の版の作品も開ける', () => {
  const w = build(makeWork(SAMPLES[0])), u = unpack(pack({ ...w, group: '夏', star: true, dia: 100, light: 'candle' }));
  assert.deepEqual([u.group, u.star, u.gone, u.holes.length], ['夏', true, 0, w.holes.length]);
  const { group, star, gone, ...old } = pack({ ...w, dia: 100, light: 'candle' }), v = unpack(old); assert.deepEqual([v.group, v.star, v.gone], ['', false, 0]);
});
