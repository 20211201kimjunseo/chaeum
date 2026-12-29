"""채점 결과를 엑셀 파일로 만든다."""
import io

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .generate import FORMS, TYPES, wrong_rates


def _shown(mark, points):
    return "" if mark is None else "O" if mark == 1 else "X" if mark == 0 else f"{round(mark * points, 1):g}/{points}"


def score(marks: dict, items: list[dict]) -> int | None:
    """배점을 반영한 100점 만점 점수. 채점하지 않은 문항이 있으면 None. 화면(common.js)의 계산과 같다."""
    got = earned(marks, items)
    return None if got is None else int(got / sum(it["points"] for it in items) * 100 + 0.5)


def earned(marks: dict, items: list[dict]) -> float | None:
    if not items or any(marks.get(str(it["id"])) is None for it in items):
        return None
    return round(sum(marks[str(it["id"])] * it["points"] for it in items), 2)


def level(value: int | None, cut: dict) -> str:
    return "" if value is None else "상" if value >= cut["high"] else "중" if value >= cut["mid"] else "하"


def _put(sheet, rows: list[list], widths: dict[int, int]) -> None:
    for r, row in enumerate(rows, 1):
        for c, value in enumerate(row, 1):
            cell = sheet.cell(r, c, ILLEGAL_CHARACTERS_RE.sub("", value) if isinstance(value, str) else value)
            if isinstance(value, str):
                cell.data_type = "s"  # '='로 시작하는 이름이나 문항이 수식으로 바뀌지 않게 한다.
            cell.alignment = Alignment(horizontal="left" if c in widths and widths[c] > 14 else "center", vertical="top", wrap_text=True)
            if r == 1:
                cell.font, cell.fill = Font(bold=True), PatternFill("solid", fgColor="DFEFE5")
    for c in range(1, len(rows[0]) + 1):
        sheet.column_dimensions[get_column_letter(c)].width = widths.get(c, 7)


def workbook(qset: dict) -> bytes:
    items, students, cut = qset["items"], qset["result"]["students"], qset["result"]["cut"]
    total = sum(it["points"] for it in items)
    rates = {k: 1 - v for k, v in wrong_rates(qset["result"]).items()}
    for it in items:  # 채점을 시작한 학생 가운데 이 문항만 아직인 학생이 있으면 정답률이 바뀔 수 있다.
        if any(s["marks"] and s["marks"].get(str(it["id"])) is None for s in students):
            rates[it["id"]] = "채점 중"
    book = Workbook()
    sheet = book.active
    sheet.title = "학생별 결과"
    rows = [["학생", *(f"{i}번" for i in range(1, len(items) + 1)), f"얻은 점수 (총 {total}점)", "점수 (100점 만점)", "성취도"]]
    for s in students:
        value = score(s["marks"], items)
        rows.append([s["name"], *(_shown(s["marks"].get(str(it["id"])), it["points"]) for it in items), earned(s["marks"], items),
                     value if value is not None or not s["marks"] else "채점 중", level(value, cut)])
    rows.append(["배점", *(it["points"] for it in items), total, "", ""])
    rows.append(["정답률", *(rates.get(it["id"], "") for it in items), "", "", ""])
    n = len(items)
    _put(sheet, rows, {1: 18, n + 2: 13, n + 3: 13})
    for cell in sheet[len(rows)]:
        cell.font = Font(bold=True)
        if isinstance(cell.value, float):
            cell.number_format = "0%"
    sheet.freeze_panes = "B2"
    second = book.create_sheet("문항별 정답률")
    rows = [["번호", "유형", "난이도", "학습목표", "문항", "정답", "배점", "정답률"]]
    for i, it in enumerate(items, 1):
        kind = " ".join(filter(None, [TYPES[it["type"]], FORMS.get(it.get("form"), "")]))
        rows.append([i, kind, it["difficulty"], it["objective"], it["question"],
                     f"{it['answer'] + 1}번" if it["type"] == "choice" else it["answer"], it["points"], rates.get(it["id"], "")])
    _put(second, rows, {2: 14, 4: 34, 5: 60, 6: 28, 8: 9})
    for r in range(2, len(rows) + 1):
        second.cell(r, 8).number_format = "0%"
    second.freeze_panes = "A2"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
