// 교사 화면, 학생 화면, 인쇄 화면이 함께 쓰는 도구
export const TYPES = { choice: "객관식", ox: "OX", short: "단답형", essay: "서술형" };
export const LEVELS = ["하", "중", "상"];

const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
export const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ESC[c]);

export async function api(path, method = "GET", body) {
  const options = { method };
  if (body instanceof FormData) options.body = body;
  else if (body !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch("/api" + path, options);
  } catch {
    throw new Error("서버에 연결할 수 없습니다. 채움이 실행 중인지 확인해 주세요.");
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const error = new Error(typeof data?.detail === "string" ? data.detail : "입력한 값을 확인해 주세요.");
    error.status = res.status;
    throw error;
  }
  return data;
}

export const typeName = (it) => TYPES[it.type] + ({ not: " 부정형", combo: " 합답형" }[it.form] ?? "");
// 질문 글. 합답형의 <보기>는 상자로, 부정형의 '않은'은 밑줄로 나타낸다.
export function questionHtml(it, points = false) {
  const [ask, ...box] = it.question.split("\n<보기>\n");
  const text = it.form === "not" ? esc(ask).replace("옳지 않은", "<u>옳지 않은</u>") : esc(ask).replace("&lt;보기&gt;에서", '<span class="keepline">&lt;보기&gt;에서</span>');
  const worth = points ? ` <span class="worth">[${it.points}점]</span>` : "";
  return `<div class="q">${text}${worth}${box.length ? `<div class="view"><b>&lt;보기&gt;</b>${esc(box.join("\n"))}</div>` : ""}</div>`;
}
export const answerText = (it) => (it.type === "choice" ? `${it.answer + 1}번` : it.answer);

const total = (items) => items.reduce((a, it) => a + it.points, 0);
export { total };
// 교사가 배점을 정했거나 배점이 서로 다를 때만 시험지에 적는다.
export const showsPoints = (items) => items.some((it) => it.pointed || it.points !== items[0].points);
// 채점하지 않은 문항 수. 하나라도 있으면 점수를 내지 않는다. 일부만 센 점수를 성적으로 잘못 알 수 있다.
export const ungraded = (student, items) => items.filter((it) => typeof student.marks[it.id] !== "number").length;
export const earned = (student, items) => Math.round(items.reduce((a, it) => a + student.marks[it.id] * it.points, 0) * 100) / 100;
export function score(student, items) {
  return !items.length || ungraded(student, items) ? null : Math.round((earned(student, items) / total(items)) * 100);
}
export const levelOf = (value, cut) => (value === null ? "" : value >= cut.high ? "상" : value >= cut.mid ? "중" : "하");
