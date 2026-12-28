"""시험지 한 장 안에서 한 문항의 글이 다른 문항의 정답을 알려 주는지 살핀다.

문항을 모두 짝지어 모델에게 물으면 오래 걸리므로, 정답에 든 말이 글에 나오는 짝만 골라 묻는다.
살펴본 문항은 내용의 지문으로 기억해, 문항을 바꾸거나 더하면 그 문항이 든 짝만 다시 본다.
"""
import hashlib
import json
import re

from . import llm
from .generate import SYSTEM, _arr, _obj

STR = {"type": "string"}


def stamp(item: dict) -> str:
    """문항 내용의 지문. 번호가 바뀌어도 그대로고, 문항이나 정답을 고치면 달라진다."""
    body = [item["type"], item["question"], item.get("choices") or [], item["answer"]]
    return hashlib.sha1(json.dumps(body, ensure_ascii=False).encode()).hexdigest()[:12]


def _bare(text: str) -> str:
    return re.sub(r"[\W_]+", "", str(text)).lower()


def _pieces(text: str) -> set[str]:
    return {w[i:i + 2] for w in re.findall(r"[가-힣a-z0-9.]+", str(text).lower()) for i in range(len(w) - 1)}


def _seen(item: dict) -> str:
    return "\n".join([item["question"], *(f"{n}) {c}" for n, c in enumerate(item.get("choices") or [], 1))])


def _answer(item: dict) -> str:
    if item["type"] == "choice":
        return item["choices"][item["answer"]]
    return item["question"] if item["type"] == "ox" else str(item["answer"])


def closeness(giver: dict, target: dict) -> float:
    """정답에 든 말이 다른 문항의 글에 얼마나 나오는지. 문항에 이미 나온 말은 세지 않는다."""
    text, answer = _seen(giver), _answer(target)
    if giver["type"] == "ox" and giver["answer"] == "X":  # 틀린 문장은 정답을 알려 주지 않는다.
        return 0.0
    if target["type"] == "short" and len(_bare(answer)) >= 2 and _bare(answer) in _bare(text):
        return 1.0 if shared(giver, target) >= 0.1 else 0.0  # 낱말만 같고 묻는 내용이 다르면 단서가 되지 않는다.
    want = _pieces(answer) - (set() if target["type"] == "ox" else _pieces(target["question"]))
    return len(want & _pieces(text)) / len(want) if len(want) >= 3 else 0.0


def shared(giver: dict, target: dict) -> float:
    """단답형 질문에 나온 말이 다른 문항의 글에 나오는 정도."""
    asks = _pieces(target["question"]) - _pieces(_answer(target))
    return len(asks & _pieces(_seen(giver))) / max(1, len(asks))


def _plain(giver: dict, target: dict) -> str:
    """질문 문장이 단답형의 정답을 그 내용과 함께 말하면 모델에게 물을 것도 없이 드러난 것이다. 그 문장을 돌려준다."""
    word = _bare(_answer(target)) if target["type"] == "short" else ""
    if len(word) >= 2 and shared(giver, target) >= 0.25:
        return next((x.strip() for x in re.split(r"(?<=[.?!])\s+|\n", giver["question"]) if word in _bare(x)), "")
    return ""


def _ask(target: dict, givers: list[dict]) -> list[dict]:
    listed = "\n\n".join(f"[글 {n}]\n{_seen(g)}" for n, g in enumerate(givers, 1))
    answer = f"정답: {target['answer']}" if target["type"] == "ox" else f"정답: {_answer(target)}"
    return llm.chat_json(SYSTEM, f"{listed}\n\n[문항]\n{target['question']}\n{answer}\n\n"
                         "학생이 이 문항의 정답을 모르는 채로 같은 시험지에서 위의 글을 읽는다. 글마다 하나씩 살핀다. "
                         "clue 에는 글에서 이 문항의 정답을 말해 주는 구절을 그대로 옮기고, 그런 구절이 없으면 '없음'이라고 쓴다. "
                         "구절을 옮겨 적기만 해도 정답이 되면 '알려줌'이다. 보기 가운데 하나가 정답의 내용을 문장으로 풀어 말해도 '알려줌'이다. "
                         "같은 주제를 다루거나 같은 낱말이 나올 뿐이면 '아님'이다."
                         + (" 정답은 낱말이다. 글이 그 낱말을 문항에서 묻는 내용과 이어서 말할 때만 '알려줌'이고, "
                            "이때 clue 에는 낱말만 쓰지 말고 문항의 내용과 이어지는 부분까지 옮긴다. "
                            "보기에 그 낱말만 있거나 다른 내용을 말하면 '아님'이다." if target["type"] == "short" else ""),
                         _obj(results=_arr(_obj(clue=STR, verdict={"type": "string", "enum": ["알려줌", "아님"]}), len(givers), len(givers))),
                         temperature=0)["results"]


def check(items: list[dict], known: set[str]) -> list[dict]:
    """known 에 없는 문항이 든 짝만 본다. 알려 주는 문항(giver)과 정답이 드러나는 문항(target)의 지문을 돌려준다."""
    out = []
    for target in items:
        near = [(closeness(g, target), n, g) for n, g in enumerate(items)
                if g is not target and not {stamp(g), stamp(target)} <= known]
        near = [g for score, _, g in sorted(near, key=lambda x: (-x[0], x[1])) if score >= 0.34][:3]
        if not near:
            continue
        sure = [(g, _plain(g, target)) for g in near]
        out += [{"giver": stamp(g), "target": stamp(target), "clue": clue[:200]} for g, clue in sure if clue]
        near = [g for g, clue in sure if not clue]
        for giver, got in zip(near, _ask(target, near) if near else []):
            clue = got["clue"].strip()
            # 글에 없는 구절을 지어냈으면 믿지 않는다.
            words = _pieces(clue)
            if got["verdict"] == "알려줌" and words and len(words & _pieces(_seen(giver))) / len(words) >= 0.8:
                out.append({"giver": stamp(giver), "target": stamp(target), "clue": clue[:200]})
    return out
