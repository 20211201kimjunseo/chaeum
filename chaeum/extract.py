"""수업자료에서 글자를 뽑는다. PDF·PPTX 는 쪽 단위, 쪽 구분이 없는 형식은 일정 길이로 나눈다."""
import io
import re
import struct
import unicodedata
import zipfile
import zlib
from pathlib import PurePath
from xml.etree import ElementTree

SUPPORTED = (".pdf", ".pptx", ".docx", ".hwpx", ".hwp", ".txt", ".md")
SECTION_CHARS = 900
MAX_UNPACKED = 500 * 1024 * 1024


class ExtractError(Exception):
    """사용자에게 그대로 보여줄 수 있는 추출 오류."""


PAGE_NO = re.compile(r"\d{1,6}$")
SEAM = "\x1e"
# 홀로 쓰이지 않아 줄 맨 앞에 오면 앞 낱말에 붙는 말
PARTICLES = set("를 을 의 가 과 와 는 은 로 에 도 지 고 에서 으로 에게 까지 부터 보다 보다는".split())
CODE = re.compile(r"[=(){}\[\];]|:\s*$|^\s*(?:return|print|else|try|import|for|if|while|def|class)\b")


# 기호 글꼴(Wingdings 등)로 찍은 글머리표는 뜻 없는 글자로 나온다. 줄 맨 앞의 한 글자만 바꾼다.
BULLET = re.compile(r"^([^\S\n]*)[\uf020-\uf0ff](?![\ue000-\uf8ff])\s*", re.M)
NEW_ITEM = re.compile(r"[\-•·▪■□◦○●※*▶►§❍❖\[(<①-⑳➀-➓]|\d+\s*[.)]|[가-하A-Za-z][.)]\s|제\s?\d+\s?[조장절]|\d+\s?(?:차시|주차)")


def _clean_line(line: str) -> str:
    body = re.sub(r"[ \t\u00a0]+", " ", line).strip()
    indent = len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip())
    # 프로그램 코드는 들여쓰기가 뜻을 가지므로 남긴다.
    return " " * min(indent, 24) + body if body and indent >= 2 and CODE.search(body) else body


def clean(text: str) -> str:
    text = re.sub(r"\r\n?|[\x0b\x0c\u2028]", "\n", text)
    text = re.sub(r"[\x00-\x08\x0e-\x1f\u200b\ufeff]", " ", text)
    text = BULLET.sub(r"\1• ", text)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(map(_clean_line, text.split("\n")))).strip("\n ")


def _is_code(line: str) -> bool:
    """괄호가 들었어도 한글이 대부분인 줄은 코드가 아니라 문장이다."""
    letters = re.findall(r"[^\W\d_]", line)
    return bool(CODE.search(line)) and sum("가" <= c <= "힣" for c in letters) < len(letters) * 0.5


def _key(text: str) -> str:
    return re.sub(r"\s+", "", text)


def unwrap(text: str, filled: frozenset = frozenset(), seam: str = " ") -> str:
    """PDF 는 화면 줄마다 끊겨 나온다. 폭을 채우고 끊긴 줄을 이어 문장을 되살린다.

    filled 는 쪽의 오른쪽 끝까지 찬 줄. 글자 수로는 꽉 찼는지 알기 어려운 줄을 가려낸다.
    seam 은 띄어 쓸 자리인지 낱말이 잘린 자리인지 모르는 이음매에 넣을 글자.
    """
    lines = text.split("\n")
    widths = sorted(len(x.strip()) for x in lines if x.strip())
    if len(widths) < 3:
        return text
    full = widths[int(len(widths) * 0.9)] * 0.75
    spaced = any(x.endswith(" ") for x in lines)  # 줄 끝 공백을 남기는 PDF 면 그것으로 띄어쓰기를 안다.
    out, prev, gap = [], "", False
    for line in lines:
        body = line.strip()
        if not body:
            gap = True
            continue
        ended = re.search(r"[.!?:;。]\s*$", prev)
        # 줄 간격이 넓은 PDF 는 이어지는 줄 사이에도 빈 줄이 나온다. 이때는 줄이 더 꽉 찼을 때만 잇는다.
        length = len(prev.strip())
        wide = length >= 18 and (_key(prev) in filled or length >= full * (1.15 if gap else 1))
        # 낱말 중간에서 끊겼으면 띄지 않고 잇는다. '있었 / 다. 광종은'의 '다.'는 항목 번호가 아니다.
        split = spaced and not prev.endswith(" ") and (not filled or _key(prev) in filled)
        broken = split and filled and re.match(r"[가-하]\.\s", body)
        if wide and (broken or not NEW_ITEM.match(body)) and not PAGE_NO.match(body) and not ended and not _is_code(prev):
            out[-1] = out[-1].rstrip() + ("" if split else " " if spaced else seam) + body
        else:
            out += ["", line] if gap and out else [line]
        prev, gap = line, False
    return "\n".join(out)


