"""수업자료 검색과 근거 문장 배정.

한국어는 조사가 붙어 단어 단위 비교가 잘 안 맞으므로 글자 2~4개 묶음의 TF-IDF 를 쓴다.
"""
import re
from collections import Counter
from difflib import SequenceMatcher

from sklearn.feature_extraction.text import TfidfVectorizer

from .extract import split_text


GUIDE = re.compile(r"(?:배웁니다|배운다|배워\s?봅시다|배울 것|학습합니다|학습한다|살펴봅니다|살펴본다|알아봅니다|알아봅시다|알아보자|"
                   r"이해합니다|소개합니다|다룹니다|다룬다|건너뛰어도 됩니다|참고하세요|풀어 봅시다|만들어 봅니다|실습합니다|"
                   r"설명할 수 있다|구할 수 있다|이해할 수 있다|비교할 수 있다|말할 수 있다)[.!]*$|(?:교안|교재|강의\s?자료)[을를]?\s?(?:활용|사용|참고)$|^(?:학습\s?목표|목차|차례|Contents)|"
                   r"(?:이해한다|익힌다)[.]*$|^\W*(?:주제|수업\s?목표|정답(?:\s?(?:및|과)\s?해설)?|해설)\s*[:：]", re.I)
REFERENCES = re.compile(r"^\s*(?:\d+\s*[.)]?\s*)?(?:참고\s?문헌|References|Bibliography)[^다.\n]{0,25}$", re.I | re.M)


class Index:
    def __init__(self, pages: list[dict]):
        self.pages = {p["id"]: p for p in pages}
        self.chunks = [{"page_id": p["id"], "text": t} for p in pages for t in split_text(p["text"])]
        self._vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), sublinear_tf=True)
        self._matrix = self._vec.fit_transform([c["text"] for c in self.chunks])
        # 쪽마다 되풀이되는 머리글·바닥글은 근거로 쓰지 않는다.
        repeat = Counter(line for p in pages for line in {_norm(x) for x in p["text"].split("\n")})
        limit = max(3, len(pages) * 0.15)
        order: dict = {}
        for p in pages:
            order.setdefault(p.get("file"), []).append(p["id"])
        self.sentences, ended = [], ""  # ended 는 참고문헌이 시작된 파일. 그 뒤는 묻지 않는다.
        for c in self.chunks:
            file = self.pages[c["page_id"]].get("file")
            body = c["text"] if ended != file or not file else ""
            refs = REFERENCES.search(body)
            if refs and file:
                body, mine = body[:refs.start()], order[file]
                if mine.index(c["page_id"]) >= len(mine) // 2:  # 앞쪽에 나온 것은 차례나 한 단원의 참고문헌이다.
                    ended = file
            self.sentences += [{"page_id": c["page_id"], "text": s, "chunk": c}
                               for s in _sentences(body) if repeat[_norm(s)] < limit]
        # '~을 배웁니다' 같은 수업 안내와, 안내가 대부분인 목차·학습목표 쪽은 물어볼 내용이 아니다.
        total = Counter(s["page_id"] for s in self.sentences)
        guide = Counter(s["page_id"] for s in self.sentences if GUIDE.search(s["text"]))
        useful = [s for s in self.sentences if not GUIDE.search(s["text"]) and guide[s["page_id"]] < total[s["page_id"]] * 0.3]
        self.sentences = useful or self.sentences
        if not self.sentences:
            self.sentences = [{"page_id": c["page_id"], "text": c["text"][:160], "chunk": c} for c in self.chunks]
        self._sent_matrix = self._vec.transform([s["text"] for s in self.sentences])

    def search(self, query: str, k: int = 6) -> list[dict]:
        scores = (self._matrix @ self._vec.transform([query]).T).toarray().ravel()
        order = sorted(range(len(self.chunks)), key=lambda i: (-scores[i], i))
        hits = [self.chunks[i] for i in order[:k] if scores[i] > 0]
        return hits or self.chunks[:k]

    def around(self, chunk: dict, limit: int = 1200) -> list[dict]:
        """근거 조각에 앞뒤 조각과 비슷한 조각을 더한다. 글이 적은 슬라이드 하나로는 문항을 내기 어렵다."""
        i = next(n for n, c in enumerate(self.chunks) if c is chunk)
        file = self.pages[chunk["page_id"]].get("file")
        near = [self.chunks[j] for j in (i + 1, i - 1) if 0 <= j < len(self.chunks)
                and self.pages[self.chunks[j]["page_id"]].get("file") == file]
        out = [chunk]
        for c in near + self.search(chunk["text"], 3):
            if sum(len(x["text"]) for x in out) >= limit or len(out) >= 4:
                break
            if not any(c is x for x in out):
                out.append(c)
        return out

    def pick(self, objective: str, used: set[str], others: list[str] = ()) -> dict:
        """목표와 가까운 원문 문장 가운데 아직 쓰지 않은 것을 고른다.

        문항마다 다른 문장을 배정해 같은 내용을 되풀이하지 않게 하고, 근거가 언제나 원문과 일치하게 한다.
        """
        scores = (self._sent_matrix @ self._vec.transform([objective]).T).toarray().ravel()
        rivals = [o for o in others if o != objective]
        # 다른 학습목표에 더 가까운 문장을 쓰면 문항과 학습목표가 어긋나므로 뒤로 미룬다.
        rival = (self._sent_matrix @ self._vec.transform(rivals).T).toarray().max(axis=1) if rivals else scores
        # 제목이나 목록 조각보다 '~다.'로 끝나는 완결된 문장을 앞세운다.
        rank = [s * (1.0 if _complete(x["text"]) else 0.35) * (0.3 if r > s else 1.0) for s, r, x in zip(scores, rival, self.sentences)]
        order = sorted(range(len(rank)), key=lambda i: (-rank[i], i))
        free = [i for i in order if self.sentences[i]["text"] not in used]
        # 이미 쓴 문장과 거의 같은 말을 다시 쓰면 앞 문항의 답을 알려 주는 문항이 나온다.
        if used and free:
            near = (self._sent_matrix @ self._vec.transform(sorted(used)).T).toarray().max(axis=1)
            free = [i for i in free if near[i] < 0.5] or free
        whole = [i for i in free if _complete(self.sentences[i]["text"]) and scores[i] > 0]
        return self.sentences[(whole or free or order)[0]]

    def alike(self, a: str, b: str) -> float:
        """두 문항이 같은 내용을 묻는 정도. 이 자료에서 흔한 말은 적게 치고, 수가 다르면 다른 문항으로 본다."""
        return self.near(a, b) if numbers(a) == numbers(b) else 0.0

    def near(self, a: str, b: str) -> float:
        two = self._vec.transform([a, b])
        return float((two[0] @ two[1].T).toarray()[0, 0])

    def support(self, key: dict, chunks: list[dict], written: str) -> dict:
        """다 쓴 문항과 가장 가까운 문장을 근거로 단다. 배정한 문장이 그만큼 가까우면 그대로 둔다."""
        near = [i for i, s in enumerate(self.sentences) if s is key or any(s["chunk"] is c for c in chunks)]
        scores = (self._sent_matrix[near] @ self._vec.transform([written]).T).toarray().ravel()
        mine = max((v for i, v in zip(near, scores) if self.sentences[i] is key), default=0)
        best = max(range(len(near)), key=lambda n: scores[n])
        return self.sentences[near[best]] if scores[best] > mine + 0.08 else key


