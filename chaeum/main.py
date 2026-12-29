"""웹 서버와 API."""
import json
import re
import threading
import traceback
from contextlib import asynccontextmanager
from pathlib import PurePath
from typing import Annotated, Literal
from urllib.parse import quote, urlencode, urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, db, exam, generate, leak, llm, pdf, points, report, roster
from .extract import ExtractError, extract
from .retrieval import Index

Level = Literal["하", "중", "상"]


@asynccontextmanager
async def lifespan(_app):
    db.init()
    exam.resume()
    yield


app = FastAPI(title="채움", lifespan=lifespan)


@app.middleware("http")
async def no_stale_files(request, call_next):
    """프로그램을 고친 뒤에도 브라우저가 옛 화면을 쓰지 않도록 매번 바뀌었는지 묻게 한다."""
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.middleware("http")
async def only_here(request, call_next):
    """다른 웹사이트가 이 컴퓨터의 채움에 몰래 요청하지 못하게 한다. 교사 화면은 이 컴퓨터에서만 연다."""
    here = ("localhost", "127.0.0.1")
    origin = request.headers.get("origin")
    if request.url.hostname not in here or origin and urlsplit(origin).hostname not in here:
        return JSONResponse({"detail": "이 컴퓨터에서 localhost 주소로 열어 주세요."}, status_code=403)
    return await call_next(request)


@app.exception_handler(llm.LLMError)
def llm_error(_request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=502)


def _need(value, what: str):
    if not value:
        raise HTTPException(404, f"{what}을(를) 찾을 수 없습니다.")
    return value


def _objectives(values: list[str]) -> list[str]:
    return list(dict.fromkeys(v.strip()[:200] for v in values if v.strip()))[:10]


@app.get("/api/status")
def status():
    return llm.status()


@app.post("/api/wake")
def wake():
    llm.wake()
    return llm.status()


class ModelPick(BaseModel):
    model: str


@app.put("/api/model")
def pick_model(body: ModelPick):
    llm.pick_model(body.model)
    return llm.status()


class Settings(BaseModel):
    school: str = Field("", max_length=40)
    high: int = Field(80, ge=1, le=100)
    mid: int = Field(50, ge=0, le=99)


@app.get("/api/settings")
def get_settings():
    with db.connect() as con:
        return db.settings(con)


