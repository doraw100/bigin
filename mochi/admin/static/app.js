// Mochi parent app (no build step, plain JavaScript)
"use strict";

const $ = (sel, el = document) => el.querySelector(sel);
const view = $("#view");
const ROLE = { child: "子ども", parent: "保護者", other: "その他" };
const LEVEL = { beginner: "はじめて", elementary: "単語が少しわかる", intermediate: "簡単な会話ができる" };
const USD_JPY = 150;
let token = safeGet("mochi_token");
let pollTimer = null;

function safeGet(k) { try { return localStorage.getItem(k); } catch { return null; } }
function safeSet(k, v) { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch {} }
function esc(s) { return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg; t.hidden = false;
  clearTimeout(toast.timer); toast.timer = setTimeout(() => (t.hidden = true), 2800);
}

async function api(path, opts = {}) {
  const headers = opts.body instanceof FormData ? {} : { "Content-Type": "application/json" };
  if (token) headers.Authorization = "Bearer " + token;
  const res = await fetch(path, { ...opts, headers: { ...headers, ...(opts.headers || {}) } });
  $("#online").classList.toggle("on", res.ok || res.status < 500);
  if (res.status === 401 && path !== "/api/login") { token = null; safeSet("mochi_token", null); showLogin(); throw new Error("ログインしてください"); }
  const data = res.headers.get("content-type")?.includes("json") ? await res.json() : null;
  if (!res.ok) throw new Error(data?.detail ? (typeof data.detail === "string" ? data.detail : "入力内容を確認してください") : "エラーが発生しました");
  return data;
}
const post = (p, body) => api(p, { method: "POST", body: body instanceof FormData ? body : JSON.stringify(body ?? {}) });
const put = (p, body) => api(p, { method: "PUT", body: JSON.stringify(body) });
const del = p => api(p, { method: "DELETE" });

// ---------- login ----------
async function showLogin() {
  $("#tabs").hidden = true;
  clearInterval(pollTimer);
  const s = await fetch("/api/setup").then(r => r.json()).catch(() => ({ pin_set: true }));
  const first = !s.pin_set;
  view.innerHTML = `
    <div class="card stack" style="margin-top:40px;text-align:center">
      <h2>${first ? "はじめに保護者用の PIN を決めてください" : "保護者用 PIN を入力"}</h2>
      <p class="muted">${first ? "4〜12桁の数字です。家族の登録や設定の変更に使います。" : ""}</p>
      <input id="pin" class="pin" type="password" inputmode="numeric" autocomplete="current-password" maxlength="12">
      ${first ? `<input id="pin2" class="pin" type="password" inputmode="numeric" placeholder="もう一度" maxlength="12">` : ""}
      <button id="go">${first ? "設定してはじめる" : "ログイン"}</button>
    </div>`;
  $("#go").onclick = async () => {
    const pin = $("#pin").value;
    if (first && pin !== $("#pin2").value) return toast("PIN が一致しません");
    try {
      const r = await post(first ? "/api/setup" : "/api/login", { pin });
      token = r.token; safeSet("mochi_token", token);
      start();
    } catch (e) { toast(e.message); }
  };
}

// ---------- tabs ----------
function start() {
  $("#tabs").hidden = false;
  document.querySelectorAll("#tabs button").forEach(b => (b.onclick = () => go(b.dataset.tab)));
  const tab = location.hash.slice(1);
  go(["home", "family", "logs", "settings"].includes(tab) ? tab : "home");
}
function go(tab, arg) {
  clearInterval(pollTimer);
  document.querySelectorAll("#tabs button").forEach(b => b.classList.toggle("on", b.dataset.tab === tab));
  history.replaceState(null, "", "#" + tab);
  ({ home: showHome, family: showFamily, logs: showLogs, settings: showSettings, person: showPerson, session: showSession }[tab] || showHome)(arg)
    .catch(e => toast(e.message));
}

