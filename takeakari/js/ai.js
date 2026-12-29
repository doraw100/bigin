// Claude に図案を設計してもらう部分
//
// Claude には絵ではなく「線・輪・面・散らし・穴」の設計データを、1 行に 1 つの JSON で書いてもらう。
// 届いた行からすぐ読み取れるので、画面では穴がひとつずつ灯っていく。
// 穴の径・数・間隔の決まりは engine.js が守らせるので、ここでは「よい絵になること」だけを頼む。

import { SAMPLES } from './samples.js';
import { fitSizes } from './guide.js';

// 3 案の方向。同じ題材でも、違う見どころの図案になるようにする
export const DIRECTIONS = [
  { id: 'bold', label: '主役', ask: '題材そのものを主役に、画面いっぱいに大きく描く。背景はほとんど入れない。ひと目で何か分かる、いちばん特徴の出る向き（横から・上から・正面）を選ぶ。' },
  { id: 'scene', label: '情景', ask: '題材に、季節や物語を感じる脇役を1〜3つ添えた情景にする。主役は画面の高さの半分以上を保ち、脇役は小さな穴で控えめに。奥行きや動き（流れ・傾き・見上げる向き）を出す。' },
  { id: 'crest', label: '文様', ask: '題材を家紋や和柄のように整理して、左右対称（flip）か回転対称（spin）の飾り文様にする。花びら・羽・波などは1つ分の輪郭を line で正しくたどり、それを複製する。形を単純にし、くり返しの美しさと大小の穴のリズムで見せる。題材が何かは分かるようにする。' },
];
// 画像から描き起こすときの方向
export const REDRAWS = [
  { id: 'faithful', label: '忠実に', ask: '添付画像の形・配置・比率を、できるだけ忠実に写す。全体を紙面いっぱいに置き、細かすぎる部分は思いきって省く。' },
  { id: 'essence', label: '要点だけ', ask: '添付画像のいちばん特徴的な部分だけを選び、大きく描き直す。それだけを見ても元の画像だと分かることを優先し、細かい文字や飾りは省く。' },
];

const js = (o) => JSON.stringify(o);
/** 設計データを、Claude とやりとりする「1 行 1 部品」の文字にする */
export const toLines = (w) => [js({ title: w.title, idea: w.idea }), ...w.parts.map(js)].join('\n');
const sample = (id) => SAMPLES.find((s) => s.id === id);

// 穴の数に見合った描き込み方。上限は自由に選べるので、近い段の書き方を使い、線の長さは数に合わせて決める
const AMOUNTS = [
  [50, '部品は1〜4個。主役ひとつの外側の形だけを、いちばん単純な姿で切れ目なくたどる。中は目や芯など大きめの穴を1〜3個だけ。脇役・内側の線・背景は描かない（方向に脇役の指示があっても、穴1〜3個の点で添えるだけ）。細い突起や細かい凹凸は省く。'],
  [80, '部品は2〜6個。主役ひとつの外側の形を切れ目なくたどり、中は特徴を決める線1〜2本と目や芯だけ。脇役は小さなものをひとつまで。'],
  [140, '部品は4〜9個。主役に6〜7割の穴を使い、残りで細部か脇役をひとつ。'],
  [200, '部品は7〜16個。主役を細部まで描き込み、2〜4mmの細かい光で奥行きや質感を足す。'],
  [1e9, '部品は10〜24個。主役を細部まで描き込み、脇役や背景も2〜4mmの細かい光で加えて、奥行きのある絵にする。'],
];
// 使い手が選んだ穴の大きさ。len = 穴 1 個あたりの線の長さ(mm)
const HOLES = {
  small: { len: 7.6, near: '10mm', use: '使う径は 2,4,6 だけ（依頼主の希望）。細い光の線で見せる図案にする', vary: '穴の大小で描き分ける。主役の輪郭は4〜6、見せ場は6、奥や細部は2。細い線の流れ、くり返し、繊細な形を見どころにする' },
  mixed: { len: 8.9, near: '12mm', use: '', vary: '穴の大小で描き分ける。主役の輪郭は6〜10、見せ場は12〜15、奥や細部は2〜4。4種類以上の径を使う' },
  large: { len: 12.5, near: '20mm', use: '使う径は 8,10,12,14,15 だけ（依頼主の希望）。大きな光で力強く見せる図案にする。細かい形は表せないので、太くて単純な姿に置きかえる', vary: '穴の大小で描き分ける。主役の輪郭は10〜12、見せ場は14〜15、脇役は8。細い突起・細かい凹凸・込み入った内側の線は描かない' },
};
const holeOf = (hole) => HOLES[hole] || HOLES.mixed;
const amount = (cap, hole) => `${AMOUNTS.find(([n]) => cap <= n)[1].replaceAll('2〜4mm', hole === 'large' ? '8mm' : '2〜4mm')}線の長さは合計${Math.min(1500, Math.round((cap * holeOf(hole).len) / 10) * 10)}mmまで（spin や flip の複製分も含む）。`;

