import { TYPES, LEVELS, typeName, questionHtml, esc, api, score, levelOf, total, ungraded, earned } from "/common.js";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const main = $("#main");
const TABS = [["source", "자료"], ["quiz", "문항"], ["result", "시험과 결과"], ["plan", "보강 지도"]];
const MIXES = { easy: ["기초 위주", { 하: 5, 중: 4, 상: 1 }], even: ["고르게", { 하: 3, 중: 5, 상: 2 }], hard: ["심화 위주", { 하: 1, 중: 4, 상: 5 }] };

let external = ""; // 외부 API 를 쓸 때 자료가 전송되는 곳
let lesson = null, set = null, route = {}, timer = 0, token = 0;
let selected = null, editing = null, level = "하", draftItem = null; // draftItem 은 교사가 새로 쓰는 문항
const busy = new Set(); // 진행 중인 모델 작업. 화면을 다시 그려도 버튼 상태가 유지된다.

// ── 공통 ──
let toastTimer;
function toast(text, bad = false) {
  const el = $("#toast");
  el.textContent = text;
  el.className = bad ? "bad" : "";
  if (el.showPopover) { if (el.matches(":popover-open")) el.hidePopover(); if (text) el.showPopover(); } // 열려 있는 창보다 위에 보이게 한다.
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.textContent = ""), bad ? 7000 : 3000);
}
const guard = (fn) => async (...args) => {
  try { return await fn(...args); } catch (e) { toast(e.message, true); }
};
function openBox(html) {
  const box = $("#dialog");
  box.innerHTML = html;
  box.returnValue = "";
  box.showModal();
  return new Promise((done) => box.addEventListener("close", () => done(box.returnValue), { once: true }));
}
const confirmBox = (title, text, action) => openBox(`<form method="dialog"><h2>${esc(title)}</h2><p>${esc(text)}</p><div class="row">
  <button class="btn" value="">취소</button><button class="btn danger" value="yes">${esc(action)}</button></div></form>`);
const about = (l) => [l.grade, l.subject, l.unit].filter(Boolean).join(" ");
// 학년은 학교급과 학년을 골라 '중학교 2학년'으로 저장한다. 목록에 없으면 직접 적는다.
const SCHOOLS = { 초등학교: 6, 중학교: 3, 고등학교: 3, 대학교: 6, 대학원: 0 };
function gradeField(value) {
  const [, school = "", year = ""] = value.match(/^(?:(초등학교|중학교|고등학교|대학교|대학원)\s*)?(?:([1-6])(?:학년)?)?$/) ?? [];
  const own = value && !school;
  return `<div class="grade" data-year="${year}"><label class="field"><span>학교급</span><select data-k="school"><option value="">고르지 않음</option>${Object.keys(SCHOOLS).map((n) =>
      `<option ${n === school ? "selected" : ""}>${n}</option>`).join("")}<option value="own" ${own ? "selected" : ""}>직접 입력</option></select></label>
    <label class="field" data-k="year-box"><span>학년</span><select data-k="year"></select></label>
    <label class="field" data-k="own-box"><span>대상</span><input type="text" data-k="own" maxlength="40" value="${esc(own ? value : "")}" placeholder="예: 자격증 준비반"></label></div>`;
}
function wireGrade(root) {
  const box = $(".grade", root), at = (k) => $(`[data-k="${k}"]`, box), school = at("school"), year = at("year");
  const show = () => {
    const last = SCHOOLS[school.value] ?? 0, keep = year.value || box.dataset.year;
    at("own-box").hidden = school.value !== "own";
    at("year-box").hidden = school.value === "own" || school.value === "대학원";
    year.disabled = !last;
    year.innerHTML = `<option value="">${last ? "전체" : "학교급 먼저"}</option>` + Array.from({ length: last }, (_, i) => `<option value="${i + 1}" ${keep === String(i + 1) ? "selected" : ""}>${i + 1}학년</option>`).join("");
  };
  school.onchange = show;
  show();
  return () => (school.value === "own" ? at("own").value.trim() : [school.value, year.value && year.value + "학년"].filter(Boolean).join(" "));
}
// 글자 칸을 고치는 대화상자. fields 는 [이름, 표시, 지금 값, 필수] 목록이고 취소하면 null.
async function editBox(title, fields) {
  const ok = openBox(`<form method="dialog" class="stack"><h2>${esc(title)}</h2>${fields.map(([k, name, value, need]) => k === "grade" ? gradeField(value) : `<label class="field"><span>${esc(name)}</span>
    <input type="text" name="${k}" value="${esc(value)}" maxlength="${need ? 100 : 40}" ${need ? 'required pattern=".*\\S.*" title="한 글자 이상 적어 주세요."' : ""}></label>`).join("")}
    <div class="row"><button type="button" class="btn" id="box-cancel">취소</button><button class="btn primary" value="yes">저장</button></div></form>`);
  const inputs = $$("#dialog input[name]"), grade = $("#dialog .grade") && wireGrade($("#dialog"));
  $("#box-cancel").onclick = () => $("#dialog").close("");
  inputs[0].select();
  return await ok ? { ...Object.fromEntries(inputs.map((i) => [i.name, i.value.trim()])), ...(grade ? { grade: grade() } : {}) } : null;
}
const DOTS = '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden="true"><circle cx="12" cy="5" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="12" cy="19" r="2"/></svg>';
// 자주 쓰지 않는 동작을 모아 두는 점 세 개 메뉴. items 는 [동작, 표시, 속성] 목록이다.
const menu = (label, items, face = "") => `<details class="menu"><summary class="btn ${face ? "" : "icon"}" ${face ? "" : `aria-label="${esc(label)}"`}>${face || DOTS}</summary><div>${items.map(([act, name, attrs = ""]) =>
  `<button type="button" data-act="${act}" ${attrs}>${name}</button>`).join("")}</div></details>`;
const ARROW = '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 4v11M7 11l5 5 5-5M5 20h14"/></svg>';
const line = (body) => `<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
const COPY = line('<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M15 9V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h3"/>'), CHECK = line('<path d="M5 13l4 4L19 7"/>');
const copyButton = (text, what) => `<button type="button" class="copy" data-act="copy" data-text="${esc(text)}" aria-label="${what} 복사" title="복사">${COPY}</button>`;
const UPLOAD = '<svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5M12 18v-6M9.5 14.5 12 12l2.5 2.5"/></svg>';
// 내려받기 메뉴. views 는 [화면, 이름] 목록이다. 같은 내용을 PDF 로 받거나 바로 인쇄한다.
const downloads = (views) => busy.has("pdf") ? '<button type="button" class="btn busy" disabled>PDF 만드는 중</button>'
  : menu("다운로드", [...views.map(([v, name]) => ["pdf", `${name} PDF`, `data-view="${v}"`]),
    ...views.map(([v, name], i) => ["print", `${name} 인쇄`, `data-view="${v}" ${i ? "" : 'class="line"'}`])], `${ARROW}다운로드`);
addEventListener("click", (e) => $$("details.menu[open]").forEach((d) => { if (!d.contains(e.target) || e.target.closest(".menu > div")) d.open = false; }));
addEventListener("keydown", (e) => { if (e.key === "Escape") $$("details.menu[open]").forEach((d) => { d.open = false; $("summary", d).focus(); }); });
const button = (key, label, busyLabel, attrs = "", cls = "") =>
  `<button type="button" class="btn ${cls} ${busy.has(key) ? "busy" : ""}" ${busy.has(key) ? "disabled" : ""} ${attrs}>${busy.has(key) ? busyLabel : label}</button>`;
async function work(key, fn, redraw) {
  if (busy.has(key)) return;
  busy.add(key);
  redraw();
  try { await fn(); } catch (e) { toast(e.message, true); } finally { busy.delete(key); redraw(); }
}
const go = (lessonId, tab, setId) => (location.hash = `#/${lessonId}/${tab}${setId ? "/" + setId : ""}`);

async function drawSide() {
  const list = await api("/lessons");
  $("#lessons").innerHTML = list.map((l) => `<a href="#/${l.id}/source" ${l.id === route.id ? 'aria-current="page"' : ""}>
    <b>${esc(l.title)}</b><span>${esc(about(l) || l.created.slice(0, 10))}</span></a>`).join("");
}
async function drawModel() {
  const s = await api("/status");
  external = s.host;
  if ($("#external")) showExternal();
  const el = $("#model");
  el.className = "model" + (s.ready ? "" : " off");
  el.textContent = s.ready ? (s.provider === "ollama" ? "이 컴퓨터의 AI 사용 중" : `${s.host}로 자료 전송 중`) : s.message;
  if (s.asleep) {
    el.insertAdjacentHTML("beforeend", ` <button type="button" class="btn small">${busy.has("wake") ? "켜는 중" : "켜기"}</button>`);
    $("button", el).disabled = busy.has("wake");
    $("button", el).onclick = () => work("wake", async () => { await api("/wake", "POST"); toast("AI를 켰습니다."); }, () => drawModel().catch(() => {}));
  }
  return s;
}

// ── 설정 ──
async function drawSettings(mine) {
  const [conf, ai] = await Promise.all([api("/settings"), drawModel(), loadRosters()]);
  if (mine !== token) return;
  document.title = "설정 - 채움";
  main.innerHTML = `<div class="start stack"><h1>설정</h1>
    <form class="card stack" id="conf"><h2>평가지와 채점</h2>
      <label class="field"><span>학교 이름 <small>선택</small></span><input type="text" name="school" maxlength="40" value="${esc(conf.school)}" placeholder="예: 한빛중학교"></label>
      <div class="field"><span>성취도 기준</span><div class="cut"><label>상 <input type="number" name="high" min="1" max="100" value="${conf.high}">점 이상</label><label>중 <input type="number" name="mid" min="0" max="99" value="${conf.mid}">점 이상</label></div>
        <p class="muted">새 평가지부터 적용됩니다.</p></div>
      <div class="end"><button class="btn primary">저장</button></div></form>
    <section class="card stack"><h2>저장한 반 명단</h2>${rosters.length ? `<ul class="files">${rosters.map((r, i) => `<li><span><b>${esc(r.name)}</b> <span class="muted">${r.students.length}명</span></span>
      <span class="row"><button type="button" class="btn small" data-act="codes" data-room="${esc(r.name)}">개인 코드</button>
      <button type="button" class="btn small danger" data-act="roster-del" data-i="${i}" aria-label="${esc(r.name)} 명단 삭제">삭제</button></span></li>`).join("")}</ul>` : '<p class="muted">저장한 명단이 없습니다.</p>'}</section>
    <section class="card stack"><h2>AI</h2><dl class="facts"><div><dt>상태</dt><dd>${esc(ai.ready ? "준비됨" : ai.message)}</dd></div><div><dt>모델</dt><dd>${esc(ai.model || "-")}</dd></div>
      <div><dt>실행 위치</dt><dd>${ai.provider === "ollama" ? "이 컴퓨터. 수업자료가 밖으로 나가지 않습니다." : `${esc(ai.host)}. 수업자료의 글이 전송됩니다.`}</dd></div></dl>
      ${ai.models.length > 1 || (ai.models.length && !ai.ready) ? `<label class="field"><span>생성 방식</span><select id="ai">${ai.ready ? "" : "<option selected disabled>골라 주세요</option>"}${ai.models.map((m) =>
        `<option value="${esc(m.id)}" ${m.id === ai.model ? "selected" : ""}>${esc(m.label)}</option>`).join("")}</select></label>` : ""}</section></div>`;
  $("#conf").onsubmit = guard(async (e) => {
    e.preventDefault();
    const { school, high, mid } = e.target.elements;
    await api("/settings", "PUT", { school: school.value, high: parseInt(high.value), mid: parseInt(mid.value) });
    toast("저장했습니다.");
  });
  if ($("#ai")) $("#ai").onchange = guard(async (e) => {
    await api("/model", "PUT", { model: e.target.value });
    await drawSettings(token);
    toast("생성 방식을 바꿨습니다. 처음에는 1~2분 걸릴 수 있습니다.");
  });
}

