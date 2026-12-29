"""출석부에서 학생 번호와 이름을 찾는다. 모델을 쓰지 않으므로 이름이 밖으로 나가지 않는다."""
import csv
import io
import re
from collections import Counter
from html.parser import HTMLParser
from pathlib import PurePath

from .extract import ExtractError, _docx, _hwp, _hwpx, _plain, check_size

SUPPORTED = (".xlsx", ".xlsm", ".xls", ".csv", ".txt", ".hwp", ".hwpx", ".docx", ".pdf")
NAME_HEAD = re.compile(r"(?:학생)?(?:이름|성명|성함)|학생명|name", re.I)
NO_HEADS = (re.compile(r"번호|번|출석번호|no\.?", re.I), re.compile(r"학번"), re.compile(r"연번|순번|순"))
SURNAMES = set("김이박최정강조윤장임한오서신권황안송류유전홍고문양손배백허남심노하곽성차주우구민진나지엄채원천방공현함변염여추도소석선설마길연위표명기반왕금옥육인맹제모탁국어은편용예경봉사부가복태목형피두감음빈동온호범좌팽승간상시갈단견당") | {"남궁", "황보", "제갈", "선우", "독고", "사공"}
# 성씨로 시작하지만 이름이 아닌, 출석부에 자주 나오는 말
NOT_NAME = re.compile(r"이름|성명|성별|남자?|여자?|비고|학년|번호|학번|연번|순번|출석.*|결석.*|지각|조퇴|결과|합계|소계|총계|총원|인원.*|담임.*|교사|교수|"
                      r"서명|확인|주소|전화.*|연락처|날짜|기간|전입|전출|정원|현원|재적|명단|명렬표?|[월화수목금토일]요일|국어|수학|영어|과학|사회|역사|도덕|"
                      r"음악|미술|체육|정보|한국사|반|부서|전공|학과|소속|.*(?:학교|학과|학부|대학|교실|과목|중학|고등|강의)")


NEW_SHEET = "[새 시트]"  # 앞 시트의 제목 줄을 다음 시트에 쓰지 않게 하는 표시


class _Table(HTMLParser):
    """학사 프로그램이 내려 주는 .xls 는 속이 HTML 표인 때가 많다."""

    def __init__(self):
        super().__init__()
        self.rows, self.cell = [], None

    def handle_starttag(self, tag, _attrs):
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th") and self.rows:
            self.cell = ""

    def handle_data(self, data):
        if self.cell is not None:
            self.cell += data

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            self.rows[-1].append(self.cell)
            self.cell = None


def _xlsx(data: bytes) -> list[list]:
    from openpyxl import load_workbook
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        out = []
        for sheet in book.worksheets:
            sheet.reset_dimensions()  # 표 크기를 잘못 적어 두는 프로그램이 있다.
            out += [[NEW_SHEET], *map(list, sheet.iter_rows(max_row=3000, max_col=100, values_only=True))]
        return out
    finally:
        book.close()


def _words(line: str) -> list[str]:
    """빈칸으로 나눈다. '김 민 수'나 '남궁 민수'처럼 띄어 쓴 이름은 붙인다."""
    line = re.sub(r"(?<!\S)([가-힣]) ([가-힣])(?: ([가-힣]))?(?!\S)", lambda m: "".join(filter(None, m.groups())), line)
    return re.sub(r"(?<!\S)(남궁|황보|제갈|선우|독고|사공) (?=[가-힣]{1,2}(?!\S))", r"\1", line).split()


def _rows(ext: str, data: bytes, tables: bool = True) -> list[list]:
    if ext in (".xlsx", ".xlsm") or data[:4] == b"PK\x03\x04" and ext == ".xls":
        return _xlsx(data)
    if ext == ".xls":
        if data[:4] == b"\xd0\xcf\x11\xe0":
            raise ExtractError("옛 엑셀 형식(.xls)입니다. 엑셀에서 .xlsx로 저장해 다시 올려 주세요.")
        text = _plain(data)
        if "<t" in text.lower():
            table = _Table()
            table.feed(text)
            return table.rows
        return [line.split("\t") for line in text.splitlines()]
    if ext == ".csv":
        text = _plain(data)
        return list(csv.reader(io.StringIO(text), delimiter="\t" if text.count("\t") > text.count(",") else ","))
    if ext == ".pdf":
        import pymupdf
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass:
                raise ExtractError("암호가 걸린 PDF입니다. 암호를 푼 뒤 다시 올려 주세요.")
            found = [row for page in doc for t in page.find_tables().tables for row in t.extract()] if tables else []
            return found or [_words(x) for page in doc for x in page.get_text(sort=True).splitlines()]
    text = {".docx": _docx, ".hwpx": _hwpx, ".hwp": _hwp}.get(ext, _plain)(data)
    return [re.split(r"\t|,|\s\|\s", line) if re.search(r"\t|,|\s\|\s", line) else _words(line) for line in text.splitlines()]


def _cell(value) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return re.sub(r"\s+", " ", str(value if value is not None else "")).strip()


def _number(text: str) -> str:
    found = re.fullmatch(r"(\d{1,12})(?:\.0|번|[.)])?", text)
    return found[1] if found else ""


def _looks_name(text: str) -> bool:
    bare = text.replace(" ", "")
    return bool(re.fullmatch(r"[가-힣]{2,4}", bare)) and (bare[0] in SURNAMES or bare[:2] in SURNAMES) and not NOT_NAME.fullmatch(bare)