// ---------- home ----------
async function showHome() {
  const render = async () => {
    const s = await api("/api/status");
    $("#title").textContent = s.robot_name;
    const pct = s.budget_usd ? Math.min(100, (s.month_cost_usd / s.budget_usd) * 100) : 0;
    const people = Object.fromEntries(s.talk_today.map(p => [p.person_id, p.name]));
    view.innerHTML = `
      ${s.unseen_alerts ? `<div class="card stack" id="alerts-card" style="cursor:pointer;border:2px solid #c0492f">
        <div class="row"><div class="grow"><h3>⚠️ 確かめてほしい会話があります</h3></div><span class="badge">${s.unseen_alerts} 件</span></div>
        <div class="muted">押すと内容を見られます</div></div>` : ""}
      ${s.live ? liveCard(s.live, people) : ""}
      <div class="card stack">
        <div class="row"><div class="grow"><h3>いまの様子</h3></div>
          <span class="badge ${s.in_conversation ? "good" : ""}">${s.in_conversation ? "おしゃべり中" : s.quiet_hours ? "おやすみ時間" : "待機中"}</span></div>
        <div class="muted">${s.in_conversation && s.current_person ? `話している人：${esc(people[s.current_person] || "")}` : ""}
          ${s.visible_people.length ? `<br>見えている人：${s.visible_people.map(id => esc(people[id] || "")).join("、")}` : ""}</div>
        ${s.last_heard ? `<div class="bubble person">${esc(s.last_heard)}</div>` : ""}
        ${s.last_said ? `<div class="bubble robot">${esc(s.last_said)}</div>` : ""}
        <div class="muted">マイク ${s.mic ? "✅" : "—"}　カメラ ${s.camera ? "✅" : "—"}</div>
        ${s.in_conversation ? `<button class="sub" id="end">会話を終わらせる</button>` : ""}
      </div>
      ${s.live ? "" : latencyCard(s.latency)}
      <div class="card stack">
        <h3>今月の AI 利用料</h3>
        <div class="row"><span class="big">約 ${s.month_cost_jpy.toLocaleString()} 円</span>
          <span class="muted grow" style="text-align:right">上限 約 ${Math.round(s.budget_usd * USD_JPY).toLocaleString()} 円</span></div>
        <div class="meter ${pct >= 90 ? "over" : ""}"><i style="width:${pct}%"></i></div>
        <div class="muted">上限に達すると、その月はおしゃべりをお休みします。</div>
      </div>
      <div class="card">
        <h3>今日おしゃべりした時間</h3>
        ${s.talk_today.length ? s.talk_today.map(p => `
          <div class="stack" style="margin:10px 0">
            <div class="row"><span class="grow">${esc(p.name)}</span><span class="muted">${p.minutes} 分${p.limit ? ` / ${p.limit} 分` : ""}</span></div>
            ${p.limit ? `<div class="meter ${p.minutes >= p.limit ? "over" : ""}"><i style="width:${Math.min(100, (p.minutes / p.limit) * 100)}%"></i></div>` : ""}
          </div>`).join("") : `<p class="muted">まだ家族が登録されていません。「家族」タブから登録しましょう。</p>`}
      </div>`;
    const ac = $("#alerts-card"); if (ac) ac.onclick = () => go("logs");
    const end = $("#end");
    if (end) end.onclick = () => post("/api/robot/end-conversation").then(() => toast("会話を終わらせました"));
  };
  await render();
  pollTimer = setInterval(() => render().catch(() => {}), 4000);
}