def _mend(pages: list[str]) -> list[str]:
    """이음매(SEAM)마다 띄어 쓸지 정한다. 붙인 낱말이 자료의 다른 곳에 있으면 줄 끝에서 잘린 낱말이다."""
    known = set()
    for text in pages:
        known.update(w for w in re.findall(rf"(?<![가-힣{SEAM}])[가-힣]{{2,}}(?![가-힣{SEAM}])", text))
    starts = {w[:n] for w in known for n in range(2, len(w) + 1)}

    def join(m) -> str:
        word = m[1] + m[2]
        stem = next((word[:-len(p)] for p in sorted(PARTICLES, key=len, reverse=True) if m[2].endswith(p) and m[2] != p), word)
        return m[1] + ("" if m[2] in PARTICLES or word in starts or len(stem) >= 2 and stem in starts else " ") + m[2]

    return [re.sub(SEAM, " ", re.sub(rf"([가-힣]+){SEAM}([가-힣]+)", join, text)) for text in pages]


def _drop_page_numbers(pages: list[str]) -> list[str]:
    """쪽마다 맨 아래에 찍힌 쪽 번호를 뺀다. 두면 마지막 문장에 붙거나 문항에 숫자로 섞인다."""
    found = [re.search(r"(?:^|\n)\s*\d{1,6}\s*$", t) for t in pages]
    if len(pages) < 3 or sum(map(bool, found)) < len(pages) * 0.6:
        return pages
    return [t[:m.start()] if m else t for t, m in zip(pages, found)]


CONTROL = re.compile(r"[\x01-\x08\u00a0]")


def _drop_side_text(page) -> None:
    """책 옆면에 세로로 누운 장 제목을 지운다. 두면 높이가 같은 본문 줄 사이로 흩어져 들어간다."""
    lines = [x for block in page.get_text("dict")["blocks"] for x in block.get("lines", [])]
    side = [x["bbox"] for x in lines if abs(x["dir"][0]) < 0.1]
    body = [x["bbox"] for x in lines if abs(x["dir"][0]) >= 0.1]
    if not side or len(side) >= len(body):  # 쪽 전체를 돌려 놓은 자료는 그대로 읽는다.
        return
    alone = [s for s in side if not any(s[0] < b[2] and b[0] < s[2] and s[1] < b[3] and b[1] < s[3] for b in body)]
    for box in alone:
        page.add_redact_annot(box)
    if alone:
        page.apply_redactions(images=0, graphics=0)


def _pdf_page(page) -> str:
    _drop_side_text(page)
    text = CONTROL.sub(" ", page.get_text("text", sort=True))
    rows: list[tuple] = []
    for line in (line for block in page.get_text("rawdict")["blocks"] for line in block.get("lines", [])):
        chars = [(CONTROL.sub(" ", c["c"]), c["bbox"], span["size"]) for span in line["spans"] for c in span["chars"]]
        if not chars:
            continue
        # 띄어쓰기를 공백 글자 없이 간격으로만 나타낸 PDF 에 공백을 되살린다.
        plain = "".join(c[0] for c in chars)
        words, gaps = [plain[0]], 0
        for (a, left, size), (b, right, _) in zip(chars, chars[1:]):
            apart = right[0] - left[2] > size * 0.18 and not a.isspace() and not b.isspace()
            gaps += apart
            words.append(" " + b if apart else b)
        if gaps and gaps < len(chars) * 0.5:  # 글자마다 벌려 쓴 제목은 띄어쓰기가 아니다.
            text = text.replace(plain, "".join(words), 1)
        box, (last, before) = line["bbox"], rows[-1] if rows else ((0, 0, 0, 0), [])
        # 한자처럼 글꼴이 바뀌는 곳에서 한 줄이 여러 조각으로 나오면 합친다.
        level = min(box[3], last[3]) - max(box[1], last[1]) > (box[3] - box[1]) * 0.6
        if before and level and -1 <= box[0] - last[2] < chars[0][2]:
            rows[-1] = ((last[0], min(last[1], box[1]), box[2], max(last[3], box[3])), before + chars)
        else:
            rows.append((box, chars))
    # 같은 자리에서 시작하는 줄끼리 오른쪽 끝을 견준다. 들여 쓴 문단은 폭이 다르다.
    column: dict[int, list[float]] = {}
    for box, chars in rows:
        if len(chars) >= 18:
            column.setdefault(round(box[0] / 4), []).append(box[2])
    edge = max((x for xs in column.values() for x in xs), default=0)
    filled, trailing = set(), set()
    for box, chars in rows:
        plain = "".join(c[0] for c in chars)
        same, size = column.get(round(box[0] / 4), []), chars[-1][2]
        if box[2] >= edge - size * 3 or (len(same) >= 3 and box[2] >= max(same) - size * 1.5):
            filled.add(_key(plain))
        if plain[-1].isspace():
            trailing.add(_key(plain))
    # 정렬해 뽑은 글에는 줄 끝 공백이 없다. 단어가 끝난 줄인지 알 수 있게 되돌린다.
    lines = [x.rstrip() + " " if _key(x) in trailing else x for x in text.split("\n")]
    return unwrap(BULLET.sub(r"\1• ", "\n".join(lines)), frozenset(filled), SEAM)