def _tidy_name(text: str) -> str:
    # '김 민 수'처럼 벌려 쓴 이름을 붙인다.
    return text.replace(" ", "") if re.fullmatch(r"[가-힣](?: [가-힣]){1,3}", text) else text


def _heads(row: list[str]) -> list[tuple[int, int | None]]:
    """제목 줄이면 (이름 칸, 번호 칸) 들을 돌려준다. 명단을 좌우 두 단으로 나눈 출석부도 읽는다."""
    names = [i for i, c in enumerate(row) if NAME_HEAD.fullmatch(c.replace(" ", ""))]
    def find(span):
        return next((i for head in NO_HEADS for i in span if head.fullmatch(row[i].replace(" ", ""))), None)
    if not names:
        return []
    ends = [*names[1:], len(row)]
    if find(range(names[0])) is None:  # 번호가 이름 뒤에 온다.
        return [(name, find(range(name + 1, end))) for name, end in zip(names, ends)]
    return [(name, find(range(start, name))) for name, start in zip(names, [0, *(n + 1 for n in names)])]


def _apart(students: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """번호 없이 이름이 같은 학생에게 (2), (3)을 붙여 한 명이 빠지지 않게 한다."""
    count, out = Counter(), []
    for number, name in students:
        count[name] += not number
        out.append((number, f"{name} ({count[name]})" if not number and count[name] > 1 else name))
    return out


def _by_header(rows: list[list[str]], least: int = 2) -> list[tuple[str, str]]:
    """least 는 제목 줄에 있어야 할 칸 수. 칸이 한 줄씩 풀려 나온 글의 '이름' 한 줄은 제목 줄이 아니다."""
    heads, blocks = [], []
    for row in rows:
        if row == [NEW_SHEET]:
            heads = []
            blocks.append([])
            continue
        found = _heads(row) if sum(map(bool, row)) >= least else []
        if found:
            heads = found
            blocks.append([[] for _ in heads])
            continue
        for block, (name, number) in zip(blocks[-1] if blocks else [], heads):
            text = row[name] if name < len(row) else ""
            no = _number(row[number]) if number is not None and number < len(row) else ""
            if re.search(r"[^\W\d_]", text) and len(text) <= 30 and (not NOT_NAME.fullmatch(text.replace(" ", "")) or no and text == "정원"):
                block.append((no, _tidy_name(text)))
    return [s for block in blocks for s in _apart([s for column in block for s in column])]


def _by_look(rows: list[list[str]]) -> list[tuple[str, str]]:
    """제목 줄이 없거나 칸이 한 줄씩 풀려 나온 글에서 번호와 이름을 차례로 찾는다."""
    cells = [c for row in rows for c in row if c and c != NEW_SHEET]
    kinds = "".join("n" if _number(c) else "w" if _looks_name(c) else "" for c in cells)
    if re.match(r"wn(?:wn)*$", kinds):  # 이름 다음에 번호가 나온다. 순서를 바꾸어 읽는다.
        cells = [c for c in cells if _number(c) or _looks_name(c)]
        cells = [c for pair in zip(cells[1::2], cells[::2]) for c in pair]
    out, number = [], ""
    for cell in cells:
        both = re.fullmatch(r"(\d{1,12})\s*[.)번]?\s*([가-힣]{2,4})", cell)
        if both and _looks_name(both[2]):
            out.append((both[1], both[2]))
            number = ""
        elif _number(cell):
            number = _number(cell)
        elif _looks_name(cell):
            out.append((number, _tidy_name(cell)))
            number = ""
    numbered = [s for s in out if s[0]]
    if len(numbered) * 2 > len(out):
        return numbered
    # 번호가 없으면 명단인지 보통 글인지 알 수 없다. 이름이 절반을 넘을 때만 명단으로 본다.
    return _apart(out) if len(out) * 2 > len(cells) else []


def _find(rows: list[list[str]]) -> list[tuple[str, str]]:
    return list(dict.fromkeys(_by_header(rows) or _by_look(rows) or _by_header(rows, 1)))  # 달마다 시트를 나눈 출석부는 같은 학생이 되풀이된다.


def read(name: str, data: bytes) -> list[str]:
    """'1 김민수' 꼴의 명단을 번호 순서로 돌려준다."""
    ext = PurePath(name).suffix.lower()
    if ext not in SUPPORTED:
        raise ExtractError("출석부는 XLSX, CSV, TXT, HWP, HWPX, DOCX, PDF 파일로 올려 주세요.")
    try:
        check_size(data)
        rows = [[_cell(c) for c in row] for row in _rows(ext, data)]
        found = _find(rows)
        if not found and ext == ".pdf":  # 표에 이름이 없으면 표 밖의 글에서 찾는다.
            found = _find([[_cell(c) for c in row] for row in _rows(ext, data, tables=False)])
    except ExtractError:
        raise
    except Exception as exc:
        raise ExtractError(f"{name} 파일을 열 수 없습니다. 손상되었거나 암호가 걸려 있습니다.") from exc
    if not found:
        raise ExtractError(f"{name} 에서 학생 이름을 찾지 못했습니다. '이름' 칸이 있는지 확인하거나 명단을 붙여 넣어 주세요.")
    numbers = [n for n, _ in found]
    if all(numbers) and len(set(numbers)) == len(numbers):
        found.sort(key=lambda s: int(s[0]))
    return [f"{n} {who}".strip()[:40] for n, who in found]