// ── 새 수업 ──
function showExternal() {
  $("#external").hidden = !external;
  $("#external").textContent = `외부 AI 사용 중. 자료의 글이 ${external}로 전송됩니다.`;
}
function drawStart() {
  document.title = "채움";
  let files = [];
  main.innerHTML = `<div class="start"><header><h1>수업자료를 올리면 형성평가를 만듭니다</h1>
    <p>문항, 해설, 보강 지도안까지 한 번에 준비합니다.</p></header>
    <form class="card stack">
      <label class="drop">${UPLOAD}<b>파일을 끌어 놓거나 눌러서 선택</b><span class="muted">PDF, PPTX, HWP, HWPX, DOCX, TXT</span>
        <input type="file" multiple accept=".pdf,.pptx,.docx,.hwp,.hwpx,.txt,.md"></label>
      <p class="notice" id="external" style="margin:0" hidden></p>
      <ul class="files" hidden></ul>
      <label class="field"><span>수업 제목 <small>선택</small></span><input type="text" name="title" maxlength="100" placeholder="예: 광합성과 호흡"></label>
      ${gradeField("")}
      <div class="two">
        <label class="field"><span>과목</span><input type="text" name="subject" maxlength="40" placeholder="예: 과학"></label>
        <label class="field"><span>단원 또는 주차</span><input type="text" name="unit" maxlength="40" placeholder="예: 3단원"></label></div>
      <label class="field"><span>학습목표 <small>선택</small></span><textarea name="objectives" rows="3" placeholder="예: 광합성에 필요한 요소를 설명할 수 있다"></textarea></label>
      <div class="end"><button class="btn primary">수업 만들기</button></div></form></div>`;
  const form = $("form", main), drop = $(".drop", main), input = $("input[type=file]", main), list = $(".files", main);
  const grade = wireGrade(form);
  showExternal();
  const show = () => {
    list.hidden = !files.length;
    list.innerHTML = files.map((f, i) => `<li><span>${esc(f.name)}</span><button type="button" class="btn small" data-i="${i}" aria-label="${esc(f.name)} 빼기">빼기</button></li>`).join("");
  };
  const add = (more) => {
    for (const f of more) if (!files.some((x) => x.name === f.name && x.size === f.size)) files.push(f);
    show();
  };
  input.onchange = () => { add(input.files); input.value = ""; };
  list.onclick = (e) => { const b = e.target.closest("[data-i]"); if (b) { files.splice(+b.dataset.i, 1); show(); } };
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); add(e.dataTransfer.files); };
  form.onsubmit = async (e) => {
    e.preventDefault();
    if (!files.length) return toast("수업자료를 하나 이상 골라 주세요.", true);
    const body = new FormData(form), btn = $("button.primary", form);
    body.append("grade", grade());
    files.forEach((f) => body.append("files", f));
    btn.disabled = true; btn.classList.add("busy"); btn.textContent = "자료 읽는 중";
    try {
      const { id } = await api("/lessons", "POST", body);
      analyze(id);
      go(id, "source");
    } catch (err) {
      toast(err.message, true);
      btn.disabled = false; btn.classList.remove("busy"); btn.textContent = "수업 만들기";
    }
  };
}

// ── 수업 틀 ──
function frame(body) {
  document.title = `${lesson.title} - 채움`;
  main.innerHTML = `<div class="wrap"><header class="lesson-head"><div>
      <p class="muted">${esc(about(lesson))}</p><h1>${esc(lesson.title)}</h1></div>
      ${menu("수업 메뉴", [["edit-lesson", "수업 정보 수정"], ["delete-lesson", "수업 삭제", 'class="danger"']])}</header>
    <nav class="tabs" aria-label="수업 단계">${TABS.map(([k, name]) =>
      `<a href="#/${lesson.id}/${k}${k !== "source" && set ? "/" + set.id : ""}" ${k === route.tab ? 'aria-current="page"' : ""}>${name}</a>`).join("")}</nav>
    <div id="body">${body}</div></div>`;
}
const draw = () => ({ source: drawSource, quiz: drawQuiz, result: drawResult, plan: drawPlan })[route.tab]?.();
// 평가지 제목 줄. 평가지가 여럿일 때만 고르는 칸을 보인다.
const setHead = (right = "") => `<div class="set-head between"><div><h2>${esc(set.title)}</h2><p class="muted num">${set.items.length}문항, ${set.created.slice(0, 10).replaceAll("-", ".")}</p></div>
  <div class="row">${lesson.sets.length > 1 ? setPicker() : ""}${right}${menu("평가지 메뉴", [["rename-set", "제목 수정"], ["delete-set", "평가지 삭제", 'class="danger"']])}</div></div>`;
const setPicker = () => `<select id="pick" aria-label="평가지 고르기">${lesson.sets.map((s) =>
  `<option value="${s.id}" ${s.id === set.id ? "selected" : ""}>${esc(s.title)} (${s.id === set.id ? set.items.length : s.count}문항)</option>`).join("")}</select>`;
const noSet = (title, text) => `<div class="empty"><h2>${title}</h2><p>${text}</p><a class="btn primary" href="#/${lesson.id}/source">평가지 만들러 가기</a></div>`;

// ── 자료 ──
const analyze = (id) => work("analyze" + id, async () => {
  const typed = lesson?.id === id ? readGoals() : null;
  const out = await api(`/lessons/${id}/analyze`, "POST");
  if (lesson?.id !== id) return;
  const fresh = await api(`/lessons/${id}`);
  const goals = $("#goals") ? readGoals() : typed;
  if (goals?.length) fresh.objectives = goals;
  lesson = fresh;
  drawSide().catch(() => {});
  if (out.kept) toast("핵심 개념을 정리했습니다. 적어 둔 학습목표는 그대로 두었습니다.");
}, () => { if (lesson?.id === id && route.tab === "source") drawSource(); });

const readGoals = () => $$("#goals textarea").map((i) => i.value.trim()).filter(Boolean);
const saveGoals = guard(async () => {
  const id = lesson.id, values = readGoals();
  lesson.objectives = values;
  await api(`/lessons/${id}`, "PATCH", { objectives: values });
});
const goalRow = (value, i) => `<li><b class="num">${i + 1}</b><textarea rows="1" maxlength="200" aria-label="학습목표 ${i + 1}">${esc(value)}</textarea>
  <button type="button" class="btn small" data-act="goal-del" aria-label="학습목표 ${i + 1} 지우기" title="지우기">✕</button></li>`;
let form = { choice: 5, ox: 2, short: 2, essay: 1, mix: "even", variety: true, title: "", from: 0, to: 0 }, conceptOn = null;

const pageName = (p) => `${new Set(lesson.pages.map((x) => x.file)).size > 1 ? esc(p.file.length > 14 ? p.file.slice(0, 13) + "…" : p.file) + " " : ""}${p.no}${esc(p.unit)}`;
function drawSource() {
  const key = "analyze" + lesson.id, waiting = busy.has(key);
  const goals = lesson.objectives.length ? lesson.objectives : waiting ? [] : [""];
  frame(`<div class="prep"><div class="stack">
    <section class="card stack"><div class="between"><h2>학습목표</h2>${lesson.concepts.length || waiting ? "" : button(key, "자료에서 제안받기", "", 'data-act="analyze"', "small")}</div>
      ${waiting ? '<p class="muted">자료를 읽고 있습니다.</p>' : ""}
      <div><ol class="goals" id="goals">${goals.map(goalRow).join("")}</ol>
      <button type="button" class="btn small" data-act="goal-add">목표 추가</button></div></section>
    <form class="card stack" id="make"><h2>평가지 만들기</h2>
      <label class="field"><span>평가지 제목 <small>선택</small></span><input type="text" name="title" maxlength="100" value="${esc(form.title)}" placeholder="예: 형성평가 ${lesson.sets.length + 1}"></label>
      <div class="counts">${Object.entries(TYPES).map(([k, name]) => `<label class="field"><span>${name}</span>
        <input type="number" name="${k}" min="0" max="${k === "essay" ? 10 : 20}" value="${form[k]}" inputmode="numeric"></label>`).join("")}</div>
      <label class="check"><input type="checkbox" name="variety" ${form.variety ? "checked" : ""}><span>객관식 유형 섞기<small>예: 옳지 않은 것 고르기, &lt;보기&gt;에서 모두 고르기</small></span></label>
      ${lesson.pages.length > 1 ? `<div class="field"><span>출제 범위</span><div class="range">${["from", "to"].map((k) => `<select name="${k}" aria-label="${k === "from" ? "범위 시작" : "범위 끝"}">${lesson.pages.map((p, i) =>
        `<option value="${p.id}" ${(form[k] || lesson.pages.at(k === "from" ? 0 : -1).id) === p.id ? "selected" : ""}>${pageName(p)}${k === "from" && !i ? " (처음)" : k === "to" && i === lesson.pages.length - 1 ? " (끝)" : ""}</option>`).join("")}</select>`).join("<span>부터</span>")}<span>까지</span></div>
        <p class="muted" id="range-note"></p></div>` : ""}
      <fieldset style="border:0;padding:0;margin:0;min-width:0"><legend class="label" style="padding:0;margin-bottom:6px">난이도</legend><div class="mixbar">
        ${Object.entries(MIXES).map(([k, [name, m]]) => `<label><input type="radio" name="mix" value="${k}" ${form.mix === k ? "checked" : ""}>
          <span>${name}<small class="num">하${m.하} 중${m.중} 상${m.상}</small></span></label>`).join("")}</div></fieldset>
      <div class="between"><button class="btn primary ${busy.has("make") ? "busy" : ""}" ${busy.has("make") || waiting ? "disabled" : ""}>문항 만들기</button>
        <span class="muted num" id="total"></span></div></form></div>
    <section class="card stack"><h2>수업자료</h2>
      ${lesson.notice ? `<p class="notice" style="margin:0;white-space:pre-line">${esc(lesson.notice)}</p>` : ""}
      ${lesson.concepts.length ? `<div class="concepts">${lesson.concepts.map((c, i) => `<button type="button" data-act="concept" data-i="${i}" aria-pressed="${conceptOn === i}">${esc(c.name)}</button>`).join("")}</div>
        <p class="concept-note muted" id="note">개념을 누르면 본문에서 찾아 줍니다.</p>` : ""}
      <div class="reader" id="reader" tabindex="0" aria-label="수업자료 본문">${lesson.pages.map((p) => `<section data-page="${p.id}"><span class="muted">${esc(p.file)} ${p.no}${esc(p.unit)}</span><p>${esc(p.text)}</p></section>`).join("")}</div>
    </section></div>`);
  if (conceptOn !== null && lesson.concepts[conceptOn]) showConcept(conceptOn, false);
  const make = $("#make");
  const read = () => {
    for (const k of Object.keys(TYPES)) form[k] = Math.max(0, Math.min(k === "essay" ? 10 : 20, parseInt(make.elements[k].value) || 0));
    form.mix = make.elements.mix.value;
    form.title = make.elements.title.value;
    form.variety = make.elements.variety.checked;
    if (make.elements.from) {
      form.from = +make.elements.from.value; form.to = +make.elements.to.value;
      const part = form.from !== lesson.pages[0].id || form.to !== lesson.pages.at(-1).id;
      $("#range-note").textContent = form.from > form.to ? "시작이 끝보다 뒤에 있습니다." : part ? "학습목표도 범위에 맞는지 확인해 주세요." : "";
    }
    const n = Object.keys(TYPES).reduce((a, k) => a + form[k], 0);
    $("#total").textContent = `모두 ${n}문항`;
    return n;
  };
  read();
  make.oninput = read;
  $("#goals").onchange = saveGoals;
  $("#goals").onkeydown = (e) => { if (e.key === "Enter") e.preventDefault(); }; // 목표 하나는 한 줄이다.
  make.onsubmit = guard(async (e) => {
    e.preventDefault();
    const total = read();
    if (!readGoals().length) return toast("학습목표를 하나 이상 적어 주세요.", true);
    if (form.from > form.to) return toast("출제 범위의 시작이 끝보다 뒤에 있습니다.", true);
    if (total < 1 || total > 30) return toast("문항은 1개에서 30개까지 만들 수 있습니다.", true);
    const at = lesson.id;
    await saveGoals();
    await work("make", async () => {
      const { choice, ox, short, essay } = form;
      const { id } = await api(`/lessons/${at}/sets`, "POST", { counts: { choice, ox, short, essay }, mix: MIXES[form.mix][1], variety: form.variety, title: form.title,
        ...(form.from ? { scope: [form.from, form.to] } : {}) });
      if (route.id !== at) return toast("문항을 만들고 있습니다. 수업 목록에서 다시 열 수 있습니다.");
      form.title = "";
      selected = editing = null;
      go(at, "quiz", id);
    }, () => { if (route.id === at && lesson && route.tab === "source") drawSource(); });
  });
}
function showConcept(i, scroll = true) {
  const c = lesson.concepts[i], reader = $("#reader");
  $$(".concepts button").forEach((b, n) => b.setAttribute("aria-pressed", n === i));
  $("#note").textContent = c.description;
  for (const p of lesson.pages) $(`[data-page="${p.id}"] p`, reader).innerHTML = highlight(p.text, [c.name]);
  const target = $(`[data-page="${c.page_id}"]`, reader), hit = target && ($("mark", target) || target);
  if (hit && scroll) reader.scrollTop += hit.getBoundingClientRect().top - reader.getBoundingClientRect().top - 50;
}
function highlight(text, parts) {
  const words = parts.filter(Boolean).map((p) => p.trim().replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/\s+/g, "\\s+"));
  if (!words.length) return esc(text);
  return text.split(new RegExp(`(${words.join("|")})`, "g")).map((s, i) => (i % 2 ? `<mark>${esc(s)}</mark>` : esc(s))).join("");
}