const LIVE_STATE = { idle: "待機中（登録した人が見えたら話しかけます）", starting: "つないでいます…", live: "おしゃべり中", closing: "終わっています…" };
function liveCard(l, people) {
  const pct = l.limit_minutes ? Math.min(100, (l.minutes_today / l.limit_minutes) * 100) : 0;
  return `
    <div class="card stack">
      <div class="row"><div class="grow"><h3>GPT-Live</h3></div>
        <span class="badge ${l.state === "live" ? "good" : ""}">${l.state === "live" && l.standby ? "黙っているので待機中" : LIVE_STATE[l.state] || l.state}</span></div>
      ${l.person ? `<div class="muted">話している人：${esc(l.person)}</div>` : ""}
      <div class="row"><span class="grow">今日の会話</span><span class="muted">${l.minutes_today} 分${l.limit_minutes ? ` / ${l.limit_minutes} 分` : ""}</span></div>
      ${l.limit_minutes ? `<div class="meter ${pct >= 100 ? "over" : ""}"><i style="width:${pct}%"></i></div>` : ""}
      ${l.blocked.map(b => `<div class="muted">${esc(people[b.person_id] || "")}：${esc(b.why)}</div>`).join("")}
      ${l.error ? `<div class="muted">⚠️ ${esc(l.error)}</div>` : ""}
    </div>`;
}

// How long the child waits for an answer, and where the time goes.
const LAT_PARTS = [["wait", "話し終わりを待つ"], ["hear", "聞き取り（耳）"], ["think", "返事を考える（AI）"], ["voice", "声にする（口）"]];
function latencyCard(lat) {
  if (!lat) return `<div class="card stack"><h3>返事の速さ</h3><p class="muted">ロボットとおしゃべりすると、話し終わってから返事が始まるまでの時間がここに表示されます。</p></div>`;
  const a = lat.average, total = a.total || 0.01;
  const verdict = total <= 2 ? ["good", "自然なテンポです"] : total <= 3 ? ["", "少し間があります"] : ["over", "遅めです"];
  const slowest = LAT_PARTS.filter(([k]) => k !== "wait").sort((x, y) => a[y[0]] - a[x[0]])[0];
  const hint = total > 3 && slowest[0] === "hear"
    ? "聞き取りに時間がかかっています。「耳」をクラウドの音声認識に切り替えると速くなります。"
    : total > 3 ? `いちばん時間がかかっているのは「${slowest[1]}」です。` : "";
  return `
    <div class="card stack">
      <div class="row"><div class="grow"><h3>返事の速さ</h3></div><span class="badge ${verdict[0] === "good" ? "good" : ""}">${verdict[1]}</span></div>
      <div class="row"><span class="big">約 ${a.total} 秒</span><span class="muted grow" style="text-align:right">直近 ${lat.turns} 回の平均<br>前回 ${lat.last.total} 秒</span></div>
      ${LAT_PARTS.map(([k, label]) => `
        <div class="row"><span class="grow">${label}</span><span class="muted">${a[k]} 秒</span></div>
        <div class="meter ${k === slowest[0] && total > 3 ? "over" : ""}"><i style="width:${Math.min(100, (a[k] / total) * 100)}%"></i></div>`).join("")}
      <div class="muted">話し終わってから 2 秒以内なら自然な会話のテンポです。${hint}</div>
    </div>`;
}

// ---------- family ----------
async function showFamily() {
  const people = await api("/api/people");
  view.innerHTML = `
    <h2>家族</h2>
    <p class="muted">登録した人は、顔と声で見分けられます。お客さんは記録しません。</p>
    <div class="card">
      ${people.map(p => `
        <div class="list-item" data-id="${p.id}" style="cursor:pointer">
          <div class="avatar">${p.role === "child" ? "🧒" : p.role === "parent" ? "🧑" : "🙂"}</div>
          <div class="grow"><b>${esc(p.name)}</b> <span class="badge">${ROLE[p.role]}</span>
            <div class="muted">顔 ${p.face_count ? `✅ ${p.face_count}枚` : "未登録"}・声 ${p.voice_count ? `✅ ${p.voice_count}件` : "未登録"}</div></div>
          <span class="muted">›</span>
        </div>`).join("") || `<p class="muted">まだ誰も登録されていません。</p>`}
    </div>
    <button id="add" style="width:100%">＋ 家族を追加</button>`;
  view.querySelectorAll(".list-item").forEach(el => (el.onclick = () => go("person", +el.dataset.id)));
  $("#add").onclick = () => personForm();
}

