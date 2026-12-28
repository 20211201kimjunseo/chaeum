"""채점 결과를 엑셀 파일로 만든다."""
import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .generate import FORMS, TYPES, wrong_rates


def _shown(mark):
    return "" if mark is None else "O" if mark == 1 else "X" if mark == 0 else round(mark, 2)


def score(marks: dict, items: list[dict]) -> int | None:
    """채점한 문항만 센 점수. 화면(common.js)의 계산과 같다."""
    got = [marks[str(it["id"])] for it in items if marks.get(str(it["id"])) is not None]
    return int(sum(got) / len(got) * 100 + 0.5) if got else None


def level(value: int | None, cut: dict) -> str:
    return "" if value is None else "상" if value >= cut["high"] else "중" if value >= cut["mid"] else "하"


def _put(sheet, rows: list[list], widths: dict[int, int]) -> None:
    for r, row in enumerate(rows, 1):
        for c, value in enumerate(row, 1):
            cell = sheet.cell(r, c, value)
            if isinstance(value, str):
                cell.data_type = "s"  # '='로 시작하는 이름이나 문항이 수식으로 바뀌지 않게 한다.
            cell.alignment = Alignment(horizontal="left" if c in widths and widths[c] > 14 else "center", vertical="top", wrap_text=True)
            if r == 1:
                cell.font, cell.fill = Font(bold=True), PatternFill("solid", fgColor="DFEFE5")
    for c in range(1, len(rows[0]) + 1):
        sheet.column_dimensions[get_column_letter(c)].width = widths.get(c, 7)


def workbook(qset: dict) -> bytes:
    items, students, cut = qset["items"], qset["result"]["students"], qset["result"]["cut"]
    rates = {k: 1 - v for k, v in wrong_rates(qset["result"]).items()}
    book = Workbook()
    sheet = book.active
    sheet.title = "학생별 결과"
    rows = [["학생", *(f"{i}번" for i in range(1, len(items) + 1)), "점수", "성취도"]]
    for s in students:
        value = score(s["marks"], items)
        rows.append([s["name"], *(_shown(s["marks"].get(str(it["id"]))) for it in items), value, level(value, cut)])
    rows.append(["정답률", *(rates.get(it["id"], "") for it in items), "", ""])
    _put(sheet, rows, {1: 18})
    for cell in sheet[len(rows)]:
        cell.font = Font(bold=True)
        if isinstance(cell.value, float):
            cell.number_format = "0%"
    sheet.freeze_panes = "B2"
    second = book.create_sheet("문항별 정답률")
    rows = [["번호", "유형", "난이도", "학습목표", "문항", "정답", "정답률"]]
    for i, it in enumerate(items, 1):
        kind = " ".join(filter(None, [TYPES[it["type"]], FORMS.get(it.get("form"), "")]))
        rows.append([i, kind, it["difficulty"], it["objective"], it["question"],
                     f"{it['answer'] + 1}번" if it["type"] == "choice" else it["answer"], rates.get(it["id"], "")])
    _put(second, rows, {2: 14, 4: 34, 5: 60, 6: 28, 7: 9})
    for r in range(2, len(rows) + 1):
        second.cell(r, 7).number_format = "0%"
    second.freeze_panes = "A2"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