const rules = (cap, W, H, hole) => `あなたは竹あかり（竹に丸い穴をあけ、中の灯りで絵を浮かび上がらせる工芸）の一流の図案家です。
絵そのものではなく「設計データ」を書いてください。線や輪を書けば、アプリがその上に丸い穴を等間隔に並べます。

# 紙面と穴
- 幅${W}×高さ${H}（mm）。左上が(0,0)、右が+x、下が+y。ふちから6mm以上内側に描く
- 竹に巻くので、正面から一度に見えるのは中央の幅130mmほど。主役の見せ場（顔・目・花の芯）は x=45〜155 に置く
- 穴の直径は 2,4,6,8,10,12,14,15 だけ。${holeOf(hole).use && `${holeOf(hole).use}。`}穴は全部で最大${cap}個。${amount(cap, hole)}
- 線の上の穴の中心間隔は、2mm穴で6mm、4mmで8mm、6mmで10mm、8mmで13mm、10mmで15mm、12mmで18mm、15mmで21mm。竹が割れるので、穴のふち同士は4mm以上、8mm以上の穴が縦に並ぶところは5mm以上あける。線の長さから部品ごとの穴の数を見積もり、合計が上限の7〜9割に収まるようにする
- 上限を超えると、線の間隔が広がって形がぼやけ、後ろに書いた部品から消える。大事な部品から順に書く

# 部品（1行に1つ、kで種類を選ぶ）
線     {"k":"line","name":"背中","pts":[[60,40],[90,52],[110,90]],"mm":6}
       pts は、なめらかな曲線が順に通る点。輪郭は、ひと筆で描くように12〜30点で形を正確にたどる。閉じた形は "closed":true
       角ばった形は pts の代わりに "d":"M20 40 L60 90 L100 40 Z"（SVGパス、絶対座標）。角には必ず穴が来る
       "mm":[2,6,12,4] のように並べると、始点から終点へ穴の大きさが移り変わる（筆の抑揚になる）
輪     {"k":"ring","name":"花の芯","cx":100,"cy":90,"r":30,"mm":6}   楕円は rx,ry,rot（度）。"n":12 で個数、"mm":[8,4] で大小交互
面     {"k":"fill","name":"葉","pts":[…]か"d":"…","mm":[8,4],"dir":"out"}   閉じた形の中を敷きつめる。dir は大きさが変わる向き：out（中心から外）/down/right
散らし {"k":"scatter","name":"星","box":[x0,y0,x1,y1],"n":10,"mm":[6,2,4,2],"clear":10}   clear はほかの穴から離す距離
穴     {"k":"hole","name":"目","at":[[88,60,10],[112,60,10]]}   1つずつ [x,y,径]
どの部品にも足せる：
"spin":{"n":5,"cx":100,"cy":120} 中心のまわりに回転して n 個に複製 ／ "flip":100 縦線 x=100 で左右に反転して複製 ／ "gap":1.4 穴の間隔の倍率（0.7〜2）。主役の輪郭には使わない

# よい竹あかりのこつ
- 暗い竹に光の点だけが浮かぶ。色も塗りもないので、輪郭（シルエット）だけで何か分かる姿にする。その題材らしさを決める特徴を、少し大げさに描く
- 主役は紙面の高さか幅の7割以上を使って大きく描く。形は実物の比率を思い出し、主な部分の位置と大きさを決めてから座標にする
- 輪郭は必ず line（か ring）で切れ目なくたどる。hole は、目・芯・飾りの点だけに使う。つながる線は端の座標をそろえる
- ${holeOf(hole).vary}
- 並ぶ線どうしは${holeOf(hole).near}以上あける（2mm穴どうしなら8mm）。これより近いと1つの塊に見えるので、細い部分は1本の線か、並べた穴で表す
- 何もない暗い場所を残す。余白があるほど光が引き立つ
- 写実の細部や小さな文字は点では読めないので描かない

# 書き方
1行目：{"plan":"構図の覚え書き。主な部分の位置と大きさを座標で、120字以内","holes":"部品ごとの穴の見積もりと合計（例：輪郭24＋目2＋ひれ8＝34）"}
2行目：{"title":"作品名（12字以内）","idea":"見どころを1〜2文。やさしい日本語で、使い手に話すように"}
3行目から：部品を大事な順に、1行に1つ。
JSON以外の文（説明やコードの囲み）は書かない。`;

