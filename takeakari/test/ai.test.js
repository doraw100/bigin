import test from 'node:test';
import assert from 'node:assert/strict';
import { DIRECTIONS, REDRAWS, designPrompt, revisePrompt, objectReader, toLines, draw, sorry, gone } from '../js/ai.js';
import { SAMPLES } from '../js/samples.js';

const LINES = `{"plan":"中央に輪","holes":"30"}
{"title":"月の輪","idea":"静かな輪です。"}
{"k":"ring","name":"輪 {内側}","cx":100,"cy":120,"r":50,"mm":[8,4]}
{"k":"hole","name":"点\\"芯\\"","at":[[100,120,15]]}`;
/** 模擬の sample。text を size 文字ずつ流す */
const fake = (text, size = 7, end) => async (prompt, o) => { fake.got = { prompt, o }; let all = ''; for (let i = 0; i < text.length; i += size) { const delta = text.slice(i, i + size); all += delta; o.onText({ text: all, delta }); } if (end) throw end; return { text: all, truncated: false }; };

test('こまぎれに届いても、囲みや説明が混じっても、1 行ずつ読める', () => {
  for (const size of [1, 3, 50, 9999]) for (const t of [LINES, '```json\n' + LINES + '\n```', 'はい、描きます。\n' + LINES + '\n以上です。', LINES.replaceAll('\n', ' ')]) {
    const got = []; const read = objectReader((o) => got.push(o));
    for (let i = 0; i < t.length; i += size) read(t.slice(i, i + size));
    assert.equal(got.length, 4, `${size} ${t.slice(0, 12)}`); assert.equal(got[2].name, '輪 {内側}'); assert.equal(got[3].name, '点"芯"');
  }
});

test('少しくずれた行は直して読み、読めない行は飛ばす', () => {
  const got = []; const read = objectReader((o) => got.push(o));
  read('{"k":"ring","r":5,}\n{k:"hole",at:[[1,2,3],]}\n{"k":"line" "x"}\n{"k":"fill"}');
  assert.deepEqual(got.map((o) => o.k), ['ring', 'hole', 'fill']);
});

test('届いた部品から順に渡し、頼み方の決まりを守る', async () => {
  const seen = [], ctl = new AbortController(), w = await draw(fake(LINES), 'たのみ', { signal: ctl.signal, tier: 'complex', images: [new Blob(['x'])], onUpdate: (d) => seen.push([d.title, d.parts.length]) });
  assert.deepEqual(seen, [['', 0], ['月の輪', 0], ['月の輪', 1], ['月の輪', 2]]);
  assert.deepEqual([w.title, w.idea, w.parts.length, w.truncated], ['月の輪', '静かな輪です。', 2, false]);
  const { o } = fake.got; assert.equal(o.cache, false); assert.equal(o.modelTier, 'complex'); assert.equal(o.images.length, 1); assert.equal(o.signal, ctl.signal);
});

test('まとめて 1 つの JSON で返ってきても読める', async () => {
  const w = await draw(fake(JSON.stringify({ title: '輪', parts: [{ k: 'ring', cx: 100, cy: 100, r: 30 }, { k: 'nazo' }, null] })), 'x');
  assert.equal(w.parts.length, 1); assert.equal(w.title, '輪');
});

test('部品がないとき、途中で切れたとき', async () => {
  await assert.rejects(draw(fake('描けません'), 'x'), { code: 'no_design' });
  const kept = []; await assert.rejects(draw(fake(LINES, 7, { code: 'upstream' }), 'x', { onUpdate: (d) => kept.push(d.parts.length) }), { code: 'upstream' }); assert.equal(kept.at(-1), 2);
});

test('頼む文に、題材・上限・紙の大きさ・方向が入る', () => {
  for (const cap of [60, 120, 180]) for (const dir of DIRECTIONS) { const p = designPrompt({ motif: '松と鶴', dir, cap, W: 200, H: 260 }); for (const s of ['「松と鶴」', `最大${cap}個`, '幅200×高さ260', dir.ask, '2,4,6,8,10,12,14,15']) assert.ok(p.includes(s), s); assert.ok(!p.includes('undefined')); }
  const p = designPrompt({ motif: '', dir: REDRAWS[0], cap: 120, W: 200, H: 260, picture: true, avoid: '前の案' }); assert.ok(p.includes('添付した画像') && p.includes('「前の案」とは') && !p.includes('undefined'));
  const s = SAMPLES[0], q = revisePrompt({ work: s, ask: '目を大きく', cap: 180, W: 200, H: 260, n: 173, look: true }); assert.ok(q.includes('目を大きく') && q.includes('穴は173個') && q.includes(toLines(s)) && q.includes('添付画像は'));
});

test('いまの図案を文字にして読み直すと、同じ部品になる', () => {
  for (const s of SAMPLES) { const got = []; objectReader((o) => got.push(o))(toLines(s)); assert.deepEqual(got.slice(1), s.parts); }
});

test('うまくいかないときのことば', () => {
  assert.equal(sorry({ code: 'cancelled' }), '');
  for (const code of ['not_granted', 'rate_limited', 'session_expired', 'image_rejected', 'images_unavailable', 'refused', 'prompt_too_large', 'sampling_disabled', 'no_design', 'upstream', undefined]) assert.match(sorry({ code }), /。$/);
  assert.notEqual(sorry({ code: 'rate_limited', reason: 'usage_limit' }), sorry({ code: 'rate_limited' }));
  assert.ok(gone({ code: 'not_granted' }) && !gone({ code: 'rate_limited' }) && !gone(new Error('x')));
});
