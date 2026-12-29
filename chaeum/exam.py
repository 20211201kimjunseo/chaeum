"""컴퓨터 시험. 학생에게 보이는 서버를 따로 띄워 교사 화면과 정답에는 닿지 못하게 한다.

반 명단을 저장하면 학생마다 개인 코드가 생기고, 교사는 이것을 미리 나누어 준다. 시험을 열면 여섯 자리 시험 코드가 생기고,
학생은 같은 네트워크에서 시험 코드와 개인 코드로 들어와 준비 화면에서 기다린다. 교사가 시작을 누르면 모두 함께 시험 화면으로 넘어간다. 이름은 개인 코드로 알 수 있어 학생이 적지 않는다.
"""
import json
import re
import secrets
import socket
import threading
import time
import unicodedata
from collections import Counter, defaultdict, deque
from datetime import datetime, timedelta
from typing import Annotated

import uvicorn
from fastapi import Cookie, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import config, db

LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # 0과 O, 1과 I와 L 처럼 헷갈리는 글자는 뺀다.
GRACE = 15  # 시간이 끝난 뒤 자동 제출이 도착하기를 기다리는 초
Text = Annotated[str, Field(max_length=3000)]


# ── 채점 ────────────────────────────────────────────────

def _plain(text: str) -> str:
    text = re.sub(r"\s+", "", unicodedata.normalize("NFC", str(text))).strip(".").lower()
    return re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)  # 41,819 와 41819 는 같은 답이다.


def grade(item: dict, answer: str | None) -> int | None:
    """맞으면 1, 틀리면 0. 사람이 봐야 하는 답은 None.

    단답형은 정답과 똑같이 쓴 답만 맞다고 한다. 다르게 쓴 답은 뜻이 같을 수 있어 교사가 정한다.
    """
    if answer is None:
        return None
    if not answer.strip():
        return 0
    if item["type"] in ("choice", "ox"):
        return int(answer == str(item["answer"]))
    if item["type"] == "short" and _plain(answer) in {_plain(a) for a in (item["answer"], *item["accepted"])}:
        return 1
    return None


def _fits(item: dict, answer: str) -> bool:
    """객관식과 OX 에서 고를 수 있는 답인가."""
    if item["type"] == "choice":
        return answer in {str(i) for i in range(len(item["choices"]))}
    return item["type"] != "ox" or answer in ("O", "X")


def merge(result: dict, items: list[dict], entries: list[dict]) -> dict:
    """제출한 학생을 채점표에 넣는다. 교사가 매긴 점수가 있으면 그대로 둔다."""
    rows = {s["name"]: s for s in result["students"]}
    for e in entries:
        if not e["submitted"]:
            continue
        if e["name"] not in rows:
            rows[e["name"]] = {"name": e["name"], "marks": {}}
            result["students"].append(rows[e["name"]])
        marks = rows[e["name"]]["marks"]
        for it in items:
            mark = grade(it, e["answers"].get(str(it["id"])))
            if mark is not None:
                marks.setdefault(str(it["id"]), mark)
    return result


def common_wrong(qset: dict) -> dict[int, str]:
    """문항마다 학생들이 실제로 많이 쓴 오답. 이름은 넣지 않는다."""
    out, marks = {}, {s["name"]: s["marks"] for s in qset["result"]["students"]}
    entries = [e for e in (qset["exam"] or {"entries": []})["entries"] if e["submitted"]]
    for it in qset["items"]:
        if it["type"] not in ("choice", "short"):
            continue
        i = str(it["id"])
        wrong = Counter(e["answers"].get(i, "").strip() for e in entries if marks.get(e["name"], {}).get(i) == 0)
        del wrong[""]
        if it["type"] == "choice":  # 시험 뒤에 보기를 줄였으면 없어진 보기를 고른 답이 남아 있다.
            wrong = Counter({g: n for g, n in wrong.items() if _fits(it, g)})
        top = [(it["choices"][int(g)] if it["type"] == "choice" else g[:30], n) for g, n in wrong.most_common(2)]
        if top:
            out[it["id"]] = ", ".join(f"'{text}' {n}명" for text, n in top)
    return out


# ── 저장 ────────────────────────────────────────────────