const examples = (ids, hole) => ids.map((id) => { const s = sample(id); return `「${s.title}」（最大${s.cap}個）\n${toLines({ ...s, parts: fitSizes(s.parts, hole) })}`; }).join('\n\n');

/** 新しい図案を頼む文。o: {motif, dir(DIRECTIONS の 1 つ), cap, hole(穴の大きさ), W, H, picture(画像つきか), avoid(前に出した案。ちがう構図にしたいとき)} */
export function designPrompt({ motif, dir, cap, hole, W, H, picture, avoid }) {
  return `${rules(cap, W, H, hole)}

# 手本（書き方の参考。形をそのまま使い回さない）
${examples(cap <= 80 ? ['yuki', 'usagi'] : ['usagi', 'yuki'], hole)}

# 今回の依頼
${picture ? `添付した画像を、竹あかりの図案に描き起こしてください。写すのは主題のロゴや絵だけ。写真に写りこんだ背景・影・まわりの物は描かない。${motif ? `\n依頼主からの補足：「${motif}」` : ''}` : `題材：「${motif}」`}
方向：${dir.ask}
文字が必要なときは、1文字を縦5〜7個の点で書き、"hole" で1画ずつ並べる。字の高さは35mm以上、点の中心間隔は径+4mm以上（8mm以上の穴は径+5mm）。
${avoid ? `前に出した案「${avoid}」とは、向き・姿・構図を変える。\n` : ''}穴は最大${cap}個。`;
}

/** 穴を並べたら形がくずれたときに、描き直してもらうための書き足し。keep = 残った輪郭の割合 */
export const againNote = (title, keep) => `\n前に出した案${title ? `「${title}」` : ''}は、穴を並べると主役の輪郭の約${Math.max(1, Math.round((1 - keep) * 10))}割が欠け、何の絵か分からなくなりました。今度は、主役の輪郭を大きく単純な形で描き、線の長さの合計を前の7割以下にする。近い線は1本にまとめ、脇役と細部は省く。`;

/** いまの図案をことばで直してもらう文。w: {title,idea,parts}、n: いまの穴の数、look: 絵を添えるか */
export function revisePrompt({ work, ask, cap, hole, W, H, n, look }) {
  return `${rules(cap, W, H, hole)}

# いまの図案（穴は${n}個）
${toLines(work)}
${look ? '\n添付画像は、いまの図案に灯りをともした様子（平らに広げたもの）。設計データと見くらべて判断する。\n' : ''}
# 直してほしいこと
${ask}

直したあとの図案全体を、上の「書き方」のとおり書いてください。plan には何をどう直すかを書く。変えなくてよい部品は、一字一句そのまま書き写す。穴は最大${cap}個。`;
}

// 「仕上げを見てもらう」ときの頼み方
export const POLISH = `題材がひと目で伝わるかを、初めて見る人の目で厳しく確かめて仕上げてください。
- 何か分かりにくい部分、比率がおかしい部分、線が混み合って塊に見える部分を描き直す
- 主役の輪郭をはっきりさせ、見せ場に大きな穴、脇に小さな穴という強弱をつける
- 作者のねらい（構図・題材）は変えない`;