def _math(node) -> str:
    """오피스 수식(OMML)을 한 줄 글로 바꾼다. 분수는 (a)/(b), 지수는 x^(2) 꼴이다."""
    tag = node.tag.rsplit("}", 1)[-1] if isinstance(node.tag, str) else ""
    if tag == "t":
        return node.text or ""
    if tag.endswith("Pr"):
        return ""
    part = {c.tag.rsplit("}", 1)[-1]: c for c in node if isinstance(c.tag, str)}

    def get(name: str) -> str:
        return _math(part[name]) if name in part else ""

    if tag == "f":
        return f"({get('num')})/({get('den')})"
    if tag == "sSup":
        return f"{get('e')}^({get('sup')})"
    if tag == "sSub":
        return f"{get('e')}_({get('sub')})"
    if tag == "sSubSup":
        return f"{get('e')}_({get('sub')})^({get('sup')})"
    if tag == "rad":
        return f"{get('deg')}√({get('e')})"
    if tag == "d":
        return "(" + ", ".join(_math(c) for c in node if c.tag.endswith("}e")) + ")"
    if tag == "nary":
        sign = next((v for c in node.iter() if c.tag.endswith("}chr") for v in c.attrib.values()), "∫")
        return f"{sign}_({get('sub')})^({get('sup')}) {get('e')}"
    return "".join(_math(c) for c in node)


def split_text(text: str, size: int = SECTION_CHARS) -> list[str]:
    """문단 경계를 지키며 size 글자 안팎으로 나눈다. 긴 문단은 문장에서 자른다."""
    parts: list[str] = []
    for para in text.split("\n"):
        if len(para) <= size:
            parts.append(para)
            continue
        for sentence in re.split(r"(?<=[.!?。])\s+", para):
            parts += [sentence[i:i + size] for i in range(0, len(sentence), size)]
    out, buf = [], ""
    for part in parts:
        if buf and len(buf) + len(part) + 1 > size:
            out.append(buf.strip())
            buf = ""
        buf += part + "\n"
    if buf.strip():
        out.append(buf.strip())
    return [s for s in out if s]


def _pdf(data: bytes) -> list[str]:
    import pymupdf
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        if doc.needs_pass:
            raise ExtractError("암호가 걸린 PDF입니다. 암호를 푼 뒤 다시 올려 주세요.")
        return _drop_page_numbers(_mend([_pdf_page(page) for page in doc]))


def _pptx_shapes(shapes):
    for shape in shapes:
        if hasattr(shape, "shapes"):
            yield from _pptx_shapes(shape.shapes)
        elif getattr(shape, "has_table", False) and shape.has_table:
            for row in shape.table.rows:
                yield " | ".join(cell.text for cell in row.cells)
        elif getattr(shape, "has_text_frame", False) and shape.has_text_frame:
            yield shape.text_frame.text