def people(con, room: str, renew: bool = False) -> list[dict]:
    """반 학생들의 개인 코드. 명단에 새로 생긴 학생에게만 코드를 만들어 이미 나누어 준 코드는 바뀌지 않는다."""
    row = con.execute("SELECT students FROM roster WHERE name=?", (room,)).fetchone()
    names = list(dict.fromkeys(json.loads(row["students"]))) if row else []
    if renew:
        con.execute("DELETE FROM person WHERE room=?", (room,))
    have = {r["name"]: r["code"] for r in con.execute("SELECT * FROM person WHERE room=?", (room,))}
    con.executemany("DELETE FROM person WHERE room=? AND name=?", [(room, n) for n in have if n not in names])
    for name in names:
        while name not in have:
            code = "".join(secrets.choice(LETTERS) for _ in range(6))
            if con.execute("INSERT OR IGNORE INTO person(code, room, name) VALUES(?,?,?)", (code, room, name)).rowcount:
                have[name] = code
    return [{"name": n, "code": have[n]} for n in names]


def _labels(con, set_id: int, room: str) -> dict[str, dict[str, str]]:
    """반마다 채점표에 적을 이름. 같은 시험지를 여러 반이 보면 다른 반의 같은 이름과 섞이지 않게 반 이름을 붙인다."""
    old = con.execute("SELECT room, names FROM exam WHERE set_id=?", (set_id,)).fetchone()
    names = json.loads(old["names"] or "{}") if old else {}
    if old and old["room"] not in names:
        names[old["room"]] = {p["name"]: p["name"] for p in people(con, old["room"])}
    taken = {label for r, who in names.items() if r != room for label in who.values()}
    taken |= {e["name"] for e in entries(con, set_id) if e["room"] != room}
    mine = names.setdefault(room, {})
    for p in people(con, room):
        mine.setdefault(p["name"], f"{p['name']} ({room})" if p["name"] in taken else p["name"])
    return names


def _label(exam, person) -> str:
    return json.loads(exam["names"] or "{}").get(person["room"], {}).get(person["name"], person["name"])


def expected(con, exam) -> list[str]:
    """이 시험을 볼 반 학생들의 채점표 이름."""
    return [_label(exam, {**p, "room": exam["room"]}) for p in people(con, exam["room"])]


def _entry(row) -> dict:
    return {**dict(row), "answers": json.loads(row["answers"])}


def entries(con, set_id: int) -> list[dict]:
    return [_entry(r) for r in con.execute("SELECT * FROM entry WHERE set_id=? ORDER BY id", (set_id,))]


def deadline(exam) -> datetime | None:
    """시험이 끝나는 때. 모든 학생이 같다. 시작하지 않았거나 시간 제한이 없으면 None."""
    return datetime.fromisoformat(exam["begun"]) + timedelta(minutes=exam["minutes"]) if exam["begun"] and exam["minutes"] else None


def _left(exam) -> int | None:
    end = deadline(exam)
    return max(0, int((end - datetime.now()).total_seconds())) if end else None


def _submit(con, entry: dict) -> None:
    ids = [str(it["id"]) for it in db.items(con, entry["set_id"])]
    answers = {i: entry["answers"].get(i, "") for i in ids}  # 비워 둔 문항은 틀린 것으로 센다.
    con.execute("UPDATE entry SET answers=?, submitted=? WHERE id=? AND submitted=''", (db.dumps(answers), db.now(), entry["id"]))


def collect(con, set_id: int) -> None:
    """시간이 다 되면 풀던 답안을 걷고 시험을 끝낸다."""
    exam = con.execute("SELECT * FROM exam WHERE set_id=? AND open=1", (set_id,)).fetchone()
    end = deadline(exam) if exam else None
    if end and datetime.now() > end + timedelta(seconds=GRACE):
        close_exam(con, set_id)