/** 流れてくる文字から、{…} を 1 つずつ取り出す。改行や囲み、途中の説明文が混じっていてもよい */
export function objectReader(onObject) {
  let buf = '', depth = 0, start = -1, str = false, esc = false, i = 0;
  return (delta) => {
    buf += delta;
    for (; i < buf.length; i++) {
      const c = buf[i];
      if (str) { if (esc) esc = false; else if (c === '\\') esc = true; else if (c === '"') str = false; continue; }
      if (c === '"') { if (depth) str = true; }
      else if (c === '{') { if (!depth++) start = i; }
      else if (c === '}' && depth && !--depth) {
        const s = buf.slice(start, i + 1);
        let o = null;
        try { o = JSON.parse(s); } catch { try { o = JSON.parse(s.replace(/,\s*([}\]])/g, '$1').replace(/([{,]\s*)([a-z]+)\s*:/gi, '$1"$2":')); } catch { /* 読めない行は飛ばす */ } }
        if (o) onObject(o);
      }
    }
    if (!depth) { buf = ''; i = 0; start = -1; } else if (start > 0) { buf = buf.slice(start); i -= start; start = 0; }
  };
}

const KINDS = ['line', 'ring', 'fill', 'scatter', 'hole'];
const text = (v, n) => (typeof v === 'string' ? v.replace(/\s+/g, ' ').trim().slice(0, n) : '');

/**
 * Claude に頼んで設計データを受け取る。
 * ask = window.claude の sample 関数。onUpdate({plan,title,idea,parts}) は 1 つ読めるたびに呼ばれる
 */
export async function draw(ask, prompt, { images, signal, onUpdate } = {}) {
  const w = { plan: '', title: '', idea: '', parts: [] };
  const read = objectReader((o) => {
    if (typeof o.plan === 'string') w.plan = text(o.plan, 400);
    if (typeof o.title === 'string') w.title = text(o.title, 40);
    if (typeof o.idea === 'string') w.idea = text(o.idea, 300);
    for (const p of Array.isArray(o.parts) ? o.parts : [o]) if (p && KINDS.includes(p.k)) w.parts.push(p);
    onUpdate?.(w);
  });
  const opt = { cache: false, modelTier: 'default', signal, onText: ({ delta }) => read(delta) };
  if (images?.length) opt.images = images;
  const r = await ask(prompt, opt);
  if (!w.parts.length) throw { code: 'no_design', message: 'no parts' };
  return { ...w, truncated: !!r?.truncated };
}

/** うまくいかなかったときに、画面に出すことば */
export function sorry(e) {
  switch (e?.code) {
    case 'cancelled': return '';
    case 'not_granted': return 'Claudeを使う許可がありませんでした。ページを開き直すと、もう一度たずねる画面が出ます。';
    case 'rate_limited': return e.reason === 'usage_limit' ? 'ご契約のClaudeの利用上限に達しています。時間をおいてからお試しください。' : 'Claudeが混み合っています。1分ほど待ってから、もう一度押してください。';
    case 'session_expired': return 'ログインの期限が切れました。Claudeにログインし直してください。';
    case 'image_rejected': return 'この画像は読み取れませんでした。JPEGかPNGの別の画像でお試しください。';
    case 'images_unavailable': return 'この画面では画像をClaudeに見せられません。「前の案に戻す」で、写しとった図案に戻れます。';
    case 'refused': return 'この題材は描けませんでした。ことばを変えてお試しください。';
    case 'prompt_too_large': return '図案の部品が多すぎて送れませんでした。部品の少ない図案でお試しください。';
    case 'sampling_disabled': case 'not_declared': case 'capability_disabled': case 'capability_removed': return 'この画面ではClaudeを使えません。Claudeにログインして開いてください。';
    case 'no_design': case 'empty_completion': return '図案を受け取れませんでした。ことばを少し変えて、もう一度お試しください。';
    default: return '通信が途切れました。もう一度お試しください。';
  }
}
// この先この画面では使えない、という種類のエラーか
export const gone = (e) => ['not_granted', 'sampling_disabled', 'not_declared', 'capability_disabled', 'capability_removed'].includes(e?.code);