def _pptx(data: bytes) -> list[str]:
    from pptx import Presentation
    out = []
    for slide in Presentation(io.BytesIO(data)).slides:
        text = "\n".join(_pptx_shapes(slide.shapes))
        # 수식 개체는 도형 글자에 잡히지 않아 따로 모은다.
        text += "".join("\n" + _math(n) for n in slide.element.iter() if str(n.tag).endswith("}oMath"))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            text += "\n" + slide.notes_slide.notes_text_frame.text
        out.append(text)
    return out


def _inline(paragraph):
    """문단 안의 글과 수식을 나온 순서대로 돌려준다."""
    for node in paragraph:
        if str(node.tag).endswith("}oMathPara"):
            yield from node
        else:
            yield node


def check_size(data: bytes) -> None:
    """작은 압축 파일이 풀면 아주 커져 컴퓨터를 멈추게 하는 일을 막는다."""
    if data[:4] == b"PK\x03\x04":
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            if sum(i.file_size for i in zf.infolist()) > MAX_UNPACKED:
                raise ExtractError("파일의 압축을 풀면 너무 커서 읽을 수 없습니다. 나누어 올려 주세요.")


def _docx_row(row) -> str:
    """합친 칸은 한 번만, 칸 안의 표는 그 자리에 적는다."""
    from docx.table import Table
    seen, out = [], []
    for cell in row.cells:
        if any(cell._tc is x for x in seen):
            continue
        seen.append(cell._tc)
        out.append("\n".join(x for b in cell.iter_inner_content() for x in
                             ([_docx_row(r) for r in b.rows] if isinstance(b, Table) else [b.text])))
    return " | ".join(out)


def _docx(data: bytes) -> str:
    from docx import Document
    from docx.table import Table
    lines = []
    for block in Document(io.BytesIO(data)).iter_inner_content():
        if isinstance(block, Table):
            lines += [_docx_row(row) for row in block.rows]
        else:
            if any(str(n.tag).endswith("}oMath") for n in block._p.iter()):
                lines.append("".join(_math(n) if str(n.tag).endswith("}oMath") else "".join(
                    t.text or "" for t in n.iter() if str(t.tag).endswith("}t")) for n in _inline(block._p)))
            else:
                lines.append(block.text)
    return "\n".join(lines)


GAPS = {"tab": " ", "nbSpace": " ", "fwSpace": " ", "lineBreak": "\n"}  # 한글이 글 사이에 넣는 빈칸 표시


def _hwpx_text(node) -> str:
    return (node.text or "") + "".join(GAPS.get(c.tag.rsplit("}", 1)[-1], "") + _hwpx_text(c) + (c.tail or "") for c in node)


def _hwpx(data: bytes) -> str:
    lines = []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = [n for n in zf.namelist() if re.fullmatch(r"Contents/section\d+\.xml", n)]
        for name in sorted(names, key=lambda n: int(re.search(r"\d+", n).group())):
            for node in ElementTree.fromstring(zf.read(name)).iter():
                tag = node.tag.rsplit("}", 1)[-1]
                if tag == "p":
                    lines.append("")
                elif tag in ("t", "script"):  # script 는 수식 편집기의 글
                    text = _hwpx_text(node)
                    lines[-1:] = [(lines[-1] if lines else "") + text]
    return "\n".join(lines)


def _hwp_para(raw: bytes) -> str:
    """HWP 5.0 문단 글자. 제어 문자 중 확장·인라인형은 8글자(16바이트)를 차지한다."""
    out, i = [], 0
    while i + 1 < len(raw):
        code = struct.unpack_from("<H", raw, i)[0]
        if code >= 32:
            out.append(raw[i:i + 2])
            i += 2
        elif code in (0, 10, 13, 24, 25, 26, 27, 28, 29, 30, 31):
            out.append("\n".encode("utf-16-le") if code in (10, 13) else " ".encode("utf-16-le"))
            i += 2
        else:
            if code == 9:
                out.append(" ".encode("utf-16-le"))
            i += 16
    return b"".join(out).decode("utf-16-le", "ignore")