def open_exam(con, set_id: int, room: str, minutes: int, show: bool) -> None:
    old = con.execute("SELECT code FROM exam WHERE set_id=?", (set_id,)).fetchone()
    code = old["code"] if old else ""
    while not code:
        code = f"{secrets.randbelow(900000) + 100000}"
        if con.execute("SELECT 1 FROM exam WHERE code=?", (code,)).fetchone():
            code = ""
    names = _labels(con, set_id, room)
    con.execute("INSERT INTO exam(set_id, code, open, minutes, show, room, created, names) VALUES(?,?,1,?,?,?,?,?) "
                "ON CONFLICT(set_id) DO UPDATE SET begun=CASE WHEN open=1 THEN begun ELSE '' END, "
                "open=1, minutes=excluded.minutes, show=excluded.show, room=excluded.room, names=excluded.names",
                (set_id, code, minutes, int(show), room, db.now(), db.dumps(names)))
    # 결시한 학생도 채점표에서 보이도록 반 학생을 모두 넣는다.
    result = db.full_set(con, set_id)["result"]
    have = {s["name"] for s in result["students"]}
    result["students"] = (result["students"] + [{"name": n, "marks": {}} for n in names[room].values() if n not in have])[:200]
    con.execute("INSERT INTO result(set_id, data) VALUES(?,?) ON CONFLICT(set_id) DO UPDATE SET data=excluded.data", (set_id, db.dumps(result)))


def begin(con, set_id: int) -> None:
    con.execute("UPDATE exam SET begun=? WHERE set_id=? AND open=1 AND begun=''", (db.now(), set_id))


def more_time(con, set_id: int, minutes: int) -> bool:
    return con.execute("UPDATE exam SET minutes=minutes+? WHERE set_id=? AND open=1 AND minutes>0", (minutes, set_id)).rowcount > 0


def close_exam(con, set_id: int) -> None:
    exam = con.execute("SELECT * FROM exam WHERE set_id=? AND open=1", (set_id,)).fetchone()
    if not exam:
        return
    for e in entries(con, set_id):
        if not e["submitted"]:
            if exam["begun"]:
                _submit(con, e)
            else:  # 시작하지 않은 시험은 준비만 한 학생을 틀린 것으로 채점하지 않는다.
                con.execute("DELETE FROM entry WHERE id=?", (e["id"],))
    con.execute("UPDATE exam SET open=0 WHERE set_id=?", (set_id,))


def forget(con, set_id: int, name: str) -> None:
    """학생의 답안과 채점을 지워 다시 볼 수 있게 한다. 명단에는 남긴다."""
    con.execute("DELETE FROM entry WHERE set_id=? AND name=?", (set_id, name))
    _change_marks(con, set_id, lambda s: s["marks"].clear() if s["name"] == name else None)


def _change_marks(con, set_id: int, change) -> None:
    row = con.execute("SELECT data FROM result WHERE set_id=?", (set_id,)).fetchone()
    if row:
        data = json.loads(row["data"])
        for student in data["students"]:
            change(student)
        con.execute("UPDATE result SET data=? WHERE set_id=?", (db.dumps(data), set_id))


def drop_item(con, set_id: int, item_id: int) -> None:
    """문항이 다른 문항으로 바뀌면 예전 답과 채점은 맞지 않는다."""
    _change_marks(con, set_id, lambda s: s["marks"].pop(str(item_id), None))
    for e in entries(con, set_id):
        if e["answers"].pop(str(item_id), None) is not None:
            con.execute("UPDATE entry SET answers=? WHERE id=?", (db.dumps(e["answers"]), e["id"]))


def regrade(con, set_id: int, item: dict, old: dict) -> None:
    """정답을 바로잡으면 컴퓨터로 본 학생의 그 문항을 다시 채점한다.

    예전 정답과 같아 저절로 맞다고 했던 답이 새 정답과 다르면, 교사가 다시 정하도록 채점하지 않은 것으로 되돌린다.
    """
    given = {e["name"]: e["answers"].get(str(item["id"])) for e in entries(con, set_id) if e["submitted"]}

    def change(student):
        answer = given.get(student["name"])
        if grade(item, answer) is not None or grade(old, answer) == 1:
            student["marks"].pop(str(item["id"]), None)
    _change_marks(con, set_id, change)


# ── 학생 서버 ───────────────────────────────────────────

student_app = FastAPI(title="채움 시험", docs_url=None, redoc_url=None, openapi_url=None)
_tries: dict[str, deque] = defaultdict(deque)


