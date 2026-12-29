"""SQLite 저장소. 구조가 자주 바뀌는 내용은 JSON 칸에 담는다."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime

from . import config, points

SCHEMA = """
CREATE TABLE IF NOT EXISTS lesson(
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, subject TEXT NOT NULL DEFAULT '',
  grade TEXT NOT NULL DEFAULT '', objectives TEXT NOT NULL DEFAULT '[]',
  concepts TEXT NOT NULL DEFAULT '[]', created TEXT NOT NULL, notice TEXT NOT NULL DEFAULT '', unit TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS page(
  id INTEGER PRIMARY KEY AUTOINCREMENT, lesson_id INTEGER NOT NULL REFERENCES lesson(id) ON DELETE CASCADE,
  file TEXT NOT NULL, no INTEGER NOT NULL, unit TEXT NOT NULL, text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS qset(
  id INTEGER PRIMARY KEY AUTOINCREMENT, lesson_id INTEGER NOT NULL REFERENCES lesson(id) ON DELETE CASCADE,
  title TEXT NOT NULL, status TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0,
  total INTEGER NOT NULL DEFAULT 0, message TEXT NOT NULL DEFAULT '', created TEXT NOT NULL, scope TEXT NOT NULL DEFAULT '',
  leaks TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS item(
  id INTEGER PRIMARY KEY AUTOINCREMENT, set_id INTEGER NOT NULL REFERENCES qset(id) ON DELETE CASCADE,
  pos INTEGER NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS plan(
  set_id INTEGER NOT NULL REFERENCES qset(id) ON DELETE CASCADE, level TEXT NOT NULL,
  data TEXT NOT NULL, PRIMARY KEY(set_id, level));
CREATE TABLE IF NOT EXISTS result(
  set_id INTEGER PRIMARY KEY REFERENCES qset(id) ON DELETE CASCADE, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS setting(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS roster(
  name TEXT PRIMARY KEY, students TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS exam(
  set_id INTEGER PRIMARY KEY REFERENCES qset(id) ON DELETE CASCADE, code TEXT NOT NULL UNIQUE, open INTEGER NOT NULL,
  minutes INTEGER NOT NULL DEFAULT 0, show INTEGER NOT NULL DEFAULT 1, room TEXT NOT NULL, begun TEXT NOT NULL DEFAULT '', created TEXT NOT NULL,
  names TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS person(
  code TEXT PRIMARY KEY, room TEXT NOT NULL REFERENCES roster(name) ON DELETE CASCADE, name TEXT NOT NULL, UNIQUE(room, name));
CREATE TABLE IF NOT EXISTS entry(
  id INTEGER PRIMARY KEY AUTOINCREMENT, set_id INTEGER NOT NULL REFERENCES exam(set_id) ON DELETE CASCADE,
  room TEXT NOT NULL, name TEXT NOT NULL, token TEXT NOT NULL UNIQUE, started TEXT NOT NULL, submitted TEXT NOT NULL DEFAULT '',
  answers TEXT NOT NULL DEFAULT '{}', UNIQUE(set_id, name));
CREATE INDEX IF NOT EXISTS page_lesson ON page(lesson_id);
CREATE INDEX IF NOT EXISTS item_set ON item(set_id);
"""


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False)


@contextmanager
def connect():
    con = sqlite3.connect(config.DATA_DIR / "chaeum.db", timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        with con:
            yield con
    finally:
        con.close()


def init() -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with connect() as con:
        con.executescript(SCHEMA)
        for table, column in (("lesson", "notice"), ("lesson", "unit"), ("qset", "scope"), ("qset", "leaks"), ("exam", "names")):  # 나중에 생긴 칸
            if column not in [r["name"] for r in con.execute(f"PRAGMA table_info({table})")]:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
        # 생성 도중 서버가 꺼진 평가지는 만들어진 문항까지만 남긴다.
        con.execute("UPDATE qset SET status='stopped', message='서버가 꺼져 생성이 중단되었습니다.' "
                    "WHERE status='running'")


def settings(con) -> dict:
    saved = {r["key"]: json.loads(r["value"]) for r in con.execute("SELECT * FROM setting")}
    return {"school": "", "high": 80, "mid": 50, **saved}


def lesson(con, lesson_id: int) -> dict | None:
    row = con.execute("SELECT * FROM lesson WHERE id=?", (lesson_id,)).fetchone()
    if not row:
        return None
    out = dict(row)
    out["objectives"] = json.loads(out["objectives"])
    out["concepts"] = json.loads(out["concepts"])
    return out


def pages(con, lesson_id: int) -> list[dict]:
    return [dict(r) for r in con.execute("SELECT * FROM page WHERE lesson_id=? ORDER BY id", (lesson_id,))]


def scoped(pages: list[dict], scope: str) -> list[dict]:
    """평가지의 출제 범위(첫 쪽과 끝 쪽의 id)에 드는 쪽만 남긴다. 범위가 없으면 전체."""
    if not scope:
        return pages
    first, last = json.loads(scope)
    return [p for p in pages if first <= p["id"] <= last] or pages


def items(con, set_id: int) -> list[dict]:
    rows = con.execute("SELECT * FROM item WHERE set_id=? ORDER BY pos, id", (set_id,))
    out = []
    for r in rows:
        data = json.loads(r["data"])
        # pointed 는 교사가 배점을 정했다는 표시다. 정하지 않은 시험지에는 배점을 적지 않는다.
        out.append({**data, "id": r["id"], "pos": r["pos"], "points": points.of(data), "pointed": bool(data.get("points"))})
    return out


def leaks(row, items: list[dict]) -> dict:
    """시험지 검사에서 찾은 것 가운데 지금 문항에도 맞는 것만 문항 번호 대신 id 로 돌려준다."""
    from . import leak
    saved = json.loads(row["leaks"] or '{"seen": [], "found": []}')
    now = {leak.stamp(it): it["id"] for it in items}
    return {"checked": set(now) <= set(saved["seen"]),
            "found": [{"giver": now[f["giver"]], "target": now[f["target"]], "clue": f["clue"]}
                      for f in saved["found"] if f["giver"] in now and f["target"] in now]}


def full_set(con, set_id: int) -> dict | None:
    from . import exam  # exam 이 db 를 쓰므로 여기서 부른다.
    row = con.execute("SELECT * FROM qset WHERE id=?", (set_id,)).fetchone()
    if not row:
        return None
    out = dict(row)
    out["items"] = items(con, set_id)
    out["leaks"] = leaks(row, out["items"])
    out["plans"] = {r["level"]: json.loads(r["data"])
                    for r in con.execute("SELECT * FROM plan WHERE set_id=?", (set_id,))}
    res = con.execute("SELECT data FROM result WHERE set_id=?", (set_id,)).fetchone()
    base = settings(con)
    result = json.loads(res["data"]) if res else {"students": [], "cut": {"high": base["high"], "mid": base["mid"]}}
    row = con.execute("SELECT * FROM exam WHERE set_id=?", (set_id,)).fetchone()
    seats = exam.entries(con, set_id) if row else []
    out["result"] = exam.merge(result, out["items"], seats)
    out["exam"] = {**{k: row[k] for k in ("code", "minutes", "room", "begun")}, "ends": str(exam.deadline(row) or ""), "expected": exam.expected(con, row), **{k: bool(row[k]) for k in ("open", "show")},
                   "entries": [{k: e[k] for k in ("name", "started", "submitted", "answers")} for e in seats]} if row else None
    return out