function personForm(p = { name: "", role: "child", age: "", english_level: "beginner", interests: [], notes: "" }) {
  const isNew = !p.id;
  view.innerHTML = `
    <button class="back" id="back">‹ 戻る</button>
    <h2>${isNew ? "家族を追加" : "情報を編集"}</h2>
    <div class="card">
      <label>名前（ロボットが呼ぶ名前。ローマ字かカタカナ）</label><input id="f-name" value="${esc(p.name)}" maxlength="40">
      <label>立場</label><select id="f-role">${Object.entries(ROLE).map(([k, v]) => `<option value="${k}" ${p.role === k ? "selected" : ""}>${v}</option>`).join("")}</select>
      <label>年齢</label><input id="f-age" type="number" inputmode="numeric" min="0" max="120" value="${p.age ?? ""}">
      <div class="muted">GPT-Live では、年齢が入っていて 13 歳以上の人とだけ話します。18 歳未満の人には、年齢に合った話題に限り、気になる言葉があればお知らせします。</div>
      <div id="lvl"><label>英語のレベル</label><select id="f-level">${Object.entries(LEVEL).map(([k, v]) => `<option value="${k}" ${p.english_level === k ? "selected" : ""}>${v}</option>`).join("")}</select></div>
      <label>好きなもの（カンマ区切り。例：dinosaurs, soccer）</label><input id="f-int" value="${esc((p.interests || []).join(", "))}">
      <label>ロボットへのメモ（例：「恐竜の話が好き。早口は苦手」）</label><textarea id="f-notes" maxlength="500">${esc(p.notes)}</textarea>
      <div class="btns" style="margin-top:14px"><button id="save">保存</button></div>
    </div>`;
  const syncLevel = () => ($("#lvl").hidden = $("#f-role").value !== "child");
  $("#f-role").onchange = syncLevel; syncLevel();
  $("#back").onclick = () => (isNew ? go("family") : go("person", p.id));
  $("#save").onclick = async () => {
    const body = {
      name: $("#f-name").value.trim(), role: $("#f-role").value,
      age: $("#f-age").value ? +$("#f-age").value : null, english_level: $("#f-level").value,
      interests: $("#f-int").value.split(/[,、]/).map(s => s.trim()).filter(Boolean), notes: $("#f-notes").value,
    };
    if (!body.name) return toast("名前を入力してください");
    try {
      const saved = isNew ? await post("/api/people", body) : await put(`/api/people/${p.id}`, body);
      toast("保存しました"); go("person", saved.id);
    } catch (e) { toast(e.message); }
  };
}