// ── 문항 ──
function itemBody(it) {
  const why = Object.fromEntries(it.misconceptions.map((m) => [m.answer, m.reason]));
  let answer = "";
  if (it.type === "choice") answer = `<ol class="choices">${it.choices.map((c, i) => `<li class="${i === it.answer ? "right" : ""}"><i>${i + 1}</i>
    <span>${esc(c)}${i === it.answer ? "" : why[i + 1] ? `<small>${esc(why[i + 1])}</small>` : ""}</span></li>`).join("")}</ol>`;
  else if (it.type === "ox") answer = `<div class="ox">${["O", "X"].map((v) => `<i class="${v === it.answer ? "right" : ""}">${v}</i>`).join("")}</div>`;
  else answer = `<p class="answer">${it.type === "essay" ? "모범답안: " : "정답: "}${esc(it.answer)}${it.accepted.length ? ` <span class="muted">(인정하는 답: ${it.accepted.map(esc).join(", ")})</span>` : ""}</p>`;
  const wrong = it.type === "choice" ? "" : it.misconceptions.map((m) => `<li>${it.type === "ox" ? "" : `<b>${esc(m.answer.replace(/\.$/, ""))}</b>: `}${esc(m.reason)}</li>`).join("");
  return `${answer}<dl class="more">${it.explanation ? `<div><dt>해설</dt><dd>${esc(it.explanation)}</dd></div>` : ""}
    ${it.rubric.length ? `<div><dt>채점 기준</dt><dd><ul>${it.rubric.map((r) => `<li>${esc(r.criterion)} (${r.points}점)</li>`).join("")}</ul></dd></div>` : ""}
    ${wrong ? `<div><dt>예상 오답과 까닭</dt><dd><ul>${wrong}</ul></dd></div>` : ""}</dl>`;
}
let plain = false; // 문제만 보기
const blankAnswer = (it) => it.type === "choice" ? `<ol class="choices">${it.choices.map((c, i) => `<li><i>${i + 1}</i><span>${esc(c)}</span></li>`).join("")}</ol>`
  : it.type === "ox" ? '<div class="ox"><i>O</i><i>X</i></div>' : `<div class="write ${it.type}"></div>`;