def _hwp(data: bytes) -> str:
    import olefile
    lines = []
    with olefile.OleFileIO(io.BytesIO(data)) as ole:
        header = ole.openstream("FileHeader").read()
        flags = struct.unpack_from("<I", header, 36)[0]
        if flags & 2:
            raise ExtractError("암호가 걸린 HWP입니다. 암호를 푼 뒤 다시 올려 주세요.")
        if flags & 4:
            raise ExtractError("배포용 HWP는 읽을 수 없습니다. PDF로 저장해 올려 주세요.")
        sections = [e for e in ole.listdir() if e[0] == "BodyText" and e[-1].startswith("Section")]
        for entry in sorted(sections, key=lambda e: int(e[-1][7:])):
            body = ole.openstream(entry).read()
            if flags & 1:
                unpack = zlib.decompressobj(-15)
                body = unpack.decompress(body, MAX_UNPACKED)
                if unpack.unconsumed_tail:
                    raise ExtractError("파일의 압축을 풀면 너무 커서 읽을 수 없습니다. 나누어 올려 주세요.")
            i = 0
            while i + 4 <= len(body):
                head = struct.unpack_from("<I", body, i)[0]
                tag, size = head & 0x3FF, head >> 20
                i += 4
                if size == 0xFFF:
                    size = struct.unpack_from("<I", body, i)[0]
                    i += 4
                if tag == 67:
                    lines.append(_hwp_para(body[i:i + size]))
                elif tag == 88 and size >= 6:  # 수식 편집기의 글
                    count = struct.unpack_from("<H", body, i + 4)[0]
                    lines.append(body[i + 6:i + 6 + count * 2].decode("utf-16-le", "ignore"))
                i += size
    return "\n".join(lines)


def _plain(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):  # 메모장의 UTF-16
        return data.decode("utf-16", "replace")
    for encoding in ("utf-8-sig", "cp949"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ExtractError("글자 인코딩을 알 수 없습니다. UTF-8로 저장해 다시 올려 주세요.")


def extract(name: str, data: bytes) -> tuple[list[dict], str]:
    """([{file, no, unit, text}], 안내) 를 돌려준다. 글자가 없는 쪽은 뺀다."""
    ext = PurePath(name).suffix.lower()
    if ext not in SUPPORTED:
        raise ExtractError(f"지원하지 않는 형식입니다: {name}")
    try:
        check_size(data)
        if ext in (".pdf", ".pptx"):
            unit = "쪽" if ext == ".pdf" else "슬라이드"
            texts = [clean(t) for t in (_pdf if ext == ".pdf" else _pptx)(data)]
        else:
            unit = "부분"
            reader = {".docx": _docx, ".hwpx": _hwpx, ".hwp": _hwp}.get(ext, _plain)
            texts = split_text(clean(reader(data)))
    except ExtractError:
        raise
    except Exception as exc:
        raise ExtractError(f"{name} 파일을 열 수 없습니다. 손상되었거나 형식이 다릅니다.") from exc
    out = [{"file": name, "no": i, "unit": unit, "text": t} for i, t in enumerate(texts, 1) if t]
    amount = sum(len(p["text"]) for p in out)
    if 10 <= amount < 40:
        raise ExtractError(f"{name} 에 글자가 {amount}자뿐이라 문항을 만들 수 없습니다. 그림 속 글자는 읽지 못합니다.")
    if amount < 10:
        raise ExtractError(f"{name} 에서 글자를 찾지 못했습니다. 스캔한 이미지라면 글자 인식(OCR) 후 올려 주세요.")
    text = "".join(p["text"] for p in out)
    if sum("\ue000" <= c <= "\uf8ff" or c == "\ufffd" for c in text) > len(text) * 0.1:
        raise ExtractError(f"{name} 의 글자가 깨져 나옵니다. 다른 형식(PPTX, HWP, DOCX)으로 올려 주세요.")
    for page in out:  # 글꼴에만 있는 기호는 화면에 네모로 보인다. 화살표는 살리고 나머지는 뺀다.
        page["text"] = re.sub(r"[\ue000-\uf8ff]", "", re.sub(r"[\uf0ae\uf0e0\uf0e8]", "→", page["text"]))
        # PDF 는 한자를 모양이 같은 부수 기호(⾼)로 넣기도 한다. 보통 한자(高)로 되돌린다.
        page["text"] = re.sub(r"[\u2f00-\u2fdf]", lambda m: unicodedata.normalize("NFKC", m[0]), page["text"])
    notice = ""
    if ext in (".pdf", ".pptx"):
        thin = [i for i, t in enumerate(texts, 1) if len(t) < 20]
        if thin:
            shown = ", ".join(map(str, thin[:12])) + (" 등" if len(thin) > 12 else "")
            notice = f"{name}: 글자가 거의 없는 {len(thin)}개 {unit}({shown})의 그림 내용은 문항에 반영되지 않습니다."
    return out, notice