async function showPerson(id) {
  const p = await api(`/api/people/${id}`);
  view.innerHTML = `
    <button class="back" id="back">‹ 家族</button>
    <div class="row"><div class="avatar">${p.role === "child" ? "🧒" : "🧑"}</div>
      <div class="grow"><h2 style="margin:0">${esc(p.name)}</h2>
      <div class="muted">${ROLE[p.role]}${p.age ? `・${p.age}歳` : ""}${p.role === "child" ? `・${LEVEL[p.english_level]}` : ""}</div></div>
      <button class="sub" id="edit">編集</button></div>

    <div class="card stack">
      <h3>顔の登録 <span class="badge ${p.face_count ? "good" : ""}">${p.face_count ? p.face_count + "枚" : "未登録"}</span></h3>
      <p class="muted">正面・少し横向きなど 3〜5 枚登録すると認識しやすくなります。写真そのものは保存せず、顔の特徴の数値だけを残します。</p>
      <div class="btns">
        <button id="photo">📷 スマホで撮る</button>
        <button class="sub" id="cam">ロボットのカメラで登録</button>
        ${p.face_count ? `<button class="danger" id="clear-face">消去</button>` : ""}
      </div>
      <input type="file" accept="image/*" capture="user" id="file" class="hidden-input">
    </div>

    <div class="card stack">
      <h3>声の登録 <span class="badge ${p.voice_count ? "good" : ""}">${p.voice_count ? p.voice_count + "件" : "未登録"}</span></h3>
      <p class="muted">ボタンを押したら、ロボットの近くで 6 秒ほど話してください（例：「Hello Mochi! I like apples and bananas. My favorite color is blue.」）。抱っこ中などカメラに映らないときも、声で見分けられます。</p>
      <div class="btns">
        <button id="rec">🎤 ロボットのマイクで録音</button>
        ${p.voice_count ? `<button class="danger" id="clear-voice">消去</button>` : ""}
      </div>
    </div>

    <div class="card stack" id="level-card"><h3>GPT-Live での話し方</h3><p class="muted">読み込み中…</p></div>

    <div class="card">
      <h3>ロボットが覚えていること</h3>
      ${p.memories.map(m => `<div class="list-item"><div class="grow">${esc(m.text)}<div class="muted">${m.created_at.slice(0, 10)}</div></div><button class="sub" data-mem="${m.id}">削除</button></div>`).join("")
        || `<p class="muted">まだありません。おしゃべりが終わるたびに、好きなものや出来事を少しずつ覚えます。</p>`}
    </div>
    <button class="danger" id="remove" style="width:100%">この人の登録を削除</button>`;

  $("#back").onclick = () => go("family");
  $("#edit").onclick = () => personForm(p);
  showLevel(id).catch(e => ($("#level-card").innerHTML = `<p class="muted">${esc(e.message)}</p>`));
  $("#photo").onclick = () => $("#file").click();
  $("#file").onchange = async e => {
    const f = e.target.files[0]; if (!f) return;
    const fd = new FormData(); fd.append("photo", f);
    toast("登録中…");
    try { await post(`/api/people/${id}/face`, fd); toast("顔を登録しました"); showPerson(id); } catch (err) { toast(err.message); }
  };
  $("#cam").onclick = () => run(`/api/people/${id}/face/capture`, "ロボットの正面に立ってください…", "顔を登録しました", id);
  $("#rec").onclick = () => run(`/api/people/${id}/voice/record?seconds=6`, "録音中です。6 秒ほど話してください…", "声を登録しました", id);
  const cf = $("#clear-face"); if (cf) cf.onclick = () => confirm("顔の登録を消去しますか？") && del(`/api/people/${id}/face`).then(() => showPerson(id));
  const cv = $("#clear-voice"); if (cv) cv.onclick = () => confirm("声の登録を消去しますか？") && del(`/api/people/${id}/voice`).then(() => showPerson(id));
  view.querySelectorAll("[data-mem]").forEach(b => (b.onclick = () => del(`/api/memories/${b.dataset.mem}`).then(() => showPerson(id))));
  $("#remove").onclick = async () => {
    if (!confirm(`${p.name} さんの登録（顔・声・記憶）をすべて削除しますか？`)) return;
    await del(`/api/people/${id}`); toast("削除しました"); go("family");
  };
}