def _norm(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).lower()


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])(?<!\bal\.)(?<!\bvs\.)(?<!e\.g\.)(?<!i\.e\.)\s+|\n+", text)
    return [p.strip() for p in parts if len(_norm(p)) >= 6]


def _complete(text: str) -> bool:
    """제목이나 조각이 아니라 뜻이 갖춰진 문장인가. 강의 슬라이드의 '~함', '~임'과 영어 문장도 받는다."""
    if len(_norm(text)) < 12 or text.endswith("?"):
        return False
    # '상속의 개요'처럼 '요'로 끝나는 제목은 문장이 아니다.
    return bool(re.search(r"(?:다|(?<![개수주])요|[함음임됨])[.!)]*$", text)
                or (re.search(r"[a-z)][.!]$", text) and len(text.split()) >= 5))


def numbers(text: str) -> list[str]:
    return re.findall(r"-?\d+(?:\.\d+)?", re.sub(r"[−–]", "-", text).replace(" ", ""))


def similar(a: str, b: str) -> float:
    """숫자가 다르면 다른 글로 본다. 수학 문항은 숫자만 바뀌어도 다른 문항이고, 2 와 -2 는 다른 답이다."""
    if numbers(a) != numbers(b):
        return 0.0
    return SequenceMatcher(None, _norm(a), _norm(b), autojunk=False).ratio()


def same_answer(mine: str, answer: str) -> bool:
    a, b = (re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", re.sub(r"\s+", "", re.sub(r"[−–]", "-", x))).strip(".").lower() for x in (mine, answer))
    if not a or not b:
        return False
    if a == b:
        return True
    short, long = sorted((a, b), key=len)
    if re.match(r"[비불무반미]" + re.escape(short), long):  # 대칭과 비대칭, 포화와 불포화는 반대말이다.
        return False
    units = [re.sub(r"-?\d+(?:\.\d+)?", "", x) for x in (a, b)]
    if units[0] != units[1] and all(re.fullmatch(r"[a-zμ℃%°/²³]+", u) for u in units):  # 5km 와 5m
        return False
    if numbers(a) or numbers(b):
        return numbers(a) == numbers(b) and (a in b or b in a or similar(a, b) >= 0.7)
    return similar(a, b) >= 0.7 or (len(b) > 1 and b in a)