@app.put("/api/settings")
def save_settings(body: Settings):
    if body.mid >= body.high:
        raise HTTPException(422, "'상' 기준은 '중' 기준보다 높아야 합니다.")
    with db.connect() as con:
        con.executemany("INSERT INTO setting(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        [(k, db.dumps(v.strip() if isinstance(v, str) else v)) for k, v in body.model_dump().items()])
        return db.settings(con)


# ── 수업 ────────────────────────────────────────────────

@app.get("/api/lessons")
def lessons():
    with db.connect() as con:
        return [dict(r) for r in con.execute(
            "SELECT id, title, subject, grade, unit, created FROM lesson ORDER BY id DESC")]


@app.post("/api/lessons")
def create_lesson(files: list[UploadFile] = File(...), title: str = Form(""), subject: str = Form(""),
                  grade: str = Form(""), unit: str = Form(""), objectives: str = Form("")):
    pages, notices = [], []
    for file in files:
        data = file.file.read(config.MAX_FILE_MB * 1024 * 1024 + 1)
        name = PurePath(file.filename or "자료").name
        if len(data) > config.MAX_FILE_MB * 1024 * 1024:
            raise HTTPException(413, f"{name} 파일이 {config.MAX_FILE_MB}MB를 넘습니다.")
        try:
            found, notice = extract(name, data)
        except ExtractError as exc:
            raise HTTPException(422, str(exc)) from exc
        pages += found
        notices += [notice] if notice else []
    title = title.strip()[:100] or PurePath(pages[0]["file"]).stem[:100]
    with db.connect() as con:
        lesson_id = con.execute(
            "INSERT INTO lesson(title, subject, grade, unit, objectives, created, notice) VALUES(?,?,?,?,?,?,?)",
            (title, subject.strip()[:40], grade.strip()[:40], unit.strip()[:40],
             db.dumps(_objectives(objectives.splitlines())), db.now(), "\n".join(notices))).lastrowid
        con.executemany("INSERT INTO page(lesson_id, file, no, unit, text) VALUES(?,?,?,?,?)",
                        [(lesson_id, p["file"], p["no"], p["unit"], p["text"]) for p in pages])
    return {"id": lesson_id}


@app.get("/api/lessons/{lesson_id}")
def get_lesson(lesson_id: int):
    with db.connect() as con:
        lesson = _need(db.lesson(con, lesson_id), "수업")
        lesson["pages"] = db.pages(con, lesson_id)
        lesson["sets"] = [dict(r) for r in con.execute(
            "SELECT s.*, (SELECT COUNT(*) FROM item WHERE set_id=s.id) AS count "
            "FROM qset s WHERE lesson_id=? ORDER BY id DESC", (lesson_id,))]
        return lesson


class LessonEdit(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=100)
    grade: str | None = Field(None, max_length=40)
    subject: str | None = Field(None, max_length=40)
    unit: str | None = Field(None, max_length=40)
    objectives: list[str] | None = None


@app.patch("/api/lessons/{lesson_id}")
def edit_lesson(lesson_id: int, body: LessonEdit):
    with db.connect() as con:
        _need(db.lesson(con, lesson_id), "수업")
        for column in ("title", "grade", "subject", "unit"):
            value = getattr(body, column)
            if value is not None and (value.strip() or column != "title"):
                con.execute(f"UPDATE lesson SET {column}=? WHERE id=?", (value.strip(), lesson_id))
        if body.objectives is not None:
            con.execute("UPDATE lesson SET objectives=? WHERE id=?",
                        (db.dumps(_objectives(body.objectives)), lesson_id))
        return db.lesson(con, lesson_id)


@app.delete("/api/lessons/{lesson_id}")
def delete_lesson(lesson_id: int):
    with db.connect() as con:
        con.execute("DELETE FROM lesson WHERE id=?", (lesson_id,))
    return {"ok": True}


@app.post("/api/lessons/{lesson_id}/analyze")
def analyze(lesson_id: int):
    with db.connect() as con:
        lesson = _need(db.lesson(con, lesson_id), "수업")
        pages = db.pages(con, lesson_id)
    out = generate.analyze(lesson, pages)
    with db.connect() as con:
        if out["title"] and lesson["title"] == PurePath(pages[0]["file"]).stem[:100]:  # 제목을 비워 두어 파일 이름이 들어간 수업
            con.execute("UPDATE lesson SET title=? WHERE id=? AND title=?", (out["title"], lesson_id, lesson["title"]))
        # 교사가 직접 적은 목표가 있으면 그대로 두고, 제안만 돌려준다.
        current = _need(db.lesson(con, lesson_id), "수업")["objectives"]
        con.execute("UPDATE lesson SET concepts=?, objectives=? WHERE id=?",
                    (db.dumps(out["concepts"]), db.dumps(current or out["objectives"]), lesson_id))
    return {**out, "kept": bool(current)}


# ── 평가지 ──────────────────────────────────────────────

class Counts(BaseModel):
    choice: int = Field(0, ge=0, le=20)
    ox: int = Field(0, ge=0, le=20)
    short: int = Field(0, ge=0, le=20)
    essay: int = Field(0, ge=0, le=10)


class SetRequest(BaseModel):
    counts: Counts
    mix: dict[Level, int]
    title: str = Field("", max_length=100)
    variety: bool = False  # 객관식에 부정형과 합답형을 섞는다.
    scope: tuple[int, int] | None = None  # 출제 범위. 첫 쪽과 끝 쪽의 id


def check_leaks(set_id: int, quiet: bool = False) -> None:
    """다른 문항의 정답을 알려 주는 문항을 찾아 적어 둔다. 새로 생기거나 바뀐 문항만 본다."""
    with db.connect() as con:
        row = con.execute("SELECT leaks FROM qset WHERE id=?", (set_id,)).fetchone()
        items = db.items(con, set_id)
    known = set(json.loads(row["leaks"])["seen"]) if row and row["leaks"] else set()
    try:
        found = leak.check(items, known)
    except (llm.LLMError, KeyError, TypeError, AttributeError):
        if quiet:  # 문항은 이미 만들었다. 화면에 검사하지 않았다고 나오고, 교사가 다시 검사할 수 있다.
            return
        raise
    with db.connect() as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT leaks FROM qset WHERE id=?", (set_id,)).fetchone()
        if not row:
            return
        saved = json.loads(row["leaks"]) if row["leaks"] else {"seen": [], "found": []}
        old = {(f["giver"], f["target"]) for f in saved["found"]}
        saved["found"] += [f for f in found if (f["giver"], f["target"]) not in old]
        saved["seen"] = sorted({*saved["seen"], *(leak.stamp(it) for it in items)})
        con.execute("UPDATE qset SET leaks=? WHERE id=?", (db.dumps(saved), set_id))


def _run(set_id: int, lesson: dict, pages: list[dict], slots: list[dict]) -> None:
    failed, message, status = 0, "", "done"
    try:
        index, previous = Index(pages), []
        for pos, slot in enumerate(slots):
            with db.connect() as con:
                row = con.execute("SELECT status FROM qset WHERE id=?", (set_id,)).fetchone()
            if not row or row["status"] != "running":
                return  # 삭제되었거나 교사가 멈췄다.
            try:
                item = generate.make_item(index, lesson, slot, previous)
            except llm.LLMError as exc:
                failed, message = failed + 1, str(exc)
                if failed >= 2 and not previous:
                    raise
                item = None
            except (KeyError, TypeError, ValueError, AttributeError):
                # 모델이 형식에 맞지 않는 답을 준 문항만 건너뛴다. 나머지는 계속 만든다.
                failed, item = failed + 1, None
            with db.connect() as con:
                if not con.execute("SELECT 1 FROM qset WHERE id=?", (set_id,)).fetchone():
                    return
                if item:
                    previous.append(item)
                    con.execute("INSERT INTO item(set_id, pos, data) VALUES(?,?,?)", (set_id, pos, db.dumps(item)))
                con.execute("UPDATE qset SET done=done+1 WHERE id=?", (set_id,))
        message = f"{failed}개 문항은 만들지 못했습니다." if failed else ""
        if previous:
            check_leaks(set_id, quiet=True)
        else:
            status, message = "failed", "모델의 답이 형식에 맞지 않아 문항을 만들지 못했습니다. 다시 시도하거나 생성 방식을 바꿔 주세요."
    except llm.LLMError as exc:
        status, message = "failed", str(exc)
    except Exception:  # 배경 작업의 오류가 '생성 중'으로 남지 않게 한다. 자세한 내용은 검은 창에 남긴다.
        traceback.print_exc()
        status, message = "failed", "문항을 만드는 중 오류가 났습니다. 다시 시도해 주세요."
    with db.connect() as con:
        con.execute("UPDATE qset SET status=?, message=? WHERE id=? AND status='running'", (status, message, set_id))


@app.post("/api/lessons/{lesson_id}/sets")
def create_set(lesson_id: int, body: SetRequest):
    counts = body.counts.model_dump()
    total = sum(counts.values())
    if not 1 <= total <= 30:
        raise HTTPException(422, "문항은 1개에서 30개까지 만들 수 있습니다.")
    if min(body.mix.values(), default=0) < 0 or sum(body.mix.values()) <= 0:
        raise HTTPException(422, "난이도 비율을 하나 이상 정해 주세요.")
    ready = llm.status()
    if not ready["ready"]:
        raise HTTPException(503, ready["message"])
    with db.connect() as con:
        lesson = _need(db.lesson(con, lesson_id), "수업")
        if not lesson["objectives"]:
            raise HTTPException(422, "학습목표를 하나 이상 적어 주세요.")
        pages, scope = db.pages(con, lesson_id), ""
        if body.scope:
            scope = db.dumps(body.scope)
            pages = [p for p in pages if body.scope[0] <= p["id"] <= body.scope[1]]
            if not pages:
                raise HTTPException(422, "출제 범위의 시작이 끝보다 뒤에 있습니다.")
        number = con.execute("SELECT COUNT(*) FROM qset WHERE lesson_id=?", (lesson_id,)).fetchone()[0] + 1
        set_id = con.execute(
            "INSERT INTO qset(lesson_id, title, status, total, created, scope) VALUES(?,?,?,?,?,?)",
            (lesson_id, body.title.strip() or f"형성평가 {number}", "running", total, db.now(), scope)).lastrowid
    slots = generate.make_slots(lesson["objectives"], counts, body.mix, body.variety)
    threading.Thread(target=_run, args=(set_id, lesson, pages, slots), daemon=True).start()
    return {"id": set_id}


@app.get("/api/sets/{set_id}")
def get_set(set_id: int):
    with db.connect() as con:
        exam.collect(con, set_id)
        out = _need(db.full_set(con, set_id), "평가지")
        lesson = db.lesson(con, out["lesson_id"])
        if out["exam"]:
            out["exam"]["address"] = exam.address()
        out["school"] = db.settings(con)["school"]
        out["lesson"] = {k: lesson[k] for k in ("id", "title", "subject", "grade", "unit")}
        return out


class SetEdit(BaseModel):
    title: str = Field(min_length=1, max_length=100)


@app.patch("/api/sets/{set_id}")
def rename_set(set_id: int, body: SetEdit):
    if not body.title.strip():
        raise HTTPException(422, "제목을 적어 주세요.")
    with db.connect() as con:
        con.execute("UPDATE qset SET title=? WHERE id=?", (body.title.strip(), set_id))
    return {"ok": True}


@app.post("/api/sets/{set_id}/stop")
def stop_set(set_id: int):
    with db.connect() as con:
        con.execute("UPDATE qset SET status='stopped', message='생성을 멈췄습니다.' "
                    "WHERE id=? AND status='running'", (set_id,))
    return {"ok": True}


@app.delete("/api/sets/{set_id}")
def delete_set(set_id: int):
    with db.connect() as con:
        con.execute("DELETE FROM qset WHERE id=?", (set_id,))
    return {"ok": True}


@app.post("/api/sets/{set_id}/check")
def check_set(set_id: int):
    """시험지 전체에서 정답이 드러나는 문항을 찾는다."""
    with db.connect() as con:
        qset = _need(con.execute("SELECT status FROM qset WHERE id=?", (set_id,)).fetchone(), "평가지")
    if qset["status"] == "running":
        raise HTTPException(409, "문항을 만드는 중입니다. 끝난 뒤에 검사해 주세요.")
    check_leaks(set_id)
    with db.connect() as con:
        return _need(db.full_set(con, set_id), "평가지")["leaks"]


class Pair(BaseModel):
    giver: int
    target: int


@app.post("/api/sets/{set_id}/leaks/ok")
def accept_leak(set_id: int, body: Pair):
    """교사가 보고 그대로 두기로 한 것은 다시 알리지 않는다."""
    with db.connect() as con:
        row = _need(con.execute("SELECT leaks FROM qset WHERE id=?", (set_id,)).fetchone(), "평가지")
        stamps = {it["id"]: leak.stamp(it) for it in db.items(con, set_id)}
        if row["leaks"]:
            saved = json.loads(row["leaks"])
            saved["found"] = [f for f in saved["found"] if (f["giver"], f["target"]) != (stamps.get(body.giver), stamps.get(body.target))]
            con.execute("UPDATE qset SET leaks=? WHERE id=?", (db.dumps(saved), set_id))
    return {"ok": True}


class Points(BaseModel):
    points: dict[int, Annotated[int, Field(ge=1, le=100)]] = Field(max_length=40)


@app.put("/api/sets/{set_id}/points")
def set_points(set_id: int, body: Points):
    with db.connect() as con:
        _not_in_exam(con, set_id)
        rows = {r["id"]: json.loads(r["data"]) for r in con.execute("SELECT id, data FROM item WHERE set_id=?", (set_id,))}
        if set(rows) != set(body.points):
            raise HTTPException(409, "문항 목록이 바뀌었습니다. 새로고침해 주세요.")
        for i, data in rows.items():
            points.put(data, body.points[i])
            con.execute("UPDATE item SET data=? WHERE id=?", (db.dumps(data), i))
    return {"ok": True}


# ── 문항 ────────────────────────────────────────────────

class Rubric(BaseModel):
    criterion: str = Field(max_length=300)
    points: int = Field(ge=0, le=100)


class Misconception(BaseModel):
    answer: str = Field(max_length=300)
    reason: str = Field(max_length=500)


class ItemEdit(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    choices: list[str] = Field(default_factory=list, max_length=5)
    answer: int | str
    accepted: list[str] = Field(default_factory=list, max_length=10)
    explanation: str = Field("", max_length=3000)
    rubric: list[Rubric] = Field(default_factory=list, max_length=10)
    misconceptions: list[Misconception] = Field(default_factory=list, max_length=10)
    points: int | None = Field(None, ge=1, le=100)  # 비우면 배점을 바꾸지 않는다.


def _item_row(con, item_id: int):
    return _need(con.execute("SELECT * FROM item WHERE id=?", (item_id,)).fetchone(), "문항")


def _not_in_exam(con, set_id: int) -> None:
    """학생이 풀고 있는 동안에는 문항을 바꾸지 않는다."""
    if con.execute("SELECT 1 FROM exam WHERE set_id=? AND open=1", (set_id,)).fetchone():
        raise HTTPException(409, "시험을 보는 중입니다. 시험을 끝낸 뒤에 문항을 바꿔 주세요.")


def _check_item(kind: str, body: ItemEdit) -> None:
    if not body.question.strip():
        raise HTTPException(422, "문항을 적어 주세요.")
    if kind == "choice":
        if len(body.choices) < 2 or not all(c.strip() for c in body.choices):
            raise HTTPException(422, "보기를 모두 채워 주세요.")
        if not isinstance(body.answer, int) or not 0 <= body.answer < len(body.choices):
            raise HTTPException(422, "정답 보기를 골라 주세요.")
    elif kind == "ox" and body.answer not in ("O", "X"):
        raise HTTPException(422, "정답은 O 또는 X 입니다.")
    elif not str(body.answer).strip():
        raise HTTPException(422, "정답을 적어 주세요.")


def _material(con, set_id: int) -> tuple[dict, list[dict], dict]:
    """평가지가 속한 수업과 출제 범위의 쪽들."""
    qset = dict(_need(con.execute("SELECT * FROM qset WHERE id=?", (set_id,)).fetchone(), "평가지"))
    return db.lesson(con, qset["lesson_id"]), db.scoped(db.pages(con, qset["lesson_id"]), qset["scope"]), qset


def _append(con, set_id: int, data: dict) -> int:
    _need(con.execute("SELECT 1 FROM qset WHERE id=?", (set_id,)).fetchone(), "평가지")
    pos = con.execute("SELECT COALESCE(MAX(pos), -1) + 1 FROM item WHERE set_id=?", (set_id,)).fetchone()[0]
    return con.execute("INSERT INTO item(set_id, pos, data) VALUES(?,?,?)", (set_id, pos, db.dumps(data))).lastrowid


def _room(con, set_id: int) -> tuple[dict, list[dict], list[dict]]:
    _not_in_exam(con, set_id)
    lesson, pages, qset = _material(con, set_id)
    previous = db.items(con, set_id)
    if qset["status"] == "running":
        raise HTTPException(409, "문항을 만드는 중입니다. 끝난 뒤에 추가해 주세요.")
    if len(previous) >= 40:
        raise HTTPException(422, "한 평가지에는 40문항까지 넣을 수 있습니다.")
    return lesson, pages, previous


class NewItem(BaseModel):
    type: Literal["choice", "ox", "short", "essay"]
    difficulty: Level = "중"
    form: Literal["basic", "not", "combo"] = "basic"
    objective: str = Field("", max_length=200)


@app.post("/api/sets/{set_id}/items")
def add_item(set_id: int, body: NewItem):
    """AI 로 한 문항을 더 만든다."""
    with db.connect() as con:
        lesson, pages, previous = _room(con, set_id)
    objective = body.objective.strip() or next(iter(lesson["objectives"]), lesson["title"])
    item = generate.make_item(Index(pages), lesson, {**body.model_dump(), "objective": objective}, previous)
    with db.connect() as con:
        made = _append(con, set_id, item)
    check_leaks(set_id, quiet=True)
    return {"id": made}


class OwnItem(ItemEdit):
    type: Literal["choice", "ox", "short", "essay"]
    difficulty: Level = "중"
    form: Literal["basic", "not", "combo"] = "basic"
    objective: str = Field("", max_length=200)


@app.post("/api/sets/{set_id}/items/own")
def add_own_item(set_id: int, body: OwnItem):
    """교사가 직접 쓴 문항을 넣는다."""
    _check_item(body.type, body)
    with db.connect() as con:
        _room(con, set_id)
        source = {"page_id": 0, "file": "직접 작성", "no": "", "unit": "", "quote": ""}
        return {"id": _append(con, set_id, {**body.model_dump(exclude_none=True), "notes": [], "edited": True, "source": source})}


@app.put("/api/items/{item_id}")
def edit_item(item_id: int, body: ItemEdit):
    with db.connect() as con:
        row = _item_row(con, item_id)
        _not_in_exam(con, row["set_id"])
        data = json.loads(row["data"])
        _check_item(data["type"], body)
        old = dict(data)
        data.update(body.model_dump(exclude_none=True))
        if data["type"] == "essay" and data.get("points"):
            data["points"] = points.of(data)  # 서술형 배점은 채점 기준을 따라간다.
        data["notes"] = []  # 교사가 확인하고 고친 문항이다.
        data["edited"] = True
        con.execute("UPDATE item SET data=? WHERE id=?", (db.dumps(data), item_id))
        exam.regrade(con, row["set_id"], {**data, "id": item_id}, old)
    return {"ok": True}


@app.post("/api/items/{item_id}/confirm")
def confirm_item(item_id: int):
    with db.connect() as con:
        data = json.loads(_item_row(con, item_id)["data"])
        data["notes"] = []
        con.execute("UPDATE item SET data=? WHERE id=?", (db.dumps(data), item_id))
    return {"ok": True}


@app.post("/api/items/{item_id}/regenerate")
def regenerate_item(item_id: int):
    with db.connect() as con:
        row = _item_row(con, item_id)
        _not_in_exam(con, row["set_id"])
        old = json.loads(row["data"])
        lesson, pages, _ = _material(con, row["set_id"])
        previous = db.items(con, row["set_id"])
    slot = {"type": old["type"], "difficulty": old["difficulty"], "objective": old["objective"],
            "form": old.get("form", "basic"), "replaces": item_id}
    item = generate.make_item(Index(pages), lesson, slot, previous)
    with db.connect() as con:
        _item_row(con, item_id)
        _not_in_exam(con, row["set_id"])
        if old.get("points"):
            points.put(item, points.of(old))
        con.execute("UPDATE item SET data=? WHERE id=?", (db.dumps(item), item_id))
        exam.drop_item(con, row["set_id"], item_id)
    check_leaks(row["set_id"], quiet=True)
    return {"ok": True}


@app.delete("/api/items/{item_id}")
def delete_item(item_id: int):
    with db.connect() as con:
        _not_in_exam(con, _item_row(con, item_id)["set_id"])
        con.execute("DELETE FROM item WHERE id=?", (item_id,))
    return {"ok": True}


class Order(BaseModel):
    ids: list[int]


@app.put("/api/sets/{set_id}/order")
def reorder(set_id: int, body: Order):
    with db.connect() as con:
        _not_in_exam(con, set_id)
        if sorted(body.ids) != sorted(it["id"] for it in db.items(con, set_id)):
            raise HTTPException(409, "문항 목록이 바뀌었습니다. 새로고침해 주세요.")
        con.executemany("UPDATE item SET pos=? WHERE id=?", [(pos, i) for pos, i in enumerate(body.ids)])
    return {"ok": True}


# ── 결과와 보강 ─────────────────────────────────────────

class Student(BaseModel):
    name: str = Field(min_length=1, max_length=90)  # 다른 반에 같은 이름이 있으면 반 이름이 붙는다.
    marks: dict[str, Annotated[float, Field(ge=0, le=1)]] = Field(default_factory=dict)


class Cut(BaseModel):
    high: int = Field(80, ge=1, le=100)
    mid: int = Field(50, ge=0, le=99)


class Result(BaseModel):
    students: list[Student] = Field(max_length=200)
    cut: Cut = Field(default_factory=Cut)


@app.put("/api/sets/{set_id}/result")
def save_result(set_id: int, body: Result):
    if body.cut.mid >= body.cut.high:
        raise HTTPException(422, "'상' 기준은 '중' 기준보다 높아야 합니다.")
    with db.connect() as con:
        _need(con.execute("SELECT id FROM qset WHERE id=?", (set_id,)).fetchone(), "평가지")
        con.execute("INSERT INTO result(set_id, data) VALUES(?,?) "
                    "ON CONFLICT(set_id) DO UPDATE SET data=excluded.data", (set_id, db.dumps(body.model_dump())))
    return {"ok": True}


# ── 컴퓨터 시험 ─────────────────────────────────────────

class ExamOpen(BaseModel):
    room: str = Field(max_length=40)
    minutes: int = Field(0, ge=0, le=300)  # 0 이면 시간 제한이 없다.
    show: bool = True  # 시험이 끝나면 학생에게 정답과 해설을 보인다.


@app.post("/api/sets/{set_id}/exam")
def start_exam(set_id: int, body: ExamOpen):
    with db.connect() as con:
        qset = _need(con.execute("SELECT * FROM qset WHERE id=?", (set_id,)).fetchone(), "평가지")
        if qset["status"] == "running" or not db.items(con, set_id):
            raise HTTPException(409, "문항을 다 만든 뒤에 시험을 열어 주세요.")
        if not exam.people(con, body.room):
            raise HTTPException(422, "시험을 볼 반을 골라 주세요.")
    try:
        exam.serve()
    except exam.ServeError as exc:
        raise HTTPException(503, str(exc)) from exc
    with db.connect() as con:
        exam.open_exam(con, set_id, body.room, body.minutes, body.show)
    return {"ok": True}


@app.post("/api/sets/{set_id}/exam/begin")
def begin_exam(set_id: int):
    """준비 화면에서 기다리는 학생들을 한꺼번에 시험 화면으로 넘긴다."""
    with db.connect() as con:
        exam.begin(con, set_id)
    return {"ok": True}


class MoreTime(BaseModel):
    minutes: int = Field(5, ge=1, le=60)


@app.post("/api/sets/{set_id}/exam/more")
def more_time(set_id: int, body: MoreTime):
    with db.connect() as con:
        if not exam.more_time(con, set_id, body.minutes):
            raise HTTPException(409, "이미 끝났거나 시간 제한이 없는 시험입니다.")
    return {"ok": True}


@app.post("/api/sets/{set_id}/exam/close")
def end_exam(set_id: int):
    with db.connect() as con:
        exam.close_exam(con, set_id)
    return {"ok": True}


@app.delete("/api/sets/{set_id}/exam/entry")
def reset_entry(set_id: int, name: str):
    with db.connect() as con:
        exam.forget(con, set_id, name)
    return {"ok": True}


class Roster(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    students: list[Annotated[str, Field(min_length=1, max_length=40)]] = Field(min_length=1, max_length=200)


@app.post("/api/rosters/read")
def read_roster(file: UploadFile = File(...)):
    """출석부에서 명단만 뽑아 돌려준다. 교사가 확인한 뒤에 저장한다."""
    data = file.file.read(config.MAX_FILE_MB * 1024 * 1024 + 1)
    if len(data) > config.MAX_FILE_MB * 1024 * 1024:
        raise HTTPException(413, f"파일이 {config.MAX_FILE_MB}MB를 넘습니다.")
    name = PurePath(file.filename or "출석부").name
    try:
        return {"name": PurePath(name).stem[:40], "students": roster.read(name, data)}
    except ExtractError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/rosters")
def rosters():
    with db.connect() as con:
        return [{"name": r["name"], "students": json.loads(r["students"])}
                for r in con.execute("SELECT * FROM roster ORDER BY name")]


@app.put("/api/rosters")
def save_roster(body: Roster):
    with db.connect() as con:
        con.execute("INSERT INTO roster(name, students) VALUES(?,?) "
                    "ON CONFLICT(name) DO UPDATE SET students=excluded.students", (body.name.strip(), db.dumps(body.students)))
    return {"ok": True}


@app.get("/api/rosters/codes")
def roster_codes(name: str):
    with db.connect() as con:
        return {"room": name, "school": db.settings(con)["school"], "people": _need(exam.people(con, name), "반 명단")}


def _room_free(con, name: str) -> None:
    if con.execute("SELECT 1 FROM exam WHERE room=? AND open=1", (name,)).fetchone():
        raise HTTPException(409, f"'{name}' 학생들이 시험을 보는 중입니다. 시험을 끝낸 뒤에 다시 해 주세요.")


@app.post("/api/rosters/codes")
def renew_codes(name: str):
    """개인 코드가 새어 나갔을 때 반 전체의 코드를 새로 만든다."""
    with db.connect() as con:
        _room_free(con, name)
        _need(exam.people(con, name, renew=True), "반 명단")
    return {"ok": True}


@app.get("/api/rosters/codes.pdf")
def download_codes(request: Request, name: str):
    with db.connect() as con:
        _need(exam.people(con, name), "반 명단")
    try:
        data = pdf.render(f"http://127.0.0.1:{request.scope['server'][1]}/print?{urlencode({'view': 'codes', 'room': name})}")
    except pdf.PdfError as exc:
        raise HTTPException(503, str(exc)) from exc
    return Response(data, media_type="application/pdf", headers=_attachment(f"{name} 개인 코드", ".pdf"))


@app.delete("/api/rosters")
def delete_roster(name: str):
    with db.connect() as con:
        _room_free(con, name)
        con.execute("DELETE FROM roster WHERE name=?", (name,))
    return {"ok": True}


@app.post("/api/sets/{set_id}/plans/{level}")
def create_plan(set_id: int, level: Level):
    with db.connect() as con:
        qset = _need(db.full_set(con, set_id), "평가지")
        lesson, pages, _ = _material(con, set_id)
    if not qset["items"]:
        raise HTTPException(422, "문항이 있어야 지도안을 만들 수 있습니다.")
    plan = generate.make_plan(Index(pages), lesson, qset["items"], level, qset["result"],
                              exam.common_wrong(qset))
    with db.connect() as con:
        _need(con.execute("SELECT id FROM qset WHERE id=?", (set_id,)).fetchone(), "평가지")
        con.execute("INSERT INTO plan(set_id, level, data) VALUES(?,?,?) "
                    "ON CONFLICT(set_id, level) DO UPDATE SET data=excluded.data", (set_id, level, db.dumps(plan)))
    return plan


def _attachment(name: str, ext: str) -> dict:
    name = re.sub(r'[\\/:*?"<>|\s]+', " ", name).strip() + ext
    return {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"}


@app.get("/api/sets/{set_id}/result.xlsx")
def download_result(set_id: int):
    with db.connect() as con:
        qset = _need(db.full_set(con, set_id), "평가지")
        lesson = db.lesson(con, qset["lesson_id"])
    if not qset["items"] or not qset["result"]["students"]:
        raise HTTPException(422, "학생 명단을 먼저 넣어 주세요.")
    return Response(report.workbook(qset), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers=_attachment(f"{lesson['title']} {qset['title']} 결과", ".xlsx"))


PDF_NAMES = {"student": "시험지", "teacher": "정답과 해설", "plan": "보강 지도안", "tasks": "보강과제"}


@app.get("/api/sets/{set_id}/pdf")
def download_pdf(request: Request, set_id: int, view: Literal["student", "teacher", "plan", "tasks"], level: Level | None = None):
    with db.connect() as con:
        qset = _need(db.full_set(con, set_id), "평가지")
        lesson = db.lesson(con, qset["lesson_id"])
    by_level = view in ("plan", "tasks")
    if not qset["items"] or by_level and level not in qset["plans"]:
        raise HTTPException(422, "내려받을 내용이 없습니다. 먼저 만들어 주세요.")
    query = urlencode({"set": set_id, "view": view, **({"level": level} if by_level else {})})
    try:
        data = pdf.render(f"http://127.0.0.1:{request.scope['server'][1]}/print?{query}")
    except pdf.PdfError as exc:
        raise HTTPException(503, str(exc)) from exc
    name = f"{lesson['title']} {qset['title']} {PDF_NAMES[view]}" + (f" 성취도 {level}" if by_level else "")
    return Response(data, media_type="application/pdf", headers=_attachment(name, ".pdf"))


@app.get("/")
def home():
    return FileResponse(config.WEB_DIR / "index.html")


@app.get("/print")
def print_page():
    return FileResponse(config.WEB_DIR / "print.html")


app.mount("/", StaticFiles(directory=config.WEB_DIR), name="web")