async function showLevel(id) {
  const l = await api(`/api/people/${id}/level`);
  const opts = (names, v) => Object.entries(names).map(([k, t]) => `<option value="${k}" ${+k === v ? "selected" : ""}>${k}：${esc(t)}</option>`).join("");
  $("#level-card").innerHTML = `
    <h3>GPT-Live での話し方</h3>
    ${l.can_talk ? "" : `<p class="muted">⚠️ ${esc(l.why_not)}</p>`}
    <p class="muted">いま：${esc(l.describe)}${l.saved ? "" : "（年齢と英語のレベルから決めた最初の値）"}</p>
    <label>ことばの難しさ</label><select id="lv-vocab">${opts(l.vocab_names, l.vocab)}</select>
    <label>話す速さ</label><select id="lv-speed">${opts(l.speed_names, l.speed)}</select>
    <label>Mochi が話す英語の割合：<b id="lv-pct-v">${l.english_pct}</b>%（残りはやさしい日本語）</label>
    <input type="range" id="lv-pct" min="0" max="100" step="5" value="${l.english_pct}">
    <label class="switch"><span>会話の様子を見て、少しずつ自動で変える（3 回分の様子が同じ向きのときだけ、1 段ずつ）</span>
      <input type="checkbox" id="lv-auto" ${l.auto_adjust ? "checked" : ""}></label>
    <div class="btns"><button id="lv-save">話し方を保存</button></div>
    ${l.talks.length ? `<h3>最近の会話</h3>${l.talks.slice().reverse().map(t => `
      <div class="list-item"><div class="grow">${t.started_at.slice(5, 16).replace("T", " ")}・${(t.seconds / 60).toFixed(1)} 分・${t.turns} 回話した
        <div class="muted">英語 ${t.english_words} 語・日本語 ${t.japanese_chars} 字${t.level_change ? `<br>➜ ${esc(t.level_change)}` : ""}</div></div></div>`).join("")}` : ""}`;
  $("#lv-pct").oninput = e => ($("#lv-pct-v").textContent = e.target.value);
  $("#lv-save").onclick = async () => {
    try {
      await put(`/api/people/${id}/level`, { vocab: +$("#lv-vocab").value, speed: +$("#lv-speed").value,
        english_pct: +$("#lv-pct").value, auto_adjust: $("#lv-auto").checked });
      toast("保存しました"); showLevel(id);
    } catch (e) { toast(e.message); }
  };
}

async function run(path, waiting, done, id) {
  toast(waiting);
  try { await post(path); toast(done); showPerson(id); } catch (e) { toast(e.message); }
}

// ---------- logs ----------
async function showLogs() {
  const [sessions, usage, alerts] = await Promise.all([api("/api/sessions"), api("/api/usage?days=14"), api("/api/alerts")]);
  const max = Math.max(0.0001, ...usage.days.map(d => d.cost_usd));
  view.innerHTML = `
    ${alerts.length ? `<h2>確かめてほしい会話</h2>
    <div class="card">${alerts.map(a => `
      <div class="list-item"><div class="grow"><b>${a.ts.slice(5, 16).replace("T", " ")}</b> ${esc(a.person_name || "")} ${a.seen ? "" : `<span class="badge">新しい</span>`}
        <div class="muted">${esc(a.text)}</div></div>
        <div class="btns">${a.session_id ? `<button class="sub" data-open="${a.session_id}">会話を見る</button>` : ""}
        ${a.seen ? "" : `<button class="sub" data-seen="${a.id}">確認した</button>`}</div></div>`).join("")}</div>` : ""}
    <h2>会話の記録</h2>
    <div class="card">
      ${sessions.map(s => `
        <div class="list-item" data-id="${s.id}" style="cursor:pointer">
          <div class="grow"><b>${s.started_at.slice(5, 16).replace("T", " ")}</b> <span class="muted">${s.turns} 発言</span>
            <div class="muted">${esc(s.summary || (s.ended_at ? "" : "おしゃべり中…"))}</div></div><span class="muted">›</span>
        </div>`).join("") || `<p class="muted">まだ記録はありません。</p>`}
    </div>
    <h2>AI 利用料（直近 14 日）</h2>
    <div class="card">
      ${usage.days.map(d => `
        <div class="row" style="margin:6px 0"><span class="muted" style="width:52px">${d.day.slice(5)}</span>
          <div class="meter grow"><i style="width:${(d.cost_usd / max) * 100}%"></i></div>
          <span style="width:64px;text-align:right">${d.cost_jpy} 円</span></div>`).join("") || `<p class="muted">まだ利用はありません。</p>`}
    </div>`;
  view.querySelectorAll(".list-item[data-id]").forEach(el => (el.onclick = () => go("session", +el.dataset.id)));
  view.querySelectorAll("[data-open]").forEach(b => (b.onclick = () => go("session", +b.dataset.open)));
  view.querySelectorAll("[data-seen]").forEach(b => (b.onclick = () => post(`/api/alerts/${b.dataset.seen}/seen`).then(() => showLogs())));
}