function itemCard(it, i) {
  if (editing === it.id) return `<article class="item on" data-id="${it.id}"><span class="no num">${i + 1}</span>${editForm(it)}</article>`;
  if (plain) return `<article class="item" data-id="${it.id}"><span class="no num">${i + 1}</span><div>${questionHtml(it)}${blankAnswer(it)}</div></article>`;
  const key = "item" + it.id, last = set.items.length - 1, lock = busy.has(key) || set.status === "running";
  return `<article class="item ${selected === it.id ? "on" : ""}" data-id="${it.id}"><span class="no num">${i + 1}</span><div>
    <p class="tags"><b>${typeName(it)}</b><span class="num">${it.points}점</span><span>난이도 ${it.difficulty}</span><span>${esc(it.objective)}</span></p>
    ${questionHtml(it)}${itemBody(it)}
    ${it.notes.length ? `<div class="warn"><b>검토 필요</b><ul>${it.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>
      <button type="button" class="btn small" data-act="confirm">확인했습니다</button></div>` : ""}${leakNote(it)}
    <div class="acts">${it.source.quote ? '<button type="button" class="btn small" data-act="evidence">근거 보기</button>' : ""}
      <button type="button" class="btn small" data-act="edit" ${lock ? "disabled" : ""}>수정</button>
      ${it.source.quote && button(key, "다시 만들기", "만드는 중", `data-act="again" ${set.status === "running" ? "disabled" : ""}`, "small")}
      ${menu(`${i + 1}번 문항 메뉴`, [["up", "위로 옮기기", i === 0 || lock ? "disabled" : ""], ["down", "아래로 옮기기", i === last || lock ? "disabled" : ""], ["remove", "문항 삭제", `class="danger" ${lock ? "disabled" : ""}`]])}</div></div></article>`;
}
// 다른 문항의 글에 정답이 나오면 두 문항 모두에 알린다.
const noOf = (id) => set.items.findIndex((x) => x.id === id) + 1;
function leakNote(it) {
  const mine = set.leaks.found.filter((f) => f.target === it.id), gives = set.leaks.found.filter((f) => f.giver === it.id);
  return mine.map((f) => `<div class="warn"><b>정답이 드러남</b><p>${noOf(f.giver)}번 문항에 이 문항의 정답이 나옵니다: ‘${esc(f.clue)}’</p>
      <button type="button" class="btn small" data-act="leak-ok" data-giver="${f.giver}">그대로 두기</button></div>`).join("")
    + (gives.length ? `<p class="gives-note">이 문항이 ${gives.map((f) => `${noOf(f.target)}번`).join(", ")}의 정답을 알려 줍니다.</p>` : "");
}
function editForm(it) {
  const answer = it.type === "choice" ? `<div class="stack" style="gap:8px"><span class="label">보기 (정답을 골라 주세요)</span>${it.choices.map((c, i) => `<div class="choice-edit">
      <input type="radio" name="answer" value="${i}" ${i === it.answer ? "checked" : ""} aria-label="${i + 1}번을 정답으로"><input type="text" name="choice" value="${esc(c)}" aria-label="보기 ${i + 1}"></div>`).join("")}</div>`
    : it.type === "ox" ? `<div class="row"><span class="label">정답</span>${["O", "X"].map((v) => `<label class="row"><input type="radio" name="answer" value="${v}" ${v === it.answer ? "checked" : ""}>${v}</label>`).join("")}</div>`
    : `<label class="field"><span>${it.type === "essay" ? "모범답안" : "정답"}</span><textarea name="answer" rows="2">${esc(it.answer)}</textarea></label>
      ${it.type === "short" ? `<label class="field"><span>인정할 답 (쉼표로 구분)</span><input type="text" name="accepted" value="${esc(it.accepted.join(", "))}"></label>` : ""}`;
  return `<form class="edit"><label class="field"><span>문항</span><textarea name="question" rows="${it.form === "combo" ? 6 : 3}">${esc(it.question)}</textarea></label>${answer}
    <label class="field"><span>해설</span><textarea name="explanation" rows="3">${esc(it.explanation)}</textarea></label>
    ${it.rubric.length ? `<div><span class="label">채점 기준과 배점</span>${it.rubric.map((r) => `<div class="pair rub"><textarea rows="1" aria-label="채점 요소">${esc(r.criterion)}</textarea><input type="number" min="0" max="100" value="${r.points}" aria-label="배점"></div>`).join("")}</div>` : ""}
    ${it.misconceptions.length ? `<div><span class="label">예상 오답과 까닭</span>${it.misconceptions.map((m) => `<div class="pair ${it.type === "choice" || it.type === "ox" ? "fixed" : "wide"} mis"><input type="text" value="${esc(it.type === "choice" ? m.answer + "번" : m.answer)}" ${it.type === "choice" || it.type === "ox" ? "readonly" : ""} data-key="${esc(m.answer)}" aria-label="오답"><textarea rows="1" aria-label="까닭">${esc(m.reason)}</textarea></div>`).join("")}</div>` : ""}
    ${it.type === "essay" && it.rubric.length ? "" : `<label class="field narrow"><span>배점</span><input type="number" name="points" min="1" max="100" value="${it.points ?? 5}"></label>`}
    <div class="row"><button class="btn primary">저장</button><button type="button" class="btn" data-act="cancel">취소</button></div></form>`;
}
function evidencePane() {
  const it = set.items.find((x) => x.id === selected);
  if (!it || plain) return "";
  const page = lesson.pages.find((p) => p.id === it.source.page_id);
  return `<aside class="card evidence"><div class="between"><h2 class="num">${set.items.indexOf(it) + 1}번 근거</h2><button type="button" class="btn small" data-act="evidence-close">닫기</button></div>
    <p class="muted">${esc(it.source.file)} ${it.source.no}${esc(it.source.unit)}</p><p class="text">${highlight(page?.text ?? it.source.quote, it.source.quote.split("\n"))}</p></aside>`;
}
function remain() {
  if (!set.done) return "첫 문항은 1~2분 더 걸릴 수 있습니다.";
  const seconds = ((Date.now() - new Date(set.created)) / 1000 / set.done) * (set.total - set.done);
  return seconds < 60 ? "1분 안에 끝납니다." : `약 ${Math.ceil(seconds / 60)}분 남았습니다.`;
}
function drawQuiz() {
  const kept = $(".evidence")?.scrollTop ?? 0;
  if (!set) return frame(noSet("아직 평가지가 없습니다", "문항 수와 난이도를 정해 만들어 보세요."));
  const running = set.status === "running", check = set.items.filter((it) => it.notes.length || set.leaks.found.some((f) => f.target === it.id)).length;
  frame(`${setHead(set.items.length && !running ? downloads([["student", "시험지(학생용)"], ["teacher", "정답과 해설(교사용)"]]) : "")}
    ${set.items.length ? `<div class="between tools"><div class="seg" role="group" aria-label="보기 방식"><button type="button" data-act="view" data-plain="" aria-pressed="${!plain}">해설까지 보기</button><button type="button" data-act="view" data-plain="1" aria-pressed="${plain}">문제만 보기</button></div>${running ? "" : `<button type="button" class="btn" data-act="points">배점 <b class="num">총 ${total(set.items)}점</b></button>`}</div>` : ""}
    ${running ? `<div class="progress"><div class="between"><b class="num">${set.total}문항 중 ${set.done}문항을 마쳤습니다</b><button type="button" class="btn small" data-act="stop">멈추기</button></div>
      <progress max="${set.total}" value="${set.done}" aria-label="문항 생성 진행"></progress><p class="muted">${set.done >= set.total ? "정답이 드러나는 문항이 있는지 살피는 중입니다." : remain()}</p></div>` : ""}
    ${!running && set.message ? `<p class="notice">${esc(set.message)}</p>` : ""}
    ${!running && set.items.length > 1 && !set.leaks.checked ? `<div class="notice between"><span>한 문항이 다른 문항의 정답을 알려 주는지 아직 검사하지 않았습니다.</span>${button("check", "검사하기", "검사하는 중", 'data-act="check"', "small")}</div>` : ""}
    ${!running && check ? `<p class="notice"><b class="num">${check}개 문항</b>은 검토가 필요합니다.</p>` : ""}
    ${set.items.length ? `<div class="quiz ${selected && !plain ? "split" : ""}"><div class="stack">${set.items.map(itemCard).join("")}${draftItem ? `<article class="item on" data-id="0"><span class="no num">${set.items.length + 1}</span>${editForm(draftItem)}</article>` : running || plain ? "" : `<div>${button("add", "문항 추가", "문항 만드는 중", 'data-act="add"')}</div>`}</div>${evidencePane()}</div>` : running ? "" : `<div class="empty"><h2>문항이 없습니다</h2><p>자료 화면에서 다시 만들어 주세요.</p><a class="btn primary" href="#/${lesson.id}/source">자료 화면으로</a></div>`}`);
  if ($(".evidence")) $(".evidence").scrollTop = kept;
}
async function reload(regraded = false) {
  const id = set.id, next = await api(`/sets/${id}`);
  if (set?.id !== id) return;
  const mine = set.result; // 채점표는 이 화면의 것이 최신이다.
  set = regraded ? next : { ...next, result: mine };
  if (!regraded) takeExam(next);
}
function poll() {
  clearTimeout(timer);
  if (set?.status !== "running") return;
  const mine = token;
  timer = setTimeout(async () => {
    try {
      const before = set.done + set.status;
      await reload();
      if (mine !== token) return;
      if (before !== set.done + set.status) {
        if (route.tab === "quiz" && editing === null) drawQuiz();
        else if (set.status !== "running" && !(route.tab === "source" && document.activeElement?.matches("input, textarea"))) draw(); // 쓰던 학습목표를 지우지 않는다.
      }
    } catch (e) { if (mine === token) toast(e.message, true); }
    if (mine === token) poll();
  }, 1200);
}
function readEdit(el, it) {
  const value = (name) => $(`[name="${name}"]`, el)?.value.trim() ?? "";
  const picked = $("[name=answer]:checked", el)?.value;
  return {
    question: value("question"), explanation: value("explanation"),
    ...($("[name=points]", el) && (it.pointed || +value("points") !== (it.points ?? 5)) ? { points: Math.max(1, Math.min(100, parseInt(value("points")) || 5)) } : {}),
    choices: $$("[name=choice]", el).map((i) => i.value.trim()),
    answer: it.type === "choice" ? Number(picked) : it.type === "ox" ? picked : value("answer"),
    accepted: value("accepted").split(",").map((s) => s.trim()).filter(Boolean),
    rubric: $$(".rub", el).map((r) => ({ criterion: r.children[0].value.trim(), points: parseInt(r.children[1].value) || 0 })).filter((r) => r.criterion),
    misconceptions: $$(".mis", el).map((r) => ({ answer: r.children[0].readOnly ? r.children[0].dataset.key : r.children[0].value.trim(), reason: r.children[1].value.trim() }))
      .filter((m) => m.answer && m.reason && m.answer !== (it.type === "choice" ? String(+picked + 1) : it.type === "ox" ? picked : null)), // 정답을 바꾸면 그 답은 오답이 아니다.
  };
}

// ── 결과 ──
// 번호 없이 이름이 같은 학생은 (2), (3)을 붙여 구분한다.
function apart(names) {
  const seen = new Set();
  return names.map((n) => {
    let name = n;
    for (let k = 2; seen.has(name); k += 1) name = `${n} (${k})`;
    seen.add(name);
    return name;
  });
}
let rosters = [], draft = { names: "", room: "" }; // 저장한 반 명단과 아직 넣지 않은 입력
const loadRosters = async () => { rosters = await api("/rosters").catch(() => rosters); }; // 명단을 못 읽어도 채점표는 보여야 한다.
function addStudents(names) {
  const have = new Set(set.result.students.map((s) => s.name));
  const fresh = [...new Set(names)].filter((n) => !have.has(n));
  if (have.size + fresh.length > 200) { toast("학생은 200명까지 넣을 수 있습니다.", true); return false; }
  set.result.students.push(...fresh.map((name) => ({ name, marks: {} })));
  if (fresh.length) saveResult();
  toast(fresh.length ? `${fresh.length}명을 넣었습니다.${fresh.length < names.length ? " 이미 있는 학생은 건너뛰었습니다." : ""}` : "모두 이미 있는 학생입니다.");
  return true;
}
const readRoster = (file) => work("roster", async () => {
  const body = new FormData();
  body.append("file", file);
  const out = await api("/rosters/read", "POST", body);
  draft = { names: out.students.join("\n"), room: out.name };
  toast(`${out.students.length}명을 찾았습니다. 명단을 확인하고 넣어 주세요.`);
}, () => { if (route.tab === "result" && set) drawResult(); });
let saveTimer = 0, pendingSave = null, saving = Promise.resolve(), edits = 0; // edits 는 채점을 바꾼 횟수
function saveResult() {
  edits += 1;
  pendingSave = { path: `/sets/${set.id}/result`, data: set.result };
  clearTimeout(saveTimer);
  saveTimer = setTimeout(flush, 500);
}
// 저장은 차례로 한다. 연결이 끊겨 실패하면 잠시 뒤 다시 보낸다.
function flush() {
  clearTimeout(saveTimer);
  const job = pendingSave;
  pendingSave = null;
  if (job) saving = saving.then(() => api(job.path, "PUT", job.data)).catch((e) => {
    toast(e.message, true);
    if (e.status && e.status < 500 || pendingSave) return;
    pendingSave = job;
    saveTimer = setTimeout(flush, 3000);
  });
  return saving;
}
// 채점을 시작한 학생 가운데 이 문항만 아직인 학생이 있으면 정답률이 바뀔 수 있다.
const pending = (it) => set.result.students.some((s) => set.items.some((x) => typeof s.marks[x.id] === "number") && typeof s.marks[it.id] !== "number");
function rate(it) {
  const marks = set.result.students.map((s) => s.marks[it.id]).filter((m) => typeof m === "number");
  return marks.length ? Math.round((marks.reduce((a, b) => a + b, 0) / marks.length) * 100) : null;
}
// 학습목표마다 정답률을 모아 어느 목표를 다시 가르칠지 보여 준다.
function goalRates() {
  const goals = new Map();
  for (const it of set.items) if (it.objective) goals.set(it.objective, [...(goals.get(it.objective) ?? []), it]);
  const rows = [...goals].map(([name, items]) => {
    const marks = items.flatMap((it) => set.result.students.map((s) => [s.marks[it.id], it.points])).filter(([m]) => typeof m === "number");
    return { name, late: items.some(pending), no: items.map((it) => set.items.indexOf(it) + 1), rate: marks.length ? Math.round((marks.reduce((a, [m, p]) => a + m * p, 0) / marks.reduce((a, [, p]) => a + p, 0)) * 100) : null };
  }).filter((r) => r.rate !== null).sort((a, b) => a.rate - b.rate);
  if (rows.length < 2) return "";
  return `<section class="card stack"><h2>학습목표별 정답률</h2><ul class="rates">${rows.map((r) => `<li><span>${esc(r.name)} <small class="muted num">${r.no.join(", ")}번</small></span><i aria-hidden="true"><i style="width:${r.late ? 0 : r.rate}%"></i></i>${r.late ? '<span class="muted">채점 중</span>' : `<b class="num">${r.rate}%</b>`}</li>`).join("")}</ul></section>`;
}
// 컴퓨터 시험. 학생은 시험 코드와 개인 코드로 들어온다.
const said = (it, v) => it.type === "choice" ? `${+v + 1}번 ${it.choices[+v] ?? ""}` : v;
let examForm = { room: "", minutes: 20, show: true };
function examCard() {
  const e = set.exam, waiting = busy.has("exam");
  const room = rosters.some((r) => r.name === examForm.room) ? examForm.room : e?.room;
  const setup = (label) => `<form class="exam-set" id="exam-set"><label>반 <select name="room">${rosters.map((r) => `<option ${r.name === room ? "selected" : ""}>${esc(r.name)}</option>`).join("")}</select></label><label>시험 시간 <input type="number" name="minutes" min="0" max="300" value="${examForm.minutes}">분</label>
    <label class="check"><input type="checkbox" name="show" ${examForm.show ? "checked" : ""}><span>끝나면 정답과 해설 보여주기</span></label>
    <span class="row"><button type="button" class="btn" data-act="codes">개인 코드</button><button class="btn ${e ? "" : "primary"} ${waiting ? "busy" : ""}" ${waiting ? "disabled" : ""}>${label}</button></span></form>`;
  if (!e && !rosters.length) return `<section class="card stack"><div><h2>컴퓨터 시험</h2><p class="muted">아래에서 출석부를 불러와 반 이름으로 저장하면 학생마다 개인 코드가 생깁니다.</p></div></section>`;
  if (!e) return `<section class="card stack"><div><h2>컴퓨터 시험</h2><p class="muted">개인 코드를 미리 나누어 주고, 시험을 열어 시험 코드를 알려 주세요. 시험 시간이 0분이면 제한이 없습니다.</p></div>${setup("시험 열기")}</section>`;
  const sent = e.entries.filter((x) => x.submitted).length, wait = e.open && !e.begun, doing = e.entries.length - sent;
  const missing = e.open ? e.expected.filter((n) => !e.entries.some((x) => x.name === n)) : [];
  const state = (x) => x.submitted ? `${x.submitted.slice(11, 16)} 제출` : wait ? "준비 완료" : `${Object.values(x.answers).filter((a) => a.trim()).length} / ${set.items.length} 푸는 중`;
  const sum = [e.open && (wait ? `준비 완료 ${doing}명` : `푸는 중 ${doing}명`), !wait || sent ? `제출 ${sent}명` : "", missing.length ? `안 들어옴 ${missing.length}명` : ""].filter(Boolean).join(", ");
  const people = e.entries.length || missing.length ? `<details class="people" ${examOpenList ? "open" : ""}><summary>${sum}</summary><ul>${inOrder(e.entries).map((x) => `<li><b>${esc(x.name)}</b><span class="num ${x.submitted || wait ? "yes" : "muted"}">${state(x)}</span><button type="button" class="text" data-act="exam-reset" data-i="${e.entries.indexOf(x)}">${wait && !x.submitted ? "내보내기" : "다시 보게 하기"}</button></li>`).join("")}${missing.map((n) => `<li><b>${esc(n)}</b><span class="muted">안 들어옴</span><i></i></li>`).join("")}</ul></details>` : "";
  if (!e.open) return `<section class="card stack"><h2>끝난 컴퓨터 시험</h2>${people}${rosters.length ? setup("다시 열기") : ""}</section>`;
  const big = '<button type="button" class="btn" data-act="exam-big">크게 보기</button>';
  return `<section class="card stack"><div class="between"><h2>${esc(e.room)} ${wait ? "학생을 기다리는 중" : "시험 보는 중"}</h2><div class="row">${big}${wait ? `${button("exam", "취소", "취소", 'data-act="exam-close"')}${button("exam", "시험 시작", "시작하는 중", 'data-act="exam-begin"', "primary")}`
    : `${e.minutes ? button("exam", "5분 더 주기", "5분 더 주기", 'data-act="exam-more"') : ""}${button("exam", "시험 끝내기", "끝내는 중", 'data-act="exam-close"')}`}</div></div>
    <div class="invite"><div>${e.address ? copyButton(e.address, "주소") : ""}<span class="muted">주소</span><b>${esc(e.address.replace("http://", "") || "학생 화면이 꺼져 있습니다")}</b></div><div>${copyButton(e.code, "시험 코드")}<span class="muted">시험 코드</span><b class="code num">${e.code.slice(0, 3)} ${e.code.slice(3)}</b></div>
      <div><span class="muted">${wait || !e.minutes ? "시험 시간" : "남은 시간"}</span><b class="num ${wait || !e.minutes ? "" : "exam-left"}">${wait || !e.minutes ? (e.minutes ? `${e.minutes}분` : "제한 없음") : examLeft()}</b></div></div>
    ${wait ? '<p class="muted">시작을 누르면 준비한 학생들의 화면이 함께 시험으로 넘어갑니다. 늦게 온 학생은 남은 시간만큼 볼 수 있습니다.</p>' : ""}${people}</section>`;
}
// 들어온 순서가 아니라 번호와 이름 순서로 보여준다.
const inOrder = (entries) => [...entries].sort((a, b) => a.name.localeCompare(b.name, "ko", { numeric: true }));
function examLeft() {
  const s = Math.max(0, Math.round((new Date(set.exam.ends.replace(" ", "T")) - Date.now()) / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
setInterval(() => { if (set?.exam?.open && set.exam.ends) $$(".exam-left").forEach((el) => (el.textContent = examLeft())); }, 1000);
let examOpenList = false, examTimer = 0;
// 단답형은 맞음과 틀림, 서술형은 채점 기준의 점수를 고른다.
function gradeButtons(it, name) {
  const full = it.type === "essay" ? it.points : 1, now = set.result.students.find((s) => s.name === name)?.marks[it.id];
  const at = (n) => `data-act="grade" data-item="${it.id}" data-name="${esc(name)}" data-mark="${n / full}" aria-pressed="${now !== undefined && Math.abs(now - n / full) < 0.001}"`;
  if (it.type !== "essay") return `<button type="button" class="btn small" ${at(1)}>맞음</button><button type="button" class="btn small" ${at(0)}>틀림</button>`;
  if (full <= 10) return Array.from({ length: full + 1 }, (_, n) => `<button type="button" class="btn small num" ${at(n)}>${n}점</button>`).join("");
  // 배점이 크면 채점 기준을 채운 만큼의 점수를 단추로 두고, 그 사이의 점수는 적게 한다.
  let sums = new Set([0]);
  for (const r of it.rubric) for (const n of [...sums]) sums.add(n + r.points);
  sums = [...sums].sort((a, b) => a - b);
  if (sums.length > 9 || sums.length < 3) sums = [0, Math.round(full / 2), full];
  const typed = now === undefined ? "" : Math.round(now * full * 10) / 10;
  return `${sums.map((n) => `<button type="button" class="btn small num" ${at(n)}>${n}점</button>`).join("")}<label class="typed">직접 입력 <input type="number" min="0" max="${full}" step="any" data-give="${it.id}" data-name="${esc(name)}" data-full="${full}" value="${typed}">점</label>`;
}
// 컴퓨터로 본 학생의 칸을 누르면 쓴 답을 보여 주고 점수를 고치게 한다. 종이로 본 학생의 서술형도 여기서 점수를 고른다(answer 는 null).
function answerBox(it, name, answer) {
  const i = set.items.indexOf(it), v = (answer ?? "").trim(), done = set.result.students.find((s) => s.name === name)?.marks[it.id] !== undefined;
  openBox(`<form method="dialog" class="seen"><h2>${esc(name)}, ${i + 1}번</h2><div class="stack">${questionHtml(it)}<dl class="facts">${answer === null ? "" : `<div><dt>학생 답</dt><dd>${v ? esc(said(it, answer)) : "쓰지 않음"}</dd></div>`}
    <div><dt>${it.type === "essay" ? "모범답안" : "정답"}</dt><dd>${esc(said(it, it.answer))}</dd></div>${it.rubric.length ? `<div><dt>채점 기준</dt><dd>${it.rubric.map((r) => `${esc(r.criterion)} (${r.points}점)`).join("<br>")}</dd></div>` : ""}</dl>
    <div class="gives">${gradeButtons(it, name)}</div></div><div class="row">${done && (answer === null || it.type === "essay" && v) ? `<button type="button" class="btn" data-act="grade" data-item="${it.id}" data-name="${esc(name)}" data-mark="">채점 취소</button>` : ""}<button class="btn" value="">닫기</button></div></form>`);
}
// 단답형을 정답과 다르게 쓴 답과 서술형은 교사가 보고 점수를 정한다.
function answersToCheck() {
  const rows = set.items.flatMap((it, i) => it.type !== "short" && it.type !== "essay" ? [] : inOrder(set.exam?.entries ?? []).filter((e) => e.submitted && (e.answers[it.id] ?? "").trim()
    && set.result.students.find((s) => s.name === e.name)?.marks[it.id] === undefined).map((e) => ({ it, i, e })));
  if (!rows.length) return "";
  return `<section class="card stack"><div><h2>확인할 답 ${rows.length}개</h2><p class="muted">${set.exam.show ? "모두 채점해야 점수가 나옵니다. 그전까지 학생 화면에는 ‘채점 중’으로 보입니다." : "모두 채점해야 점수가 나옵니다."}</p></div><ul class="checks">${rows.map(({ it, i, e }, n) => `<li>${rows[n - 1]?.it === it ? "" : `<div class="ask"><p><b class="num">${i + 1}번</b> ${esc(it.question)}</p>
    <p class="muted">${it.type === "essay" ? "모범답안" : "정답"}: ${esc(it.answer)}</p>${it.rubric.length ? `<p class="muted">채점 기준: ${it.rubric.map((r) => `${esc(r.criterion)} (${r.points}점)`).join(", ")}</p>` : ""}</div>`}
    <div class="given ${it.type === "essay" ? "long" : ""}"><div><b>${esc(e.name)}</b><p>${esc(e.answers[it.id])}</p></div><div class="row">${gradeButtons(it, e.name)}</div></div></li>`).join("")}</ul></section>`;
}
// 시험을 보는 동안 새로 들어온 학생과 답안을 가져온다. 화면에서 매긴 점수는 바꾸지 않는다.
function watchExam() {
  clearTimeout(examTimer);
  if (!set?.exam?.open || route.tab !== "result") return;
  const mine = token;
  examTimer = setTimeout(async () => {
    try {
      const id = set.id;
      await flush();
      const at = edits, next = await api(`/sets/${id}`);
      if (mine === token && set?.id === id && at === edits && takeExam(next)) { // 그사이 채점을 바꾸었으면 다음에 다시 가져온다.
        if (!main.contains(document.activeElement) || !document.activeElement.matches("input, textarea, select, .mark, .checks button")) drawResult();
        else drawExam();
      }
    } catch (e) { if (mine === token) toast(e.message, true); }
    if (mine === token) watchExam();
  }, 3000);
}
// 입력하는 중에는 시험 칸만 새로 그린다.
function drawExam() {
  const box = $("#exam-area");
  if (box && !box.contains(document.activeElement)) { box.innerHTML = examCard(); wirePeople(); }
}
function wirePeople() { if ($(".people")) $(".people").ontoggle = (e) => { examOpenList = e.target.open; }; }
function takeExam(next) {
  const before = JSON.stringify(set.exam);
  set.exam = next.exam;
  for (const s of next.result.students) {
    const mine = set.result.students.find((x) => x.name === s.name);
    if (!mine) set.result.students.push(s); else for (const [k, v] of Object.entries(s.marks)) mine.marks[k] ??= v;
  }
  return before !== JSON.stringify(set.exam);
}
function drawResult() {
  if (!set) return frame(noSet("아직 평가지가 없습니다", "평가지를 만든 뒤 결과를 입력할 수 있습니다."));
  const { students, cut } = set.result, items = set.items;
  const levels = students.map((s) => levelOf(score(s, items), cut));
  const left = $(".scroll")?.scrollLeft ?? 0;
  const scores = students.map((s) => score(s, items)).filter((v) => v !== null);
  const half = (s) => { const n = ungraded(s, items); return n > 0 && n < items.length; }, late = students.filter(half).length;
  const given = Object.fromEntries((set.exam?.entries ?? []).filter((e) => e.submitted).map((e) => [e.name, e.answers]));
  frame(`<div class="stack">${setHead(students.length && items.length ? button("xlsx", `${ARROW}엑셀로 받기`, "만드는 중", 'data-act="xlsx"') : "")}
      ${items.length && set.status !== "running" ? `<div id="exam-area">${examCard()}</div>` : ""}${answersToCheck()}
      ${students.length ? `<div class="cut"><label>상 <input type="number" id="high" min="1" max="100" value="${cut.high}">점 이상</label><label>중 <input type="number" id="mid" min="0" max="99" value="${cut.mid}">점 이상</label>${items.length && !set.exam && students.some((s) => items.some((it) => s.marks[it.id] === undefined)) ? '<button type="button" class="btn" data-act="fill-right">빈칸을 모두 맞음으로</button>' : ""}</div>` : ""}
    ${students.length && items.length ? `<div class="summary"><div><span class="muted">평균</span> <b class="num">${scores.length ? Math.round(scores.reduce((a, b) => a + b, 0) / scores.length) : "-"}</b>점</div>${[...LEVELS].reverse().map((lv) => `<div><span class="level ${lv}">${lv}</span> <b class="num">${levels.filter((x) => x === lv).length}</b>명</div>`).join("")}</div>
    ${late ? `<p class="notice">채점이 끝나지 않은 학생 <b class="num">${late}명</b>은 평균과 성취도에서 뺐습니다.</p>` : ""}
    <div class="scroll" tabindex="0" aria-label="채점표"><table class="grid"><thead><tr><th>학생</th>${items.map((it, i) => `<th class="num" title="${esc(it.question)}">${i + 1}</th>`).join("")}<th>점수</th><th>성취도</th><th></th></tr></thead>
      <tbody>${students.map((s, r) => `<tr><th title="${esc(s.name)}">${esc(s.name)}</th>${items.map((it, i) => { const m = s.marks[it.id]; return `<td><button type="button" class="mark ${m === 1 ? "ok" : m === 0 ? "no" : m === undefined ? "" : "half"}" ${given[s.name]?.[it.id] ? `title="학생 답: ${esc(said(it, given[s.name][it.id]))}"` : ""} data-act="mark" data-r="${r}" data-item="${it.id}" aria-label="${esc(s.name)} ${i + 1}번 ${m === 1 ? "맞음" : m === 0 ? "틀림" : m === undefined ? "채점 전" : `${it.points}점 가운데 ${Math.round(m * it.points * 10) / 10}점`}">${m === 1 ? "○" : m === 0 ? "✕" : m === undefined ? "" : Math.round(m * it.points * 10) / 10}</button></td>`; }).join("")}
        <td class="num">${half(s) ? `<span class="muted" title="${ungraded(s, items)}문항을 아직 채점하지 않았습니다.">채점 중</span>` : score(s, items) === null ? "-" : `<span title="${earned(s, items)} / ${total(items)}점">${score(s, items)}</span>`}</td><td>${levels[r] ? `<span class="level ${levels[r]}">${levels[r]}</span>` : "-"}</td>
        <td>${given[s.name] ? "" : `<button type="button" class="text" data-act="all-right" data-r="${r}">모두 맞음</button> `}<button type="button" class="text danger" data-act="student-del" data-r="${r}">삭제</button></td></tr>`).join("")}</tbody>
      <tfoot><tr class="worths"><th>배점</th>${items.map((it) => `<td class="num">${it.points}</td>`).join("")}<td class="num">${total(items)}</td><td></td><td></td></tr><tr><th>정답률</th>${items.map((it) => { const v = rate(it); return `<td class="num">${pending(it) ? '<span class="muted">채점 중</span>' : v === null ? "-" : v + "%"}</td>`; }).join("")}<td></td><td></td><td></td></tr></tfoot></table></div>
    ${goalRates()}
    <p class="muted">칸을 누르거나 O, X 키로 채점합니다. 서술형은 칸을 누르면 점수를 고를 수 있습니다.${set.exam ? " 컴퓨터로 본 학생은 칸을 누르면 쓴 답이 나옵니다." : ""} 점수는 배점을 반영해 100점 만점으로 바꾼 값입니다. 자동으로 저장되고, 학생 이름은 AI에 보내지 않습니다.</p>` : ""}
    <form class="card stack" id="add"><div class="between"><h2>학생 명단</h2>
        <label class="btn pickfile ${busy.has("roster") ? "busy" : students.length || draft.names ? "" : "primary"}">${busy.has("roster") ? "읽는 중" : "출석부 불러오기"}<input type="file" ${busy.has("roster") ? "disabled" : ""} accept=".xlsx,.xlsm,.xls,.csv,.txt,.hwp,.hwpx,.docx,.pdf"></label></div>
      ${rosters.length ? `<div><span class="label">저장한 반</span><div class="rosters" style="margin-top:6px">${rosters.map((r, i) => `<span><button type="button" data-act="roster-use" data-i="${i}">${esc(r.name)} (${r.students.length}명)</button><button type="button" data-act="roster-del" data-i="${i}" aria-label="${esc(r.name)} 명단 삭제">삭제</button></span>`).join("")}</div></div>` : ""}
      <label class="field"><span>번호와 이름 <small>한 줄에 한 명</small></span><textarea name="names" rows="${draft.names ? 10 : 4}" placeholder="예: 1 김하늘">${esc(draft.names)}</textarea></label>
      <label class="field"><span>반 이름 <small>선택</small></span><input type="text" name="room" maxlength="40" value="${esc(draft.room)}" placeholder="예: 2학년 3반"></label>
      <div class="end"><button class="btn ${draft.names || !students.length ? "primary" : ""}">학생 넣기</button></div></form></div>`);
  if ($(".scroll")) $(".scroll").scrollLeft = left;
  wirePeople();
  const box = $("#add"), { names: area, room } = box.elements;
  $("input[type=file]", box).onchange = (e) => { if (e.target.files[0]) readRoster(e.target.files[0]); };
  box.oninput = () => { draft = { names: area.value, room: room.value }; };
  box.onsubmit = guard(async (e) => {
    e.preventDefault();
    const names = apart(area.value.split("\n").map((n) => n.replace(/\s+/g, " ").trim().slice(0, 40)).filter(Boolean)), title = room.value.trim();
    if (!names.length) return toast("이름이나 번호를 적어 주세요.", true);
    // 저장한 반 이름을 다시 쓰면 기존 학생과 개인 코드가 사라질 수 있어 어떻게 할지 묻는다.
    const old = rosters.find((r) => r.name === title)?.students ?? [], gone = old.filter((n) => !names.includes(n));
    let list = names;
    if (gone.length) {
      const how = await openBox(`<form method="dialog"><h2>이미 있는 반</h2><p>'${esc(title)}' 명단에 학생 ${old.length}명이 있습니다. 새 명단으로 바꾸면 여기에 없는 ${gone.length}명은 빠지고 개인 코드도 쓸 수 없습니다.</p>
        <div class="row"><button class="btn" value="">취소</button><button class="btn" value="swap">새 명단으로 바꾸기</button><button class="btn primary" value="add">기존 명단에 추가</button></div></form>`);
      if (!how) return;
      if (how === "add") list = [...new Set([...old, ...names])];
    }
    if (list.length > 200) return toast("한 반에는 200명까지 넣을 수 있습니다.", true);
    if (!addStudents(names)) return;
    draft = { names: "", room: "" };
    if (title) { await api("/rosters", "PUT", { name: title, students: list }); await loadRosters(); }
    if (route.tab === "result" && set) drawResult();
  });
  for (const k of ["high", "mid"]) if ($("#" + k)) $("#" + k).onchange = () => {
    const next = { high: parseInt($("#high").value), mid: parseInt($("#mid").value) };
    if (!(next.mid >= 0 && next.high <= 100 && next.mid < next.high)) { toast("'상' 기준은 '중' 기준보다 높아야 합니다.", true); return drawResult(); }
    set.result.cut = next; saveResult(); drawResult();
  };
}

// ── 보강 ──
function drawPlan() {
  if (!set) return frame(noSet("아직 평가지가 없습니다", "평가지를 만든 뒤 지도안을 만들 수 있습니다."));
  const plan = set.plans[level], key = `plan${set.id}${level}`, { students, cut } = set.result;
  const who = students.filter((s) => levelOf(score(s, set.items), cut) === level).map((s) => s.name);
  const can = set.items.length && set.status !== "running";
  frame(`<div class="stack">${setHead()}<div class="between"><div class="seg" role="group" aria-label="성취도">${LEVELS.map((lv) => `<button type="button" data-act="level" data-level="${lv}" aria-pressed="${lv === level}">성취도 ${lv}</button>`).join("")}</div>
      ${plan ? `<div class="row">${button(key, "다시 만들기", "만드는 중", 'data-act="plan"')}${downloads([["plan", "지도안(교사용)"], ["tasks", "보강과제(학생용)"]])}</div>` : ""}</div>
    ${who.length ? `<p><b>대상 학생 ${who.length}명</b> <span class="muted">${who.slice(0, 12).map(esc).join(", ")}${who.length > 12 ? ` 외 ${who.length - 12}명` : ""}</span></p>` : ""}
    ${students.some((s) => { const n = ungraded(s, set.items); return n > 0 && n < set.items.length; }) ? '<p class="notice">채점이 끝나지 않은 학생이 있습니다. 채점을 마치면 대상 학생이 달라질 수 있습니다.</p>' : ""}
    ${plan ? `<article class="card plan"><section><h2>어디서 막히는가</h2><p>${esc(plan.diagnosis)}</p>${plan.used_result ? '<p class="muted">입력한 학생 결과의 오답률을 반영했습니다.</p>' : ""}</section>
      <section><h2>다시 다룰 개념</h2><div class="focus">${plan.focus.map((f) => `<div><h3>${esc(f.concept)}</h3><p>${esc(f.explanation)}</p></div>`).join("")}</div></section>
      <section><h2>수업 순서</h2><ol class="steps">${plan.steps.map((s) => `<li><span class="min num">${s.minutes}분</span><div><h3>${esc(s.title)}</h3><p>${esc(s.activity)}</p><blockquote>${esc(s.teacher_talk)}</blockquote></div></li>`).join("")}</ol></section>
      <section><h2>보강과제</h2><ol class="tasks">${plan.tasks.map((t, i) => `<li><b class="num">${i + 1}</b><div><p>${esc(t.question)}</p><p class="hint">힌트: ${esc(t.hint)}</p><p class="answer">정답: ${esc(t.answer)}</p>${t.note ? `<p class="warn"><b>검토 필요</b> ${esc(t.note)}</p>` : ""}</div></li>`).join("")}</ol></section></article>`
      : `<div class="empty"><h2>성취도 '${level}' 학생을 위한 지도안</h2><p>${students.length ? "많이 틀린 문항을 중심으로 만듭니다." : "예상 오답을 바탕으로 만듭니다."}${busy.has(key) ? " 보통 4분, 길면 8분쯤 걸립니다." : ""}</p>${button(key, "지도안 만들기", "만드는 중", `data-act="plan" ${can ? "" : "disabled"}`, "primary")}</div>`}</div>`);
}

// ── 동작 ──
const printQuery = (path, view) => path + new URLSearchParams({ set: set.id, view, ...(view === "plan" || view === "tasks" ? { level } : {}) });
async function save(url) {
  const res = await fetch(url).catch(() => { throw new Error("서버에 연결할 수 없습니다. 채움이 실행 중인지 확인해 주세요."); });
  if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail ?? "파일을 만들지 못했습니다.");
  const link = document.createElement("a");
  link.href = URL.createObjectURL(await res.blob());
  link.download = decodeURIComponent(res.headers.get("Content-Disposition").split("''")[1]);
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60000);
  toast(`'${link.download}' 파일을 내려받았습니다.`);
}
const acts = {
  copy: async (el) => {
    try { await navigator.clipboard.writeText(el.dataset.text); } catch { return toast("복사하지 못했습니다. 코드를 직접 적어 주세요.", true); }
    el.innerHTML = CHECK;
    setTimeout(() => { el.innerHTML = COPY; }, 1500);
    toast("복사했습니다.");
  },
  codes: async (el) => {
    const name = el.dataset.room ?? $("#exam-set").elements.room.value, { people } = await api(`/rosters/codes?name=${encodeURIComponent(name)}`);
    const spaced = (code) => `${code.slice(0, 3)} ${code.slice(3)}`;
    const next = await openBox(`<form method="dialog"><h2>${esc(name)} 개인 코드 <span class="muted">${people.length}명</span></h2>
      <ul class="codes">${people.map((p) => `<li><span>${esc(p.name)}</span><b class="num">${spaced(p.code)}</b>${copyButton(p.code, esc(p.name) + " 코드")}</li>`).join("")}</ul>
      <div class="row"><button class="btn" value="renew">새로 만들기</button><button class="btn" value="">닫기</button><button class="btn primary" value="pdf">${ARROW}PDF 받기</button></div></form>`);
    if (next === "pdf") { toast("PDF를 만드는 중입니다."); await save(`/api/rosters/codes.pdf?name=${encodeURIComponent(name)}`); }
    if (next === "renew" && await confirmBox("개인 코드 새로 만들기", `'${name}' 학생들의 개인 코드를 모두 바꿉니다. 나누어 준 코드는 쓸 수 없으니 다시 나누어 주세요.`, "새로 만들기")) {
      await api(`/rosters/codes?name=${encodeURIComponent(name)}`, "POST");
      toast("개인 코드를 새로 만들었습니다.");
    }
  },
  "exam-big": () => {
    const e = set.exam, clock = e.begun && e.minutes;
    openBox(`<form method="dialog" class="big"><p>주소</p><b>${esc(e.address.replace("http://", ""))}</b><p>시험 코드</p><b class="code num">${e.code.slice(0, 3)} ${e.code.slice(3)}</b>
      <p>${clock ? "남은 시간" : "시험 시간"}</p><b class="num ${clock ? "exam-left" : ""}">${clock ? examLeft() : e.minutes ? `${e.minutes}분` : "제한 없음"}</b><button class="btn">닫기</button></form>`);
  },
  "exam-begin": async () => {
    const come = set.exam.entries.filter((e) => !e.submitted).length, late = set.exam.expected.filter((n) => !set.exam.entries.some((e) => e.name === n)).length;
    if ((!come || late > 0) && await openBox(`<form method="dialog"><h2>시험 시작</h2><p>${come ? `아직 들어오지 않은 학생이 ${late}명 있습니다.` : "준비한 학생이 없습니다."} 지금 시작할까요?</p><div class="row"><button class="btn" value="">기다리기</button><button class="btn primary" value="yes">시작</button></div></form>`) !== "yes") return;
    await examWork(() => api(`/sets/${set.id}/exam/begin`, "POST"));
  },
  "exam-more": async () => { await examWork(() => api(`/sets/${set.id}/exam/more`, "POST", { minutes: 5 }).then(() => toast("시험 시간을 5분 늘렸습니다."))); },
  "exam-close": async () => {
    if (!set.exam.begun) return examWork(() => api(`/sets/${set.id}/exam/close`, "POST"));
    const still = set.exam.entries.filter((e) => !e.submitted).length;
    const hand = set.exam.show && set.items.some((it) => it.type === "essay" || it.type === "short") ? " 학생 점수는 채점을 모두 마친 뒤에 보입니다." : "";
    if (!await confirmBox("시험 끝내기", (still ? `아직 푸는 학생이 ${still}명 있습니다. 지금까지 쓴 답을 걷고 시험을 끝냅니다.` : "시험을 끝냅니다. 더 들어올 수 없습니다.") + hand, "끝내기")) return;
    await examWork(() => api(`/sets/${set.id}/exam/close`, "POST"));
  },
  "exam-reset": async (el) => {
    const { name, submitted } = set.exam.entries[+el.dataset.i];
    if ((set.exam.begun || submitted) && !await confirmBox("다시 보게 하기", `${name} 학생의 답안과 점수를 지웁니다. 학생은 코드로 다시 들어와 처음부터 풉니다.`, "지우기")) return;
    await flush();
    await api(`/sets/${set.id}/exam/entry?name=${encodeURIComponent(name)}`, "DELETE");
    edits += 1;
    const mine = set.result.students.find((s) => s.name === name);
    if (mine) mine.marks = {};
    takeExam(await api(`/sets/${set.id}`));
    drawResult();
  },
  grade: (el) => {
    const s = set.result.students.find((x) => x.name === el.dataset.name);
    if (el.dataset.mark === "") delete s.marks[el.dataset.item]; else s.marks[el.dataset.item] = +el.dataset.mark;
    saveResult(); drawResult();
    if ($("#dialog").open) $("#dialog").close();
  },
  xlsx: () => work("xlsx", async () => { await flush(); await save(`/api/sets/${set.id}/result.xlsx`); }, () => { if (set && route.tab === "result") drawResult(); }),
  print: (el) => { open(printQuery("/print?", el.dataset.view), "_blank"); },
  pdf: async (el) => {
    const url = printQuery(`/api/sets/${set.id}/pdf?`, el.dataset.view);
    await work("pdf", () => save(url), () => { if (set && editing === null && (route.tab === "quiz" || route.tab === "plan")) draw(); });
  },
  "edit-lesson": async () => {
    const next = await editBox("수업 정보 수정", [["title", "수업 제목", lesson.title, true], ["grade", "학년", lesson.grade], ["subject", "과목", lesson.subject], ["unit", "단원 또는 주차", lesson.unit]]);
    if (!next) return;
    if ($("#goals")) await saveGoals();
    await api(`/lessons/${lesson.id}`, "PATCH", next);
    Object.assign(lesson, next);
    draw(); drawSide();
  },
  "rename-set": async () => {
    const next = await editBox("평가지 제목 수정", [["title", "제목", set.title, true]]);
    if (!next) return;
    await api(`/sets/${set.id}`, "PATCH", next);
    set.title = lesson.sets.find((s) => s.id === set.id).title = next.title;
    draw();
  },
  view: (el) => { plain = !!el.dataset.plain; editing = draftItem = null; drawQuiz(); },
  "delete-lesson": async () => {
    if (!await confirmBox("수업 삭제", `'${lesson.title}' 수업을 삭제합니다. ${lesson.sets.length ? `평가지 ${lesson.sets.length}개와 학생 결과도 같이 지워지고 다시 살릴 수 없어요.` : "다시 살릴 수 없어요."}`, "삭제")) return;
    await api(`/lessons/${lesson.id}`, "DELETE");
    location.hash = "#/";
  },
  analyze: () => analyze(lesson.id),
  "goal-add": () => {
    const list = $("#goals");
    if (list.children.length >= 10) return toast("학습목표는 10개까지 적을 수 있습니다.", true);
    list.insertAdjacentHTML("beforeend", goalRow("", list.children.length));
    $("textarea", list.lastElementChild).focus();
  },
  "goal-del": async (el) => { el.closest("li").remove(); await saveGoals(); drawSource(); },
  concept: (el) => { conceptOn = +el.dataset.i; showConcept(conceptOn); },
  stop: async () => { await api(`/sets/${set.id}/stop`, "POST"); await reload(); drawQuiz(); },
  "delete-set": async () => {
    if (!await confirmBox("평가지 삭제", `'${set.title}'의 문항 ${set.items.length}개와 학생 결과, 지도안을 지웁니다. 다시 살릴 수 없어요.`, "삭제")) return;
    await api(`/sets/${set.id}`, "DELETE");
    set = null;
    if (location.hash === `#/${lesson.id}/quiz`) navigate(); else go(lesson.id, "quiz");
  },
  evidence: (_el, it) => {
    selected = it.id; drawQuiz();
    const pane = $(".evidence");
    if (getComputedStyle(pane).position === "static") pane.scrollIntoView({ block: "start" });
    const hit = $("mark", pane);
    if (hit) pane.scrollTop = hit.offsetTop - 120;
  },
  "evidence-close": () => {
    const id = selected;
    selected = null; drawQuiz();
    $(`.item[data-id="${id}"] [data-act=evidence]`)?.focus();
  },
  add: async () => {
    const box = openBox(`<form method="dialog" class="stack"><h2>문항 추가</h2>
      <label class="field"><span>유형</span><select name="type">${Object.entries({ ...TYPES, not: "객관식 부정형", combo: "객관식 합답형" }).map(([k, name]) => `<option value="${k}">${name}</option>`).join("")}</select></label>
      <label class="field"><span>난이도</span><select name="difficulty">${LEVELS.map((lv) => `<option ${lv === "중" ? "selected" : ""}>${lv}</option>`).join("")}</select></label>
      <label class="field"><span>학습목표</span><select name="objective">${lesson.objectives.map((o) => `<option value="${esc(o)}">${esc(o)}</option>`).join("")}</select></label>
      ${set.result.students.some((s) => Object.keys(s.marks).length) ? '<p class="box-note">이미 채점한 학생이 있습니다. 문항을 추가하면 그 학생들은 새 문항까지 채점해야 점수가 나옵니다.</p>' : ""}
      <div class="row"><button class="btn" value="">취소</button><button class="btn" value="own">직접 쓰기</button><button class="btn primary" value="ai">AI로 만들기</button></div></form>`);
    const how = await box, pick = Object.fromEntries($$("#dialog select").map((s) => [s.name, s.value]));
    if (!how) return;
    const special = pick.type in TYPES ? "" : pick.type, id = set.id;
    if (special) pick.type = "choice";
    if (how === "own") {
      draftItem = { ...pick, form: special || "basic", choices: special === "combo" ? ["ㄱ", "ㄴ", "ㄱ, ㄴ", "ㄴ, ㄷ", "ㄱ, ㄴ, ㄷ"] : pick.type === "choice" ? ["", "", "", "", ""] : [],
        question: { not: "에 대한 설명으로 옳지 않은 것은?", combo: "에 대한 설명으로 옳은 것을 <보기>에서 모두 고른 것은?\n<보기>\nㄱ. \nㄴ. \nㄷ. " }[special] ?? "", answer: pick.type === "choice" ? 0 : pick.type === "ox" ? "O" : "", accepted: [], explanation: "",
        rubric: pick.type === "essay" ? [{ criterion: "", points: 3 }, { criterion: "", points: 2 }] : [], misconceptions: [] };
      editing = 0; drawQuiz(); $(".edit textarea").focus();
      return;
    }
    await work("add", async () => {
      const made = await api(`/sets/${id}/items`, "POST", { ...pick, form: special || "basic" });
      if (set?.id !== id) return;
      await reload();
      toast(`${set.items.findIndex((x) => x.id === made.id) + 1}번 문항을 추가했습니다.`);
    }, () => { if (route.tab === "quiz" && set?.id === id && editing === null) drawQuiz(); });
  },
  edit: (_el, it) => { draftItem = null; editing = it.id; drawQuiz(); $(".edit textarea").focus(); },
  cancel: () => { editing = draftItem = null; drawQuiz(); },
  check: () => {
    const id = set.id;
    return work("check", async () => {
      const got = await api(`/sets/${id}/check`, "POST");
      if (set?.id !== id) return;
      set.leaks = got;
      toast(got.found.length ? `정답이 드러나는 문항을 ${new Set(got.found.map((f) => f.target)).size}개 찾았습니다.` : "정답이 드러나는 문항이 없습니다.");
    }, () => { if (route.tab === "quiz" && set?.id === id && editing === null) drawQuiz(); });
  },
  "leak-ok": async (el, it) => { await api(`/sets/${set.id}/leaks/ok`, "POST", { giver: +el.dataset.giver, target: it.id }); await reload(); drawQuiz(); },
  points: async () => {
    if (set.exam?.open) return toast("시험을 보는 중입니다. 시험을 끝낸 뒤에 배점을 바꿔 주세요.", true);
    const kinds = Object.entries(TYPES).filter(([k]) => set.items.some((it) => it.type === k));
    const box = openBox(`<form method="dialog" class="worth-box"><h2>배점</h2><div class="stack">
      <div><span class="label">유형별로 한 번에</span><div class="kinds">${kinds.map(([k, name]) => { const same = new Set(set.items.filter((it) => it.type === k).map((it) => it.points)); return `<label><span>${name}</span><input type="number" min="1" max="100" data-kind="${k}" value="${same.size === 1 ? [...same][0] : ""}">점</label>`; }).join("")}</div></div>
      <ul>${set.items.map((it, i) => `<li><b class="num">${i + 1}</b><span>${esc(it.question.split("\n")[0])}</span><label><input type="number" min="1" max="100" required name="p${it.id}" data-type="${it.type}" value="${it.points}" aria-label="${i + 1}번 배점">점</label></li>`).join("")}</ul>
      <div class="between"><span>총점 <b class="num" id="worth-sum"></b></span><button type="button" class="btn small" id="worth-100">100점으로 맞추기</button></div>
      <p class="muted">서술형은 채점 기준의 점수도 같은 비율로 바뀝니다. 이미 채점한 결과에는 바로 반영됩니다.</p></div>
      <div class="row"><button type="button" class="btn" id="worth-no">취소</button><button class="btn primary" value="yes">저장</button></div></form>`);
    const form = $("#dialog form"), fields = $$("ul input", form), sum = () => fields.reduce((a, f) => a + (parseInt(f.value) || 0), 0), show = () => ($("#worth-sum").textContent = `${sum()}점`);
    show();
    $("#worth-no").onclick = () => $("#dialog").close("");
    form.oninput = (e) => {
      const kind = e.target.dataset.kind;
      if (kind && e.target.value) fields.filter((f) => f.dataset.type === kind).forEach((f) => (f.value = e.target.value));
      show();
    };
    // 지금 배점의 비율을 지키면서 합이 100이 되게 나눈다.
    $("#worth-100").onclick = () => {
      const now = fields.map((f) => Math.max(1, parseInt(f.value) || 1)), all = now.reduce((a, b) => a + b, 0), exact = now.map((n) => (n * 100) / all), out = exact.map((x) => Math.max(1, Math.floor(x)));
      const order = exact.map((x, i) => [x - out[i], i]).sort((a, b) => b[0] - a[0]);
      for (let n = 0, rest = 100 - out.reduce((a, b) => a + b, 0); rest > 0; n++, rest--) out[order[n % order.length][1]]++;
      for (let rest = out.reduce((a, b) => a + b, 0) - 100; rest > 0; rest--) out[out.indexOf(Math.max(...out))]--;
      fields.forEach((f, i) => (f.value = out[i]));
      $$("[data-kind]", form).forEach((k) => { const same = new Set(fields.filter((f) => f.dataset.type === k.dataset.kind).map((f) => f.value)); k.value = same.size === 1 ? [...same][0] : ""; });
      show();
    };
    if (await box !== "yes") return;
    await flush();
    await api(`/sets/${set.id}/points`, "PUT", { points: Object.fromEntries(fields.map((f) => [f.name.slice(1), parseInt(f.value)])) });
    await reload(); drawQuiz();
    toast("배점을 저장했습니다.");
  },
  confirm: async (_el, it) => { await api(`/items/${it.id}/confirm`, "POST"); await reload(); drawQuiz(); },
  again: async (_el, it) => {
    if (it.edited && !await confirmBox("문항 다시 만들기", "직접 수정한 문항입니다. 다시 만들면 수정한 내용이 없어져요.", "다시 만들기")) return;
    const id = set.id;
    await work("item" + it.id, async () => { await flush(); await api(`/items/${it.id}/regenerate`, "POST"); if (set?.id === id) { set.result.students.forEach((s) => delete s.marks[it.id]); await reload(); } },
      () => { if (route.tab === "quiz" && set?.id === id && editing === null) drawQuiz(); });
  },
  up: (_el, it) => move(it, -1),
  down: (_el, it) => move(it, 1),
  remove: async (_el, it) => {
    if (!await confirmBox("문항 삭제", `${set.items.indexOf(it) + 1}번 문항을 지웁니다. 뒤 문항 번호가 하나씩 당겨져요.`, "삭제")) return;
    await api(`/items/${it.id}`, "DELETE");
    if (selected === it.id) selected = null;
    await reload(); drawQuiz();
  },
  mark: (el) => {
    const { name } = set.result.students[+el.dataset.r], entry = set.exam?.entries.find((e) => e.submitted && e.name === name);
    if (entry) return answerBox(set.items.find((x) => x.id === +el.dataset.item), name, entry.answers[el.dataset.item] ?? "");
    const marks = set.result.students[+el.dataset.r].marks, id = el.dataset.item, essay = set.items.find((x) => x.id === +id);
    if (essay.type === "essay") return answerBox(essay, name, null);
    if (marks[id] === 1) marks[id] = 0; else if (marks[id] === 0) delete marks[id]; else marks[id] = 1;
    saveResult(); drawResult();
    $(`.mark[data-r="${el.dataset.r}"][data-item="${id}"]`).focus({ preventScroll: true });
  },
  "fill-right": () => { set.result.students.forEach((s) => set.items.forEach((it) => { s.marks[it.id] ??= 1; })); saveResult(); drawResult(); },
  "all-right": (el) => { const s = set.result.students[+el.dataset.r]; set.items.forEach((it) => (s.marks[it.id] = 1)); saveResult(); drawResult(); },
  "student-del": async (el) => {
    const i = +el.dataset.r;
    if (!await confirmBox("학생 삭제", `${set.result.students[i].name} 학생과 채점한 내용을 이 평가지에서 뺍니다.`, "삭제")) return;
    const [{ name }] = set.result.students.splice(i, 1);
    saveResult();
    if (set.exam?.entries.some((e) => e.name === name)) {
      await flush();
      await api(`/sets/${set.id}/exam/entry?name=${encodeURIComponent(name)}`, "DELETE");
      edits += 1;
      set.exam.entries = set.exam.entries.filter((e) => e.name !== name);
    }
    drawResult();
  },
  "roster-use": (el) => { if (addStudents(rosters[+el.dataset.i].students)) drawResult(); },
  "roster-del": async (el) => {
    const { name } = rosters[+el.dataset.i];
    if (!await confirmBox("명단 삭제", `'${name}' 명단을 지웁니다. 평가지에 이미 넣은 학생은 그대로 남아요.`, "삭제")) return;
    await api(`/rosters?name=${encodeURIComponent(name)}`, "DELETE");
    await loadRosters();
    if (route.id) drawResult(); else await drawSettings(token);
  },
  level: (el) => { level = el.dataset.level; drawPlan(); },
  plan: async () => {
    const id = set.id, lv = level;
    await work(`plan${id}${lv}`, async () => {
      await flush();
      const plan = await api(`/sets/${id}/plans/${encodeURIComponent(lv)}`, "POST");
      if (set?.id === id) set.plans[lv] = plan;
    }, () => { if (route.tab === "plan" && set?.id === id) drawPlan(); });
  },
};
async function move(it, step) {
  const ids = set.items.map((x) => x.id), i = ids.indexOf(it.id);
  [ids[i], ids[i + step]] = [ids[i + step], ids[i]];
  await api(`/sets/${set.id}/order`, "PUT", { ids });
  await reload(); drawQuiz();
  $(`.item[data-id="${it.id}"]`).scrollIntoView({ block: "nearest" });
}
for (const area of [main, $("#dialog")]) area.addEventListener("click", guard(async (e) => {
  const el = e.target.closest("[data-act]");
  if (!el || el.disabled) return;
  const id = +el.closest(".item")?.dataset.id;
  await acts[el.dataset.act](el, set?.items.find((x) => x.id === id));
}));
// 채점표 키보드 입력. 한글 자판 상태의 O(ㅐ)와 X(ㅌ)도 받는다.
main.addEventListener("keydown", (e) => {
  const cell = e.target.closest(".mark");
  if (!cell || e.ctrlKey || e.metaKey || e.altKey) return;
  const cols = set.items.length, rows = set.result.students.length, cells = $$(".mark");
  let at = cells.indexOf(cell);
  const step = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: cols, ArrowUp: -cols }[e.key];
  const mark = { KeyO: 1, Digit1: 1, Numpad1: 1, KeyX: 0, Digit0: 0, Numpad0: 0 }[e.code], clear = e.key === "Backspace" || e.key === "Delete";
  if (step === undefined && mark === undefined && !clear) return;
  e.preventDefault();
  if (step !== undefined) at += step;
  else {
    const marks = set.result.students[+cell.dataset.r].marks;
    if (clear) delete marks[cell.dataset.item]; else { marks[cell.dataset.item] = mark; at += 1; }
    saveResult(); drawResult();
  }
  if (at >= 0 && at < cols * rows) $$(".mark")[at].focus();
});
async function examWork(fn) {
  await flush();
  await work("exam", async () => { await fn(); takeExam(await api(`/sets/${set.id}`)); }, () => { if (route.tab === "result" && set) drawResult(); });
  watchExam();
}
main.addEventListener("submit", guard(async (e) => {
  if (e.target.id === "exam-set") {
    e.preventDefault();
    const { room, minutes, show } = e.target.elements;
    examForm = { room: room.value, minutes: Math.max(0, Math.min(300, parseInt(minutes.value) || 0)), show: show.checked };
    const risky = set.items.filter((it) => it.notes.length || set.leaks.found.some((f) => f.target === it.id)).length, unseen = set.items.length > 1 && !set.leaks.checked;
    if ((risky || unseen) && await openBox(`<form method="dialog"><h2>시험 열기</h2><p>${risky ? `검토가 필요한 문항이 ${risky}개 있습니다.` : "한 문항이 다른 문항의 정답을 알려 주는지 아직 검사하지 않았습니다."} 문항 화면에서 확인한 뒤에 여는 것이 좋습니다.</p>
      <div class="row"><button class="btn" value="open">그대로 열기</button><button class="btn primary" value="see">문항 확인</button></div></form>`) !== "open") {
      if ($("#dialog").returnValue === "see") go(lesson.id, "quiz");
      return;
    }
    return examWork(() => api(`/sets/${set.id}/exam`, "POST", examForm));
  }
  if (!e.target.matches(".edit")) return;
  e.preventDefault();
  const it = set.items.find((x) => x.id === editing), send = e.submitter ?? $("button.primary", e.target);
  if (send.disabled) return; // 두 번 눌러도 한 번만 저장한다.
  send.disabled = true;
  try {
    await flush();
    if (draftItem) await api(`/sets/${set.id}/items/own`, "POST", { type: draftItem.type, difficulty: draftItem.difficulty, form: draftItem.form, objective: draftItem.objective, ...readEdit(e.target, draftItem) });
    else await api(`/items/${it.id}`, "PUT", readEdit(e.target, it));
  } catch (err) { send.disabled = false; throw err; }
  editing = draftItem = null;
  await reload(!!set.exam); drawQuiz(); // 정답을 고치면 서버가 시험 답안을 다시 채점한다.
  toast("저장했습니다.");
}));
main.addEventListener("change", (e) => {
  if (e.target.closest("#exam-set")) { // 다시 그려도 고른 값이 남게 한다.
    const { room, minutes, show } = e.target.form.elements;
    examForm = { room: room.value, minutes: +minutes.value || 0, show: show.checked };
  } if (e.target.id === "pick") go(lesson.id, route.tab, e.target.value); });
addEventListener("pagehide", () => {
  if (pendingSave) fetch("/api" + pendingSave.path, { method: "PUT", keepalive: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify(pendingSave.data) }).catch(() => {});
});

// ── 이동 ──
document.addEventListener("change", (e) => {
  const el = e.target;
  if (!el.dataset?.give) return;
  const n = parseFloat(el.value), full = +el.dataset.full;
  if (!(n >= 0 && n <= full)) { el.value = ""; return toast(`0점에서 ${full}점 사이로 적어 주세요.`, true); }
  acts.grade({ dataset: { item: el.dataset.give, name: el.dataset.name, mark: String(n / full) } });
});
const navigate = guard(async () => {
  if ($("#dialog").open) $("#dialog").close();
  const mine = ++token;
  clearTimeout(timer);
  await flush();
  const [id, tab, setId] = location.hash.replace(/^#\/?/, "").split("/");
  const old = route;
  route = { settings: id === "settings", id: +id || null, tab: TABS.some(([k]) => k === tab) ? tab : "source" };
  if (old.id !== route.id) { conceptOn = null; form.from = form.to = 0; form.title = ""; }
  editing = draftItem = null;
  drawSide().catch((e) => toast(e.message, true));
  $("#settings-link").toggleAttribute("aria-current", route.settings);
  if (!route.id) { lesson = set = null; if (route.settings) await drawSettings(mine); else drawStart(); return; }
  try {
    const nextLesson = await api(`/lessons/${route.id}`);
    if (route.tab === "result") await loadRosters();
    if (mine !== token) return;
    const wanted = +setId || (set?.lesson_id === route.id ? set.id : 0);
    const found = nextLesson.sets.find((s) => s.id === wanted) || nextLesson.sets[0];
    const nextSet = found ? await api(`/sets/${found.id}`) : null;
    if (mine !== token) return;
    if (set?.id !== nextSet?.id) selected = null;
    lesson = nextLesson; set = nextSet;
  } catch (e) {
    if (mine !== token) return;
    if (e.status === 404) { toast("없어진 수업입니다.", true); location.hash = "#/"; return; }
    throw e;
  }
  draw();
  if (old.tab !== route.tab || old.id !== route.id) scrollTo(0, 0);
  poll();
  watchExam();
});
addEventListener("hashchange", navigate);
navigate();
drawModel().catch(() => {});
setInterval(() => drawModel().catch(() => {}), 30000);