@student_app.middleware("http")
async def _headers(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


class Enter(BaseModel):
    code: str = Field(max_length=12)
    me: str = Field(max_length=20)
    start: bool = False  # 거짓이면 누구의 무슨 시험인지만 알려 준다. 참이면 준비 화면이나 시험으로 들어간다.


class Answers(BaseModel):
    answers: dict[Annotated[str, Field(max_length=12)], Text] = Field(max_length=60)


def _allow(who: str) -> deque:
    """코드를 마구 넣어 보는 것을 막는다."""
    tries, now = _tries[who], time.monotonic()
    while tries and now - tries[0] > 60:
        tries.popleft()
    if len(tries) >= 20:
        raise HTTPException(429, "잘못된 코드를 여러 번 넣었습니다. 1분 뒤에 다시 해 주세요.")
    return tries


@student_app.post("/api/enter")
def enter(body: Enter, request: Request, response: Response):
    tries = _allow(request.client.host if request.client else "")

    def refuse(text: str):
        tries.append(time.monotonic())
        raise HTTPException(404, text)
    with db.connect() as con:
        con.execute("BEGIN IMMEDIATE")
        code = re.sub(r"\D", "", body.code)
        found = con.execute("SELECT set_id FROM exam WHERE code=?", (code,)).fetchone()
        if not found:
            refuse("시험 코드가 맞지 않습니다.")
        collect(con, found["set_id"])
        exam = con.execute("SELECT * FROM exam WHERE code=?", (code,)).fetchone()
        person = con.execute("SELECT * FROM person WHERE code=?", (re.sub(r"[\s-]", "", body.me).upper(),)).fetchone()
        if not person:
            refuse("개인 코드가 맞지 않습니다.")
        name = _label(exam, person)
        entry = con.execute("SELECT * FROM entry WHERE set_id=? AND name=?", (exam["set_id"], name)).fetchone()
        if entry and entry["room"] != person["room"] or not entry and person["room"] != exam["room"]:
            refuse("이 시험을 보는 반이 아닙니다. 선생님께 말씀해 주세요.")
        if not entry and not exam["open"]:
            refuse("끝난 시험입니다.")
        if not body.start:
            qset = con.execute("SELECT * FROM qset WHERE id=?", (exam["set_id"],)).fetchone()
            lesson = db.lesson(con, qset["lesson_id"])
            return {"name": person["name"], "room": person["room"], "title": qset["title"], "minutes": exam["minutes"],
                    "lesson": " ".join(filter(None, [lesson["subject"], lesson["title"]])), "count": len(db.items(con, exam["set_id"])),
                    "going": bool(entry and exam["begun"]), "begun": bool(exam["begun"]), "submitted": bool(entry and entry["submitted"])}
        # 기기를 바꾸어 다시 들어오면 이어서 풀고, 먼저 쓰던 기기에서는 나가게 한다.
        token = secrets.token_urlsafe(24)
        if entry:
            con.execute("UPDATE entry SET token=? WHERE id=?", (token, entry["id"]))
        else:
            con.execute("INSERT INTO entry(set_id, room, name, token, started) VALUES(?,?,?,?,?)",
                        (exam["set_id"], person["room"], name, token, db.now()))
    # 새로고침하거나 브라우저를 닫아도 이어서 풀 수 있다.
    response.set_cookie("chaeum_seat", token, max_age=60 * 60 * 24 * 7, httponly=True, samesite="strict")
    return {"ok": True}


def _seat(con, token: str | None):
    row = con.execute("SELECT * FROM entry WHERE token=?", (token or "",)).fetchone()
    if not row:
        raise HTTPException(401, "다른 기기에서 들어왔거나 처음부터 다시 보게 된 시험입니다. 코드를 다시 넣어 주세요.")
    collect(con, row["set_id"])
    entry = _entry(con.execute("SELECT * FROM entry WHERE id=?", (row["id"],)).fetchone())
    return entry, con.execute("SELECT * FROM exam WHERE set_id=?", (row["set_id"],)).fetchone()


@student_app.get("/api/exam")
def paper(chaeum_seat: str | None = Cookie(None)):
    with db.connect() as con:
        entry, exam = _seat(con, chaeum_seat)
        qset = db.full_set(con, entry["set_id"])
        lesson = db.lesson(con, qset["lesson_id"])
    out = {"title": qset["title"], "lesson": " ".join(filter(None, [lesson["subject"], lesson["title"]])), "name": entry["name"],
           "submitted": bool(entry["submitted"]), "open": bool(exam["open"]), "items": []}
    if not entry["submitted"] and not exam["begun"]:  # 시작하기 전에는 문항을 보내지 않는다.
        return {**out, "waiting": True, "room": entry["room"], "count": len(qset["items"]), "minutes": exam["minutes"]}
    shown = {"id", "type", "form", "question", "choices", "points", "pointed"}
    if not entry["submitted"]:
        out["left"] = _left(exam)
        out["answers"] = entry["answers"]
    elif exam["open"] or not exam["show"]:
        return out  # 다른 학생이 아직 풀고 있을 수 있어 끝나기 전에는 정답을 보내지 않는다.
    else:
        shown |= {"answer", "explanation"}
        out["answers"] = entry["answers"]
        out["marks"] = next((s["marks"] for s in qset["result"]["students"] if s["name"] == entry["name"]), {})
    out["items"] = [{k: it[k] for k in shown if k in it} for it in qset["items"]]
    return out


def _write(token: str | None, answers: dict[str, str], submit: bool) -> dict:
    with db.connect() as con:
        con.execute("BEGIN IMMEDIATE")  # 자동 저장과 제출이 겹쳐도 차례로 처리한다.
        entry, exam = _seat(con, token)
        if entry["submitted"]:
            return {"submitted": True}
        if not exam["begun"]:
            raise HTTPException(409, "아직 시작하지 않은 시험입니다.")
        items = {str(it["id"]): it for it in db.items(con, entry["set_id"])}
        entry["answers"] = {k: v for k, v in answers.items() if k in items and _fits(items[k], v)}
        con.execute("UPDATE entry SET answers=? WHERE id=?", (db.dumps(entry["answers"]), entry["id"]))
        if submit:
            _submit(con, entry)
    return {"submitted": submit, "left": _left(exam)}


@student_app.put("/api/answers")
def save_answers(body: Answers, chaeum_seat: str | None = Cookie(None)):
    return _write(chaeum_seat, body.answers, False)


@student_app.post("/api/submit")
def submit(body: Answers, chaeum_seat: str | None = Cookie(None)):
    return _write(chaeum_seat, body.answers, True)


# 학생에게는 아래 파일만 보낸다. web 폴더를 통째로 열지 않는다.
@student_app.get("/")
def _home():
    return FileResponse(config.WEB_DIR / "exam.html")


@student_app.get("/common.js")
def _common():
    return FileResponse(config.WEB_DIR / "common.js")


@student_app.get("/icon.svg")
def _icon():
    return FileResponse(config.WEB_DIR / "icon.svg")


# ── 서버 켜기 ───────────────────────────────────────────

class ServeError(Exception):
    pass


_lock, _port = threading.Lock(), 0


def serve() -> int:
    """학생 서버를 켜고 포트를 돌려준다. 이미 켜져 있으면 그대로 쓴다."""
    global _port
    with _lock:
        if _port:
            return _port
        for port in range(config.EXAM_PORT, config.EXAM_PORT + 10):
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # 윈도우에서 다른 프로그램과 포트를 나누어 쓰지 않게 한다.
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                sock.bind((config.EXAM_HOST, port))
                break
            except OSError:
                sock.close()
        else:
            raise ServeError(f"학생 화면을 열 포트({config.EXAM_PORT}~{port})를 모두 다른 프로그램이 쓰고 있습니다.")
        server = uvicorn.Server(uvicorn.Config(student_app, log_level="warning"))
        threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True).start()
        for _ in range(100):
            if server.started:
                _port = port
                return port
            time.sleep(0.05)
        raise ServeError("학생 화면을 열지 못했습니다. 채움을 다시 켜 주세요.")


def address() -> str:
    """학생이 주소창에 넣을 주소."""
    if not _port:
        return ""
    host = config.EXAM_HOST
    if host == "0.0.0.0":
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            try:
                s.connect(("192.0.2.1", 9))  # 실제로 보내는 것은 없고, 밖으로 나갈 때 쓰는 내 주소만 알아낸다.
                host = s.getsockname()[0]
            except OSError:
                host = socket.gethostbyname(socket.gethostname())
    return f"http://{host}:{_port}"


def resume() -> None:
    """채움을 껐다 켰을 때 열어 둔 시험이나 학생이 결과를 볼 시험이 있으면 학생 서버도 다시 켠다."""
    with db.connect() as con:
        waiting = con.execute("SELECT 1 FROM exam WHERE open=1 OR show=1").fetchone()
    if waiting:
        try:
            serve()
        except ServeError as exc:
            print(exc)