async function showSession(id) {
  const rows = await api(`/api/sessions/${id}`);
  view.innerHTML = `
    <button class="back" id="back">‹ 会話の記録</button>
    <div class="chat">${rows.map(r => `
      <div class="bubble ${r.speaker}">${r.speaker === "person" ? `<small>${esc(r.person_name || "だれか")}</small>` : r.speaker === "robot" ? "<small>Mochi</small>" : "⚡ "}${esc(r.text)}</div>`).join("")}
    </div>`;
  $("#back").onclick = () => go("logs");
}

// ---------- settings ----------
async function showSettings() {
  const s = await api("/api/settings");
  const num = (k, label, step = 1, help = "") => `<label>${label}</label><input type="number" step="${step}" data-k="${k}" value="${s[k]}">${help ? `<div class="muted">${help}</div>` : ""}`;
  const sw = (k, label) => `<label class="switch"><span>${label}</span><input type="checkbox" data-k="${k}" ${s[k] ? "checked" : ""}></label>`;
  view.innerHTML = `
    <h2>ロボット</h2>
    <div class="card">
      <label>名前</label><input data-k="robot_name" value="${esc(s.robot_name)}">
      <label>キャラクター（英語で）</label><textarea data-k="robot_character">${esc(s.robot_character)}</textarea>
    </div>
    <h2>AI</h2>
    <div class="card">
      <label>モデル</label>
      <select data-k="model">
        ${[["claude-sonnet-5-5", "Sonnet 5.5（速くて賢い・おすすめ）"], ["claude-haiku-5-5", "Haiku 5.5（最も安い）"], ["claude-opus-5-5", "Opus 5.5（最も賢い・少し遅い）"]]
          .map(([v, t]) => `<option value="${v}" ${s.model === v ? "selected" : ""}>${t}</option>`).join("")}
      </select>
      <label>考える深さ</label>
      <select data-k="effort">${[["low", "少なめ（返事が速い）"], ["medium", "ふつう"], ["high", "多め"]].map(([v, t]) => `<option value="${v}" ${s.effort === v ? "selected" : ""}>${t}</option>`).join("")}</select>
      ${sw("quick_reply", "考え込まずにすぐ答える（Sonnet 5.5・Haiku 5.5 のとき。返事が速くなる）")}
    </div>
    <h2>GPT-Live（OpenAI の会話 AI）</h2>
    <div class="card">
      <label>声</label>
      <select data-k="live_voice">${["vesper", "ripple", "willow", "brise", "nira", "harema"].map(v => `<option value="${v}" ${s.live_voice === v ? "selected" : ""}>${v}</option>`).join("")}</select>
      <label>子どもっぽい声にする強さ：<b id="fx-v">${s.child_voice_strength}</b>（0 でそのまま。スマホで声の高さと響きを上げます）</label>
      <input type="range" min="0" max="100" step="5" data-k="child_voice_strength" value="${s.child_voice_strength}" oninput="document.getElementById('fx-v').textContent=this.value">
      ${num("live_daily_minutes", "1 日の会話の上限（家族全員で・分・0 で無制限）")}
      ${num("live_idle_timeout_s", "黙ってから待機にするまで（秒・5〜60）", 1, "待機中は 1 分 約 3 円、話している間は 1 分 約 7.5 円です")}
      ${num("live_leave_minutes", "顔が見えなくなってから会話を切るまで（分）", 0.5)}
      ${sw("live_greet", "登録した人が見えたら Mochi から話しかける")}
      ${sw("live_wait_for_speech", "話し声が聞こえるまで AI を動かさない（料金を抑える。Mochi から話しかけないときはオフに）")}
    </div>
    <h2>ロボットから話しかける</h2>
    <div class="card">
      ${sw("proactive_enabled", "ロボットから話しかける")}
      ${num("absence_before_greeting_minutes", "しばらく見かけなかった人にあいさつ（分）")}
      ${num("proactive_cooldown_minutes", "同じ人に話しかける間隔（分）")}
      ${num("idle_invite_minutes", "近くにいる子を遊びに誘う間隔（分・0 で しない）")}
      ${num("silence_nudge_seconds", "子どもが黙ったら助け舟を出すまで（秒・0 で しない）")}
    </div>
    <h2>時間と上限</h2>
    <div class="card">
      <div class="row"><div class="grow"><label>おやすみ時間 開始</label><input type="time" data-k="quiet_hours_start" value="${s.quiet_hours_start}"></div>
        <div class="grow"><label>終了</label><input type="time" data-k="quiet_hours_end" value="${s.quiet_hours_end}"></div></div>
      ${num("daily_limit_minutes", "1 日のおしゃべり時間（子ども 1 人あたり・分・0 で無制限）")}
      <label>月の AI 利用料の上限（円）</label><input type="number" step="100" id="budget-jpy" value="${Math.round(s.monthly_budget_usd * USD_JPY)}">
      ${num("session_idle_minutes", "会話の区切り（何分静かなら終わりにするか）")}
    </div>
    <h2>声と聞き取り</h2>
    <div class="card">
      ${num("speech_rate", "話す速さ（1.0 が標準）", 0.05)}
      ${num("end_of_turn_silence_ms", "話し終わりと判断するまでの間（ミリ秒）", 100, "子どもは考えながら話すので、長めがおすすめです")}
      ${sw("barge_in", "ロボットが話している途中でも、話しかけたら止まる（「あれ？」や名前を呼んだだけなら、続きを話します）")}
      ${sw("ignore_side_talk", "カメラで見て、こちらを向かずに話している声では止まらない（家族どうしの会話など）")}
    </div>
    <h2>プライバシーと認識</h2>
    <div class="card">
      ${sw("save_transcripts", "会話の文字記録を保存する（音声は保存しません）")}
      ${sw("show_and_tell", "「What's this?」で見せた物を、カメラで見て教える（その時の写真を AI に送ります。保存はしません）")}
      ${num("face_match_threshold", "顔の見分けの厳しさ（0〜1）", 0.01)}
      ${num("voice_match_threshold", "声の見分けの厳しさ（0〜1）", 0.01)}
    </div>
    <button id="save" style="width:100%;margin-top:8px">設定を保存</button>
    <h2>保護者 PIN の変更</h2>
    <div class="card">
      <label>今の PIN</label><input type="password" inputmode="numeric" id="old-pin">
      <label>新しい PIN</label><input type="password" inputmode="numeric" id="new-pin">
      <div class="btns" style="margin-top:12px"><button class="sub" id="pin-btn">変更</button><button class="sub" id="logout">ログアウト</button></div>
    </div>`;
  $("#save").onclick = async () => {
    const body = {};
    view.querySelectorAll("[data-k]").forEach(el => {
      const k = el.dataset.k;
      body[k] = el.type === "checkbox" ? el.checked : el.type === "number" ? +el.value : el.value;
    });
    body.monthly_budget_usd = Math.round((+$("#budget-jpy").value / USD_JPY) * 100) / 100;
    try { await put("/api/settings", body); toast("保存しました"); } catch (e) { toast(e.message); }
  };
  $("#pin-btn").onclick = async () => {
    try {
      const r = await post("/api/pin", { old_pin: $("#old-pin").value, new_pin: $("#new-pin").value });
      token = r.token; safeSet("mochi_token", token); toast("PIN を変更しました");
    } catch (e) { toast(e.message); }
  };
  $("#logout").onclick = () => { token = null; safeSet("mochi_token", null); showLogin(); };
}

// ---------- boot ----------
token ? start() : showLogin();
