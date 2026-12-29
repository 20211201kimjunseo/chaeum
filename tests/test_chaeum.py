"""모델 없이 도는 검사. 실행: python -m unittest discover -s tests"""
import io
import os
import random
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

_tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ["CHAEUM_DATA_DIR"] = _tmp.name
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from chaeum import db, exam, generate, leak, llm, points, roster  # noqa: E402
from chaeum.extract import SEAM, ExtractError, _drop_page_numbers, _math, _mend, clean, extract, split_text, unwrap  # noqa: E402
from chaeum.main import app  # noqa: E402
from chaeum.retrieval import Index, _complete, _sentences, same_answer, similar  # noqa: E402

TEXT = ("광합성은 식물이 빛에너지를 이용하여 이산화 탄소와 물로 양분을 만드는 과정이다.\n"
        "광합성은 엽록체에서 일어난다.\n증산 작용은 잎의 기공에서 물이 수증기로 빠져나가는 현상이다.")
READY = {"provider": "test", "model": "test", "ready": True, "message": ""}


def fake_llm(_system, user, schema, temperature=0.4):
    props = schema["properties"]
    if "correct" in props:
        fake_llm.n += 1
        return {"question": f"{fake_llm.n * 7919} 광합성이 일어나는 곳은?",
                "correct": "엽록체", "explanation": "엽록체에서 일어난다.",
                "wrong": [{"text": t, "reason": t + " 쪽이라고 생각했다."} for t in ("핵", "기공", "뿌리털", "물관")]}
    if "correct_numbers" in props:
        line = next(x for x in user.splitlines() if x.endswith(". 엽록체"))
        return {"reason": "", "correct_numbers": [int(line[0])]}
    if "verdict" in props:
        return {"check": "", "why": "", "verdict": "문제없음" if "check" in props else "배워야 풀 수 있음"}
    if "sentences" in props:
        return {"sentences": [{"claim": "", "relation": "일치"}]}
    if "sure" in props:
        return {"reason": "", "number": 1, "sure": "잘 모름"}
    if "known" in props:
        return {"known": "일반적으로 그렇게 말한다."}
    if "second" in props:
        return {"first": "", "second": "", "verdict": "다른 사실"}
    if "goal" in props:
        return {"asks": "", "goal": 0}
    if "compare" in props:
        return {"compare": "", "verdict": "같음"}
    if "results" in props and "fixed" in props["results"]["items"]["properties"]:
        n = props["results"]["minItems"]
        return {"results": [{"check": "", "verdict": "고쳐야 함", "fixed": "고친 설명"}] + [{"check": "", "verdict": "문제없음", "fixed": ""}] * (n - 1)}
    if "results" in props and "fact" in props["results"]["items"]["properties"]:
        return {"results": [{"fact": "", "verdict": "틀린 생각"}] * props["results"]["minItems"]}
    if "results" in props:
        one = props["results"]["items"]["properties"]
        n = props["results"]["minItems"]
        return {"results": [{"missing": "없음", "work": "", "answer": "a"} if "missing" in one
                            else {"reason": "", "verdict": "문제없음"}] * n}
    if "steps" in props:
        fake_llm.plan_prompt = user
        return {"diagnosis": "d", "focus": [{"concept": "c", "explanation": "e"}], "steps": [
            {"title": "t", "minutes": 5, "activity": "a", "teacher_talk": "k"}],
            "tasks": [{"question": "q", "hint": "h", "answer": "a"}]}
    return {"concepts": [{"name": "광합성", "description": "설명"}], "objectives": ["광합성을 설명할 수 있다"]}


fake_llm.n = 0


class TaskTest(unittest.TestCase):
    """학생은 보강과제 종이만 본다. 재료가 빠진 과제를 가려야 한다."""

    def gap(self, question, hint="", answer="a"):
        return generate._task_gap({"question": question, "hint": hint, "answer": answer})

    def test_particle_after_blank_hides_ending(self):
        self.assertEqual(generate._hide_ending("가운데 값을 (      )라고 하고 (      )를 쓴다. (보기)를 본다."),
                         "가운데 값을 (      )(이)라고 하고 (      )을(를) 쓴다. (보기)를 본다.")

    def test_half_of_a_pair_is_not_accepted(self):
        raw = {"question": "위험성평가에서 참여가 가장 중요한 두 부류는 누구인가?", "explanation": "두 부류의 참여가 중요해요.",
               "misconceptions": [{"answer": "사업주", "reason": "총괄하는 사람이 가장 중요하다고 생각했다."}],
               "answer": "관리감독자와 현장 근로자", "accepted": ["관리감독자", "현장 근로자", "관리감독자, 현장근로자"]}
        self.assertEqual(generate.build_item("short", raw, random.Random(1))["accepted"], ["관리감독자, 현장근로자"])

    def test_hint_spells_the_answer(self):
        q = "1170년에 일어나 고려를 전기와 후기로 나누는 사건은 무엇인가요?"
        self.assertTrue(self.gap(q, "무신들이 일으킨 정변이라는 뜻입니다.", "무신정변"))
        self.assertFalse(self.gap(q, "군인들이 권력을 잡은 사건입니다.", "무신정변"))

    def test_missing_material(self):
        for q in ("다음 리스트에서 인덱스 1번이 가리키는 숫자는 무엇인가요?", "다음 코드의 실행 결과로 나오는 숫자를 쓰세요.",
                  "다음 문장이 왜 틀렸는지 이유를 써보세요.", "다음 빈칸에 들어갈 알맞은 말을 쓰세요. (현재완료의 형태)", ""):
            self.assertTrue(self.gap(q), q)
        self.assertTrue(self.gap("알맞은 것은 무엇인가요?\n1. 농사직설\n2. 측우기"))
        self.assertTrue(self.gap("중복되는 해를 무엇이라고 하나요?", "자료 1의 '4. 중근' 부분을 읽어보세요."))

    def test_answer_shown(self):
        self.assertTrue(self.gap("코랩을 쓰려면 무엇이 필요한가요?", "구글 계정으로 써요", "구글 계정"))
        self.assertTrue(self.gap("자격루는 스스로 시각을 알리는 물시계이다. 무엇인가요?", "", "자격루"))
        self.assertEqual(self.gap("빈칸에 '시점' 또는 '기간'을 쓰세요.\nsince 뒤에는 (      )이 온다.", "언제부터인지 떠올려요.", "시점"), "")

    def test_retry_changes_sampling(self):
        """되풀이로 끊긴 답은 온도를 바꾸어 다시 받는다."""
        import httpx
        seen = []

        def call(_messages, _schema, temperature, _attempt=0):
            seen.append(temperature)
            if len(seen) == 1:
                req = httpx.Request("POST", "http://x")
                raise httpx.HTTPStatusError("500", request=req, response=httpx.Response(500, text="token repeat limit reached", request=req))
            return '{"a": 1}'
        with patch.object(llm, "_ollama", call), patch.object(llm.config, "PROVIDER", "ollama"):
            self.assertEqual(llm.chat_json("", "", {}, 0), {"a": 1})
        self.assertGreater(seen[1], seen[0])

    def test_untaught(self):
        item = {"question": "이름을 바꾸면 바뀐 이름이 된다.", "choices": [], "answer": "O"}
        with patch.object(llm, "chat_json", lambda *a, **k: {"why": "", "verdict": "배우지 않아도 풀림"}):
            self.assertIn("배우지 않아도", generate._untaught(item, {"grade": "", "subject": ""}))

    def test_complete(self):
        for q in ("다음 코드의 실행 결과를 쓰세요.\nprint(1 + 2)", "빈칸을 채우세요.\n여름에는 (      )쪽 바다에서 바람이 분다.",
                  "60 m를 10초 동안 달린 학생의 평균 속력은 몇 m/s인가요?", "다음 이차방정식의 해를 구하세요. x² - 5x + 6 = 0"):
            self.assertEqual(self.gap(q), "", q)

    def test_only_bad_tasks_are_remade(self):
        good = {"question": "3 + 4 는 얼마인가요?", "hint": "h", "answer": "7"}
        bad = {"question": "다음 코드의 실행 결과를 쓰세요.", "hint": "h", "answer": "6"}
        fresh = {"question": "2 + 2 는 얼마인가요?", "hint": "h", "answer": "4"}

        def model(system, user, schema, temperature=0.4):
            return {"tasks": [dict(fresh)]} if "tasks" in schema["properties"] else fake_llm(system, user, schema)
        with patch.object(llm, "chat_json", model):
            out = generate._sound_tasks([dict(good), dict(bad)], "", "")
        self.assertEqual([(t["question"], t["note"]) for t in out], [(good["question"], ""), (fresh["question"], "")])

    def test_section(self):
        text = "1. 속력\n예제) 100 ÷ 20 = 5 이다.\n\n2. 등속 운동\n속력이 변하지 않는 운동이다."
        self.assertFalse(generate._has_examples(generate._section(text, "속력이 변하지 않는 운동이다.")))
        self.assertTrue(generate._has_examples(generate._section(text, "예제) 100 ÷ 20 = 5 이다.")))


class ExtractTest(unittest.TestCase):
    def test_plain_and_cp949(self):
        self.assertEqual(extract("a.txt", TEXT.encode("cp949"))[0][0]["text"], TEXT)

    def test_split_keeps_every_character(self):
        text = "가나다라마. " * 500
        self.assertEqual("".join("".join(split_text(text, 100)).split()), "".join(text.split()))

    def test_pptx_table_and_docx(self):
        from docx import Document
        from pptx import Presentation
        from pptx.util import Inches
        deck, buf = Presentation(), io.BytesIO()
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.shapes.add_textbox(0, 0, Inches(5), Inches(1)).text_frame.text = TEXT
        slide.shapes.add_table(1, 2, 0, 0, Inches(4), Inches(1)).table.cell(0, 1).text = "표안의글자"
        deck.save(buf)
        page = extract("a.pptx", buf.getvalue())[0][0]
        self.assertIn("표안의글자", page["text"])
        self.assertEqual(page["unit"], "슬라이드")
        doc, buf = Document(), io.BytesIO()
        doc.add_paragraph(TEXT)
        doc.save(buf)
        self.assertIn("엽록체", extract("a.docx", buf.getvalue())[0][0]["text"])

    def test_hwpx(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("Contents/section0.xml", '<s xmlns:hp="u"><hp:p><hp:run><hp:t>' + TEXT + "</hp:t></hp:run></hp:p></s>")
        self.assertIn("기공", extract("a.hwpx", buf.getvalue())[0][0]["text"])

    def test_errors(self):
        for name, data in (("a.exe", b"x"), ("a.pdf", b"broken"), ("a.txt", b" ")):
            with self.assertRaises(ExtractError):
                extract(name, data)


    def test_code_indent_kept(self):
        self.assertEqual(clean("def f(x):\n    return x ** 2\n   그냥   글"), "def f(x):\n    return x ** 2\n그냥 글")

    def test_unwrap_wide_gap(self):
        """줄 간격이 넓고 괄호가 섞인 PDF 도 문장이 이어진다."""
        page = "광종은 쌍기(雙冀)의 건의로 과거제도를 시행하여 왕권을 강\n\n화하였고 호족의 힘을 약하게 만들고자 하였으며 인재를 뽑\n\n았다."
        lines = page.split("\n\n")
        self.assertEqual(unwrap(page + "\n끝 ", frozenset(x.replace(" ", "") for x in lines)).split("\n")[0],
                         "광종은 쌍기(雙冀)의 건의로 과거제도를 시행하여 왕권을 강화하였고 호족의 힘을 약하게 만들고자 하였으며 인재를 뽑았다.")

    def test_side_text(self):
        import pymupdf
        doc = pymupdf.open()
        page = doc.new_page()
        for i in range(6):
            page.insert_text((60, 100 + i * 20), f"Body line {i} explains how the safety sign is painted.")
        page.insert_text((560, 200), "Chapter Side Title", rotate=270)
        text = extract("a.pdf", doc.tobytes())[0][0]["text"]
        self.assertNotIn("Side", text)
        self.assertEqual(text.count("Body line"), 6)

    def test_private_symbols(self):
        text = "산업안전보건법은 \ue0be사업주\ue0bf의 의무를 정한다. X \uf0ae Y 이면 X 가 Y 를 결정한다고 한다."
        self.assertEqual(extract("a.txt", text.encode())[0][0]["text"],
                         "산업안전보건법은 사업주의 의무를 정한다. X → Y 이면 X 가 Y 를 결정한다고 한다.")

    def test_radical_forms(self):
        text = "\u2fbc麗史는 조선 초기에 편찬된 고려의 역사책이며 여러 차례 고쳐 쓴 끝에 완성되었다고 한다."
        self.assertTrue(extract("a.txt", text.encode())[0][0]["text"].startswith("高麗史는"))

    def test_symbol_bullet(self):
        self.assertEqual(clean("\uf06e 정규화의 뜻\n  \uf0a7이상 현상"), "• 정규화의 뜻\n• 이상 현상")

    def test_unwrap(self):
        page = ("광합성은 식물이 빛에너지를 이용하여 이산화 탄소와 물로\n포도당을 만드는 과정이다.\n"
                "• 엽록체에서 일어나는 과정이며 초록색 색소가 들어 있는\n• 다음 항목")
        self.assertEqual(unwrap(page).split("\n"), [
            "광합성은 식물이 빛에너지를 이용하여 이산화 탄소와 물로 포도당을 만드는 과정이다.",
            "• 엽록체에서 일어나는 과정이며 초록색 색소가 들어 있는", "• 다음 항목"])

    def test_office_math(self):
        from xml.etree import ElementTree
        xml = ('<m:oMath xmlns:m="u"><m:r><m:t>x=</m:t></m:r><m:f><m:num><m:r><m:t>1</m:t></m:r></m:num>'
               '<m:den><m:rad><m:deg/><m:e><m:r><m:t>2</m:t></m:r></m:e></m:rad></m:den></m:f>'
               '<m:sSup><m:e><m:r><m:t>y</m:t></m:r></m:e><m:sup><m:r><m:t>3</m:t></m:r></m:sup></m:sSup></m:oMath>')
        self.assertEqual(_math(ElementTree.fromstring(xml)), "x=(1)/(√(2))y^(3)")

    def test_picture_slides_are_reported(self):
        from pptx import Presentation
        from pptx.util import Inches
        deck, buf = Presentation(), io.BytesIO()
        deck.slides.add_slide(deck.slide_layouts[6])
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.shapes.add_textbox(0, 0, Inches(5), Inches(1)).text_frame.text = TEXT
        deck.save(buf)
        pages, notice = extract("a.pptx", buf.getvalue())
        self.assertEqual(pages[0]["no"], 2)
        self.assertIn("1개 슬라이드(1)", notice)


class LogicTest(unittest.TestCase):
    def test_answers_with_numbers(self):
        self.assertFalse(same_answer("-2", "2"))
        self.assertFalse(same_answer("x = −2", "x=2"))
        self.assertTrue(same_answer("x = −2", "-2"))
        self.assertTrue(same_answer("엽록체입니다", "엽록체"))
        self.assertEqual(similar("x+2=5의 해는?", "x+3=5의 해는?"), 0)

    def test_tidy(self):
        self.assertEqual(generate._tidy("**기화**는 2**3 이다"), "기화는 2**3 이다")
        self.assertEqual(generate._tidy(r"$x^2 \times \frac{1}{2}$"), "x² × (1)/(2)")

    def test_leaked_answer(self):
        wrong = ["근의 공식을 이용한 풀이", "중근을 이용한 풀이"]
        self.assertTrue(generate._leaks("두 일차식의 곱으로 인수분해하여 푸는 방법은?", "인수분해를 이용한 풀이", wrong))
        self.assertFalse(generate._leaks("이산화 탄소 농도가 높아질 때 광합성량은?", "농도가 높아질수록 증가한다", ["농도가 높아질수록 감소한다"]))

    def test_example_material(self):
        self.assertTrue(generate._has_examples("예제) x²-5x+6=0 을 풀면 x=2"))
        self.assertFalse(generate._has_examples(TEXT))

    def test_decimal_choices_kept(self):
        raw = fake_llm("", "", generate.SCHEMAS["choice"])
        raw["correct"] = "1.5"
        raw["wrong"][0]["text"] = "2) 핵"
        item = generate.build_item("choice", raw, random.Random(1))
        self.assertIn("1.5", item["choices"])
        self.assertIn("핵", item["choices"])

    def test_true_belief_is_flagged(self):
        item = generate.build_item("choice", fake_llm("", "", generate.SCHEMAS["choice"]), random.Random(1))
        item["type"] = "choice"
        answer = {"results": [{"fact": "", "verdict": "틀린 생각"}] * 3 + [{"fact": "", "verdict": "맞는 말이라 오답의 까닭이 못 된다"}]}
        for leads, flagged in (("이 오답을 고르지 않는다", True), ("이 오답을 고른다", False)):
            model = lambda _s, _u, schema, **_k: answer if "results" in schema["properties"] else {"think": "", "verdict": leads}
            with patch.object(llm, "chat_json", model):
                self.assertEqual(item["misconceptions"][3]["reason"] in generate._beliefs(item, "자료"), flagged)

    def test_belief_repeating_a_true_statement(self):
        says = "애트리뷰트들 간의 종속성을 분석하여 하나의 릴레이션을 분해하는 과정을 정규화라고 한다."
        self.assertTrue(generate._repeats(says, "릴레이션을 분해하는 과정 자체가 정규화라고 생각했다."))
        self.assertFalse(generate._repeats(says, "릴레이션을 분해하는 과정은 정규화가 아니라고 생각했다."))

    def test_example_material_every_type(self):
        """풀이 예제가 있는 자료에서 네 유형이 모두 끝까지 만들어지는지 본다."""
        text = "이차방정식은 인수분해로 풀 수 있다.\n예제) x²-5x+6=0 을 풀면 x=2 또는 x=3 이다.\n두 해가 같으면 중근이라고 한다."
        asked = []

        def model(_system, user, schema, temperature=0.4):
            props = schema["properties"]
            if {"known", "compare", "sure"} & set(props):
                return fake_llm(_system, user, schema)
            asked.append("work" in props)
            if "sentences" in props:
                return {"sentences": [{"claim": "x=1", "relation": "어긋남"}]}
            if "results" in props:
                return fake_llm("", "", schema)
            if "verdict" in props:
                return {"check": "", "why": "", "verdict": "문제없음" if "check" in props else "배워야 풀 수 있음"}
            if "correct_numbers" in props:
                return {"reason": "", "correct_numbers": []}
            if "reason" in props:
                return {"reason": "", "answer": "O" if "enum" in props["answer"] else "7"}
            wrong = [{"answer": "9", "reason": "부호를 거꾸로 생각했다."}]
            return {"question": "x²-49=0 의 양수인 해는 7이다." if "misconception" in props else "x²-49=0 의 양수인 해를 구하면?",
                    "correct": "7", "wrong": [{"text": str(n), "reason": "부호를 거꾸로 생각했다."} for n in range(1, 5)],
                    "answer": "O" if "misconception" in props else "7", "accepted": [], "explanation": "7²=49예요.",
                    "misconception": "49의 제곱근을 거꾸로 생각했다.", "misconceptions": wrong, "rubric": [{"criterion": "해를 썼다", "points": 5}]}
        index = Index([{"id": 1, "file": "a", "no": 1, "unit": "쪽", "text": text}])
        lesson = {"title": "t", "subject": "수학", "grade": "중3"}
        for kind in generate.TYPES:
            with patch.object(llm, "chat_json", model):
                item = generate.make_item(index, lesson, {"type": kind, "difficulty": "중", "objective": "해를 구할 수 있다"}, [])
            self.assertEqual(bool(item["notes"]), kind == "choice")  # 객관식만 다시 풀기 답이 달라 표시된다.
        self.assertTrue(any(asked))

    def test_repeated_words_in_options(self):
        self.assertTrue(generate._repeated(["데이터를 수집하여 정보를 찾기 위해서", "웹 자원을 컴퓨터가 이해하기 위해서", "목소리를 정확하게 인식하기 위해서",
                                            "상황에 맞는 행동을 하기 위해서", "언어를 서로 번역하기 위해서"]))
        self.assertTrue(generate._repeated(["데이터의 특성을 미리 파악해 놓을 수 있다", "데이터를 미리 모아 놓을 수 있다", "데이터를 미리 모아 놓을 수 없다",
                                            "데이터를 정답과 함께 모아 놓을 수 있다", "데이터를 규칙으로 분류해 놓을 수 있다"]))
        self.assertFalse(generate._repeated(["증산 작용", "광합성 작용", "호흡 작용", "소화 작용", "배설 작용"]))
        self.assertFalse(generate._repeated(["빛의 세기가 강하다", "온도가 매우 낮다", "물이 거의 없다", "기공이 모두 닫힌다", "잎이 아주 크다"]))

    def test_reordered_option_is_duplicate(self):
        raw = fake_llm("", "", generate.SCHEMAS["choice"])
        raw["wrong"][0]["text"], raw["wrong"][1]["text"] = "x=2 또는 x=-3", "x=-3 또는 x=2"
        with self.assertRaises(ValueError):
            generate.build_item("choice", raw, random.Random(0))
        self.assertEqual(generate._tidy_reason("부호를 잘못 계산했다고 생각했다."), "부호를 잘못 계산했다.")
        self.assertEqual(generate._tidy_reason("부호를 잘못 계산하여 x=2가 해라고 생각했다."), "부호를 잘못 계산하여 x=2가 해라고 생각했다.")

    def test_duplicate_is_dropped_before_checking(self):
        index = Index([{"id": 1, "file": "a", "no": 1, "unit": "쪽", "text": TEXT}])
        lesson, slot = {"title": "t", "subject": "", "grade": ""}, {"type": "choice", "difficulty": "하", "objective": "광합성"}
        first, prompts = None, []

        def model(system, user, schema, temperature=0.4):
            out = fake_llm(system, user, schema, temperature)
            if "correct" in schema["properties"]:
                prompts.append(user)
                if len(prompts) == 1:
                    out["question"] = first["question"]  # 이미 낸 문항을 또 만든다.
            else:
                self.assertGreater(len(prompts), 1)  # 중복 문항은 확인까지 가지 않는다.
            return out
        with patch.object(llm, "chat_json", fake_llm):
            first = generate.make_item(index, lesson, slot, [])
        with patch.object(llm, "chat_json", model):
            second = generate.make_item(index, lesson, slot, [first])
        self.assertEqual((len(prompts), second["notes"]), (2, []))
        self.assertIn(first["question"], prompts[0])
        self.assertIn("비슷합니다", prompts[1])

    def test_wrong_premise_is_flagged(self):
        index = Index([{"id": 1, "file": "a", "no": 1, "unit": "쪽", "text": TEXT}])

        def model(system, user, schema, temperature=0.4):
            if "check" in schema["properties"]:
                return {"check": "열 살부터는 10년 동안과 다르다.", "verdict": "잘못됨"}
            return fake_llm(system, user, schema, temperature)
        with patch.object(llm, "chat_json", model):
            item = generate.make_item(index, {"title": "t", "subject": "", "grade": ""},
                                      {"type": "choice", "difficulty": "하", "objective": "광합성"}, [])
        self.assertIn("10년 동안과 다르다", item["notes"][0])

    def test_schema_for_external_api(self):
        self.assertNotIn("minLength", str(llm._portable(generate._obj(reason=generate.REASON))))

    def test_utf16_and_thin_file(self):
        self.assertIn("광합성", extract("a.txt", TEXT.encode("utf-16"))[0][0]["text"])
        with self.assertRaisesRegex(ExtractError, "자뿐"):
            extract("a.txt", "광합성은 식물이 하는 일이다.".encode())

    def test_guide_sentences_skipped(self):
        pages = [{"id": 1, "file": "a", "no": 1, "unit": "쪽", "text": "앙상블 모델을 배웁니다.\n코랩 사용법을 배웁니다.\n트리 여러 개를 합치는 모델이 있다."},
                 {"id": 2, "file": "a", "no": 2, "unit": "쪽", "text": "인공지능은 사람처럼 학습하고 추론하는 시스템을 만드는 기술이다."}]
        index = Index(pages)
        self.assertEqual([s["page_id"] for s in index.sentences], [2])
        self.assertEqual(len(index.around(index.chunks[1])), 2)

    def test_repeated_header_is_not_evidence(self):
        pages = [{"id": i, "file": "a", "no": i, "unit": "쪽", "text": f"머신러닝 강의 자료입니다.\n{i}번째 내용은 서로 다른 설명이다."} for i in range(1, 6)]
        self.assertFalse([s for s in Index(pages).sentences if "강의 자료" in s["text"]])

    def test_slots(self):
        slots = generate.make_slots(["가", "나"], {"choice": 5, "ox": 3, "essay": 2}, {"하": 3, "중": 5, "상": 2})
        self.assertEqual(len(slots), 10)
        count = {lv: sum(s["difficulty"] == lv for s in slots) for lv in generate.LEVELS}
        self.assertEqual(count, {"하": 3, "중": 5, "상": 2})
        self.assertEqual(sum(s["objective"] == "가" for s in slots), 5)

    def test_slots_zero_ratio(self):
        slots = generate.make_slots(["가"], {"choice": 3}, {"하": 0, "중": 1, "상": 0})
        self.assertEqual({s["difficulty"] for s in slots}, {"중"})

    def test_shuffle_keeps_answer_and_reasons(self):
        raw = fake_llm("", "", generate.SCHEMAS["choice"])
        for seed in range(30):
            item = generate.build_item("choice", raw, random.Random(seed))
            self.assertEqual(item["choices"][item["answer"]], "엽록체")
            for m in item["misconceptions"]:
                self.assertEqual(m["reason"], item["choices"][int(m["answer"]) - 1] + " 쪽이라고 생각했다.")

    def test_duplicate_choices_rejected(self):
        raw = fake_llm("", "", generate.SCHEMAS["choice"])
        raw["wrong"][0]["text"] = "엽록체"
        with self.assertRaises(ValueError):
            generate.build_item("choice", raw, random.Random(0))

    def test_pick_uses_each_sentence_once(self):
        index = Index([{"id": 1, "file": "a", "no": 1, "unit": "쪽", "text": "1. 증산 작용\n" + TEXT}])
        used = set()
        for _ in range(3):
            used.add(index.pick("증산 작용을 설명할 수 있다", used)["text"])
        self.assertEqual(used, set(TEXT.split("\n")))
        self.assertTrue(index.pick("증산", used | {"1. 증산 작용"})["text"])

    def test_bad_forms_rejected(self):
        bad = [("ox", {"question": "산소가 나오는가?", "answer": "O"}),
               ("choice", {"question": "기체는? A) 산소 B) 물 C) 흙"}),
               ("short", {"question": "산소를 무엇이라 하는가?", "answer": "산소"}),
               ("short", {"question": "이 기체는 무엇인가?", "answer": "가" * 40}),
               ("essay", {"question": "까닭을 설명하시오.", "rubric": [{"criterion": "가", "points": 2}]})]
        for kind, raw in bad:
            with self.assertRaises(ValueError):
                generate._check_form(kind, raw)


def form_raw(right, wrong):
    line = lambda kind, i: {"text": f"{kind} {'가나다라마'[i]} 설명이다.", "reason": f"{kind} {'가나다라마'[i]} 때문이라고 생각했다."}
    return {"topic": "광합성", "explanation": "거짓인 설명은 까닭이 달라요.",
            "true_ones": [line("참", i) for i in range(right)], "false_ones": [line("거짓", i) for i in range(wrong)]}


class FormTest(unittest.TestCase):
    """부정형과 합답형은 정답을 프로그램이 정한다. 섞어도 참·거짓과 맞아야 한다."""

    def test_combo_answer_matches_truth(self):
        for seed in range(60):
            right = 1 + seed % 2
            item = generate.build_form("combo", form_raw(right, 3 - right), random.Random(seed))
            lines = dict(x.split(". ", 1) for x in item["question"].split("<보기>\n")[1].splitlines())
            truth = ", ".join(k for k in "ㄱㄴㄷ" if lines[k].startswith("참"))
            self.assertEqual(item["choices"][item["answer"]], truth)
            self.assertEqual(len(set(item["choices"])), 5)
            self.assertEqual({int(m["answer"]) - 1 for m in item["misconceptions"]}, set(range(5)) - {item["answer"]})
            for m in item["misconceptions"]:  # 까닭은 그 보기가 실제로 틀리게 본 문장의 것이다.
                letter, reason = m["reason"].split(": ", 1)
                self.assertNotEqual(letter in item["choices"][int(m["answer"]) - 1], letter in truth)
                self.assertTrue(reason.startswith(lines[letter][:4].strip()))

    def test_not_form(self):
        for seed in range(20):
            item = generate.build_form("not", form_raw(4, 1), random.Random(seed))
            self.assertTrue(item["choices"][item["answer"]].startswith("거짓"))
            self.assertEqual(len(item["misconceptions"]), 4)

    def test_bad_forms(self):
        same, label = form_raw(4, 1), form_raw(4, 1)
        same["true_ones"][0]["text"] = same["true_ones"][1]["text"]
        label["explanation"] = "ㄱ은 자료와 달라서 틀려요."
        for raw in (same, label, form_raw(3, 1)):
            with self.assertRaises(ValueError):
                generate.build_form("not", raw, random.Random(0))

    def test_slots_mix_forms(self):
        slots = generate.make_slots(["가"], {"choice": 5, "ox": 2}, {"중": 1}, True)
        self.assertEqual([s["form"] for s in slots], ["basic", "combo", "basic", "not", "basic", "basic", "basic"])

    def test_make_and_fall_back(self):
        index = Index([{"id": 1, "file": "a", "no": 1, "unit": "쪽", "text": TEXT}])
        lesson, slot = {"title": "t", "subject": "", "grade": ""}, {"type": "choice", "difficulty": "중", "objective": "광합성", "form": "combo"}

        def model(wrong_judge):
            def call(system, user, schema, temperature=0.4):
                props = schema["properties"]
                if "true_ones" in props:
                    return form_raw(props["true_ones"]["minItems"], props["false_ones"]["minItems"])
                if "results" in props and "자료로 알 수 없음" in str(props):
                    texts = [x for x in user.split("[문장]\n")[1].splitlines() if x[:1].isdigit()]
                    return {"results": [{"reason": "", "verdict": "틀림" if wrong_judge or "거짓" in t else "맞음"} for t in texts]}
                return fake_llm(system, user, schema)
            return call
        with patch.object(llm, "chat_json", model(False)):
            item = generate.make_item(index, lesson, slot, [])
        self.assertEqual((item["form"], item["notes"], "lines" in item, "beliefs" in item), ("combo", [], False, False))
        with patch.object(llm, "chat_json", model(True)):  # 세 번 걸리면 기본형으로 만든다.
            item = generate.make_item(index, lesson, slot, [])
        self.assertEqual((item.get("form"), item["notes"]), (None, []))


def book(*sheets):
    from openpyxl import Workbook
    wb, buf = Workbook(), io.BytesIO()
    wb.remove(wb.active)
    for rows in sheets:
        ws = wb.create_sheet()
        for row in rows:
            ws.append(row)
    wb.save(buf)
    return buf.getvalue()


class GoalTest(unittest.TestCase):
    def test_same_knowledge_in_other_words(self):
        index = Index([{"id": 1, "file": "a", "no": 1, "unit": "쪽", "text": TEXT}])
        old, new = ({"type": "ox", "question": q, "choices": [], "answer": "O"} for q in ("광합성은 엽록체에서 일어난다.", "엽록체에서 광합성은 일어나지 않는다."))
        for verdict, found in (("같은 사실", True), ("다른 사실", False)):
            with patch.object(llm, "chat_json", lambda *a, **k: {"first": "", "second": "", "verdict": verdict}):
                self.assertEqual(bool(generate._again(index, new, [old])), found)
        with patch.object(llm, "chat_json", side_effect=AssertionError):
            self.assertEqual(generate._again(index, new, []), "")
            words = [{"type": "short", "question": q, "choices": [], "answer": "상관관계"} for q in ("함께 변하는 관계는?", "기온과 매출의 관계는?")]
            self.assertIn("정답이 같습니다", generate._again(index, words[0], words[1:]))

    def test_item_is_tagged_with_the_goal_it_measures(self):
        item = {"question": "잎에서 물이 나가는 현상은?", "choices": [], "answer": "증산 작용"}
        for goal, want in ((2, "증산"), (1, "광합성"), (0, "광합성"), (9, "광합성")):
            with patch.object(llm, "chat_json", lambda *a, **k: {"asks": "", "goal": goal}):
                self.assertEqual(generate._goal(item, {"objectives": ["광합성", "증산"]}, "광합성"), want)
        with patch.object(llm, "chat_json", side_effect=AssertionError):
            self.assertEqual(generate._goal(item, {"objectives": ["광합성", "증산"]}, "직접 적은 목표"), "직접 적은 목표")


class RosterTest(unittest.TestCase):
    WANT = ["1 김민수", "2 이서연", "3 남궁민"]

    def test_excel(self):
        rows = [["2학년 3반 출석부"], ["담임", "박교사"], [], ["번호", "성 명", "성별", "1일"], [2, "이서연", "여", "/"],
                [1.0, "김 민 수", "남", None], [3, "남궁민", "남", None], [None, "합계", 3, None]]
        self.assertEqual(roster.read("a.xlsx", book(rows, rows)), self.WANT)

    def test_two_columns(self):
        rows = [["번호", "이름", "비고", "번호", "이름", "비고"], [1, "김민수", "", 3, "남궁민", ""], [2, "이서연", "", None, None, ""]]
        self.assertEqual(roster.read("a.xlsx", book(rows)), self.WANT)

    def test_university(self):
        rows = [["순번", "학과", "학번", "이름"], [1, "컴퓨터공학과", 20241234, "이서연"], [2, "컴퓨터공학과", 20231111, "Nguyen Van An"]]
        self.assertEqual(roster.read("a.xlsx", book(rows)), ["20231111 Nguyen Van An", "20241234 이서연"])

    def test_text_forms(self):
        for name, text in (("a.csv", "번호,이름\n1,김민수\n2,이서연\n3,남궁민"), ("a.txt", "1. 김민수\n2. 이서연\n3. 남궁민"),
                           ("a.txt", "출석부\n번호\n이름\n비고\n1\n김민수\n2\n이서연\n전출\n3\n남궁민"),
                           ("a.xls", "<table><tr><th>번호</th><th>이름</th></tr><tr><td>1</td><td>김민수</td></tr>"
                                     "<tr><td>2</td><td>이서연</td></tr><tr><td>3</td><td>남궁민</td></tr></table>")):
            for enc in ("utf-8", "cp949"):
                self.assertEqual(roster.read(name, text.encode(enc)), self.WANT, text)
        self.assertEqual(roster.read("a.txt", "김민수\n이서연".encode()), ["김민수", "이서연"])

    def test_docx_and_hwpx(self):
        from docx import Document
        doc, buf = Document(), io.BytesIO()
        table = doc.add_table(0, 3)
        for row in (["번호", "이름", "비고"], ["1", "김민수", ""], ["2", "이서연", ""], ["3", "남궁민", ""]):
            for cell, text in zip(table.add_row().cells, row):
                cell.text = text
        doc.save(buf)
        self.assertEqual(roster.read("a.docx", buf.getvalue()), self.WANT)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("Contents/section0.xml", "<s>" + "".join(f"<p><t>{t}</t></p>" for t in
                        ("번호", "이름", "비고", "1", "김민수", "2", "이서연", "3", "남궁민")) + "</s>")
        self.assertEqual(roster.read("a.hwpx", buf.getvalue()), self.WANT)

    def test_errors(self):
        for name, data in (("a.exe", b""), ("a.xlsx", b"x"), ("a.txt", "수업 안내".encode()), ("a.xls", b"\xd0\xcf\x11\xe0")):
            with self.assertRaises(ExtractError):
                roster.read(name, data)

    def test_api(self):
        with TestClient(app, base_url="http://localhost") as c:
            r = c.post("/api/rosters/read", files={"file": ("3반.csv", "번호,이름\n1,김민수".encode())}).json()
            self.assertEqual(r, {"name": "3반", "students": ["1 김민수"]})
            self.assertEqual(c.get("/api/rosters").json(), [])  # 읽기만으로는 저장하지 않는다.
            c.put("/api/rosters", json=r)
            c.put("/api/rosters", json=r)
            self.assertEqual(c.get("/api/rosters").json(), [r])
            self.assertEqual(c.put("/api/rosters", json={"name": "a", "students": []}).status_code, 422)
            c.delete("/api/rosters", params={"name": "3반"})
            self.assertEqual(c.get("/api/rosters").json(), [])


class CleanSourceTest(unittest.TestCase):
    """실제 강의 PDF 에서 나온 문제들."""

    def test_word_cut_at_line_end(self):
        pages = [f"두 자료의 분{SEAM}포를 본다. 결과{SEAM}를 나타내고 연료로{SEAM}사용된다", "분포는 여러 모양이다."]
        self.assertEqual(_mend(pages)[0], "두 자료의 분포를 본다. 결과를 나타내고 연료로 사용된다")

    def test_page_numbers(self):
        self.assertEqual(_drop_page_numbers(["가나다\n\n   4", "라마바 5\n6", "표지", "사아\n 7"]), ["가나다", "라마바 5", "표지", "사아"])
        self.assertEqual(_drop_page_numbers(["답은\n4", "가", "나"]), ["답은\n4", "가", "나"])

    def test_headings_and_references(self):
        self.assertFalse(_complete("1 상속(Inheritance)의 개요"))
        self.assertTrue(_complete("광합성은 엽록체에서 일어나요."))
        self.assertEqual(len(_sentences("이 방법은 Kim et al. (1997)이 처음으로 제안하였다.")), 1)
        text = TEXT + "\n참고문헌 (References)\nBooch, G. The unified modeling language user guide for everyone."
        index = Index([{"id": 1, "file": "a", "no": 1, "unit": "쪽", "text": text}])
        self.assertFalse(any("Booch" in s["text"] for s in index.sentences))


class QualityTest(unittest.TestCase):
    """실제 자료로 만든 평가지에서 나온 문제들."""

    def test_hard_item_needs_a_situation(self):
        short, long = {"question": "상자그림의 위쪽 테두리가 나타내는 값은 무엇인가?"}, {"question": "어느 반의 점수를 상자그림으로 그렸더니 상자가 아래쪽으로 치우치고 위쪽 수염이 매우 길었다. 이 반의 점수 분포를 바르게 설명한 것은?"}
        self.assertTrue(generate._too_plain(short, "상"))
        self.assertFalse(generate._too_plain(short, "중") or generate._too_plain(long, "상"))

    def test_absolute_words_give_the_answer_away(self):
        def raw(first, second):
            line = lambda t: {"text": t, "reason": "반대로 알고 그렇게 생각했다."}
            return {"topic": "평균", "explanation": "흩어진 정도가 달라요.", "true_ones": [line(first), line("표준편차는 흩어진 정도를 나타낸다.")], "false_ones": [line(second)]}
        with self.assertRaises(ValueError):
            generate.build_form("combo", raw("평균은 극단값에 끌려간다.", "평균이 같으면 흩어짐도 항상 같다."), random.Random(1))
        generate.build_form("combo", raw("정규분포는 항상 좌우가 대칭이다.", "평균이 같으면 흩어짐도 항상 같다."), random.Random(1))

    def test_reason_must_be_a_belief(self):
        for text, ok in (("평균과 같다고 생각했다.", True), ("순서를 거꾸로 알고 있다", True), ("결합 순서는 우에서 좌로 진행된다.", False), ("주소가 아니라 값을 가리키는 연산자이다.", False)):
            self.assertEqual(generate._past(text), ok, text)

    def test_fixed_number_carries_over(self):
        plan = {"focus": [], "steps": [{"teacher_talk": "다섯 명의 평균은 21,000원이에요."}, {"teacher_talk": "아까 평균 21,000원보다 121,000원이 커요."}]}
        got = {"results": [{"check": "", "verdict": "고쳐야 함", "fixed": "[1] 다섯 명의 평균은 21,200원이에요."}, {"check": "", "verdict": "문제없음", "fixed": ""}]}
        with patch.object(generate.llm, "chat_json", return_value=got):
            generate._proofread(plan, "자료")
        self.assertEqual([s["teacher_talk"] for s in plan["steps"]], ["다섯 명의 평균은 21,200원이에요.", "아까 평균 21,200원보다 121,000원이 커요."])

    def test_material_against_known_facts(self):
        ox = lambda a: {"type": "ox", "question": "지방은 포만감을 주지 않는다.", "answer": a, "choices": []}
        for answer, verdict, warned in (("O", "반대", True), ("O", "같음", False), ("X", "같음", True), ("X", "반대", False), ("O", "무관함", False)):
            with patch.object(generate.llm, "chat_json", side_effect=[{"known": "지방은 포만감을 준다."}, {"compare": "", "verdict": verdict}]):
                self.assertEqual(bool(generate._doubt(ox(answer), {"grade": "", "subject": "", "title": ""})), warned)

    def test_choice_solved_without_material(self):
        item = {"type": "choice", "question": "허용되는 조건은?", "choices": ["넓다", "좁다", "넓거나 같다"], "answer": 0}
        for number, sure, warned in ((3, "확실함", True), (3, "잘 모름", False), (1, "확실함", False)):
            with patch.object(generate.llm, "chat_json", return_value={"reason": "", "number": number, "sure": sure}):
                self.assertEqual(bool(generate._doubt(item, {"grade": "", "subject": "", "title": ""})), warned)

    def test_only_wrong_sentence_is_negative(self):
        line = lambda t: {"text": t, "reason": "반대로 알고 그렇게 생각했다."}
        def raw(*right):
            return {"topic": "특성 중요도", "explanation": "둘 다 계산할 수 있어요.", "true_ones": [line(t) for t in right], "false_ones": [line("테스트 세트에서는 계산할 수 없다.")]}
        right = ["훈련 세트에서 계산한다.", "횟수를 정할 수 있다.", "결과를 예상할 수 있다."]
        with self.assertRaises(ValueError):
            generate.build_form("not", raw(*right, "당도가 가장 높다."), random.Random(1))
        generate.build_form("not", raw(*right, "순서는 상관이 없다."), random.Random(1))

    def test_question_about_the_material_itself(self):
        for text, bad in (("이 가이드에서 다루는 온톨로지 개발의 범위는 무엇인가?", True), ("이 과정에서 만들어지는 물질은 무엇인가?", False)):
            raw = {"question": text, "correct": "가", "wrong": []}
            if bad:
                self.assertRaises(ValueError, generate._check_form, "choice", raw)
            else:
                generate._check_form("choice", raw)

    def test_address_output_is_not_asked(self):
        code = 'int i = 100, *p;\np = &i;\nprintf("%u", {});'
        for shown, bad in (("p", True), ("&i", True), ("*p", False), ("i", False), ("*p + 1", False)):
            self.assertEqual(generate._prints_address(code.replace("{}", shown)), bad, shown)
        self.assertFalse(generate._prints_address('int a = 3 * b;\nprintf("%u", b);'))

    def test_support_follows_the_written_item(self):
        text = "호출한 환경의 변수 자체는 변경되지 않는다.\n값에 의한 호출은 변수의 복사본을 인자로 전달하는 방식이다."
        index = Index([{"id": 1, "file": "a", "no": 1, "unit": "쪽", "text": text}])
        first, second = index.sentences
        written = "변수의 복사본이 인자로 전달되는 방식은? 값에 의한 호출"
        self.assertIs(index.support(first, index.chunks, written), second)
        self.assertIs(index.support(second, index.chunks, written), second)

    def test_sentence_of_another_objective_waits(self):
        text = "통계 요약값이 같아도 그래프의 차트 모양은 다를 수 있다.\n비율에는 원그래프라는 종류를 고를 때가 많다."
        index = Index([{"id": 1, "file": "a", "no": 1, "unit": "쪽", "text": text}])
        goals = ["그래프의 차트 종류를 고를 수 있다", "통계 요약값이 같아도 그래프의 차트 모양은 다를 수 있음을 안다"]
        self.assertIn("요약값", index.pick(goals[0], set())["text"])
        self.assertIn("원그래프", index.pick(goals[0], set(), goals)["text"])

    def test_same_knowledge_asked_twice(self):
        index = Index([{"id": 1, "file": "a", "no": 1, "unit": "쪽", "text": "상관계수가 높아도 인과관계를 뜻하지 않는다.\n막대그래프는 0부터 시작한다."}])
        first = "두 변수의 상관계수가 매우 높게 나왔을 때 어떻게 해석해야 하는가?"
        self.assertGreater(index.alike(first, "두 변수의 상관계수가 매우 높게 나왔을 때 이 결과가 의미하는 것은?"), 0.42)
        self.assertLess(index.alike(first, "막대그래프의 세로축은 어디에서 시작하는가?"), 0.42)
        self.assertEqual(index.alike("x에 3을 더하면?", "x에 5를 더하면?"), 0)

    def test_short_question_names_what_it_asks(self):
        for text, bad in (("그래프를 그리면 나타나는 이것은 서로 다릅니다. 이것은 무엇인가요?", True), ("두 변수가 함께 움직이는 관계를 무엇이라고 하는가?", False)):
            raw = {"question": text, "answer": "상관"}
            if bad:
                self.assertRaises(ValueError, generate._check_form, "short", raw)
            else:
                generate._check_form("short", raw)

    def test_impossible_example_is_rewritten(self):
        bad, fine = "상관계수가 1이어도 점들이 곡선일 수 있어요.", "막대그래프는 정직하게 그려요."
        plan = {"focus": [{"explanation": fine}], "steps": [{"teacher_talk": bad}]}
        got = [{"meaning": "직선이다", "check": "어긋난다", "verdict": "불가능함"}, {"text": "요약값이 같아도 점들의 모양은 다를 수 있어요."}]
        with patch.object(generate.llm, "chat_json", side_effect=got) as chat:
            generate._sound_numbers(plan, "자료")
        self.assertEqual((chat.call_count, plan["focus"][0]["explanation"]), (2, fine))
        self.assertIn("요약값", plan["steps"][0]["teacher_talk"])

    def test_worksheet_text_is_not_teacher_talk(self):
        copied = "[확인 문제 1] 두 변수는 인과관계인가?\n정답 및 해설: 상관관계."
        fine = "점들이 어떤 모양인지 함께 살펴봐요."
        plan = {"focus": [], "steps": [{"title": "t", "activity": "a", "teacher_talk": copied}, {"title": "t", "activity": "a", "teacher_talk": fine}]}
        with patch.object(generate.llm, "chat_json", return_value={"text": "숫자가 같아도 그림은 달라요."}) as chat:
            generate._voice(plan, "자료")
        self.assertEqual((chat.call_count, [s["teacher_talk"] for s in plan["steps"]]), (1, ["숫자가 같아도 그림은 달라요.", fine]))
        with patch.object(generate.llm, "chat_json", return_value={"results": [{"check": "c", "verdict": "고쳐야 함", "fixed": copied}] * 2}):
            generate._proofread(plan, "자료")
        self.assertEqual(plan["steps"][1]["teacher_talk"], fine)

    def test_tasks_with_same_answer_are_remade(self):
        a, b = ({"question": q, "hint": "h", "answer": "상관관계"} for q in ("함께 변하는 관계의 이름을 쓰시오.", "같이 오르내리는 관계의 이름을 쓰시오."))
        new = {"question": "막대의 길이가 뜻하는 것을 쓰시오.", "hint": "h", "answer": "값의 크기"}
        with patch.object(generate, "_check_tasks", side_effect=lambda t, s: [""] * len(t)), \
                patch.object(generate.llm, "chat_json", return_value={"tasks": [new]}) as chat:
            out = generate._sound_tasks([a, b], "", "")
        self.assertEqual((chat.call_count, [t["answer"] for t in out]), (1, ["상관관계", "값의 크기"]))

    def test_near_copy_of_used_sentence_is_skipped(self):
        text = "극단값이 있을 때는 평균 대신 중앙값을 선택한다.\n극단값이 있을 때는 평균 대신 중앙값을 골라 쓴다.\n상자그림의 가운데 선은 중앙값을 나타내는 선이다.\n정답 및 해설: 중앙값을 쓰는 것이 알맞다."
        index = Index([{"id": 1, "file": "a", "no": 1, "unit": "쪽", "text": text}])
        first = index.pick("극단값과 중앙값", set())["text"]
        self.assertIn("상자그림", index.pick("극단값과 중앙값", {first})["text"])


class ExamTest(unittest.TestCase):
    ITEMS = [{"type": "choice", "question": "광합성이 일어나는 곳은?", "choices": ["핵", "엽록체"], "answer": 1},
             {"type": "ox", "question": "광합성에는 빛이 필요하다.", "answer": "O"},
             {"type": "short", "question": "초록색 색소는?", "answer": "엽록소", "accepted": ["클로로필"]},
             {"type": "essay", "question": "증산 작용을 설명하시오.", "answer": "물이 수증기로 나간다.", "explanation": "기공에서 나가요.",
              "rubric": [{"criterion": "기공을 썼다", "points": 5}]}]

    def setUp(self):
        exam._tries.clear()
        for p in (patch.object(exam, "serve", lambda: 8030), patch.object(llm, "status", lambda: READY), patch.object(llm, "chat_json", fake_llm)):
            p.start()
            self.addCleanup(p.stop)
        self.t = TestClient(app, base_url="http://localhost")
        self.t.__enter__()
        self.addCleanup(self.t.__exit__, None, None, None)
        self.lid = self.t.post("/api/lessons", files={"files": ("a.txt", TEXT.encode())}, data={"objectives": "광합성"}).json()["id"]
        self.addCleanup(self.t.delete, f"/api/lessons/{self.lid}")
        with db.connect() as con:
            self.sid = con.execute("INSERT INTO qset(lesson_id, title, status, created) VALUES(?,'쪽지시험','done',?)", (self.lid, db.now())).lastrowid
        self.url = f"/api/sets/{self.sid}"
        for room, names in (("3반", ["20241 김하늘", "20242 이바다", "20243 박구름"]), ("4반", ["20251 최나무"])):
            self.t.put("/api/rosters", json={"name": room, "students": names})
            self.addCleanup(self.t.delete, "/api/rosters", params={"name": room})
        self.ids = [str(self.t.post(self.url + "/items/own", json=it).json()["id"]) for it in self.ITEMS]

    def open(self, room="3반", begin=True, **options):
        r = self.t.post(self.url + "/exam", json={"room": room, **options})
        self.assertEqual(r.status_code, 200, r.text)
        if begin:
            self.t.post(self.url + "/exam/begin")
        return self.state()["exam"]["code"]

    def me(self, name, room="3반"):
        return next(p["code"] for p in self.t.get("/api/rosters/codes", params={"name": room}).json()["people"] if p["name"] == name)

    def state(self):
        return self.t.get(self.url).json()

    def enter(self, code, name, status=200, start=True, room="3반"):
        c = TestClient(exam.student_app)
        r = c.post("/api/enter", json={"code": code, "me": name if name.isascii() else self.me(name, room), "start": start})
        self.assertEqual(r.status_code, status, r.text)
        return c if start else r.json()

    def test_points(self):
        self.assertEqual([it["points"] for it in self.state()["items"]], [5, 5, 5, 5])
        self.assertFalse(any(it["pointed"] for it in self.state()["items"]))
        url, ids = self.url + "/points", self.ids
        self.assertEqual(self.t.put(url, json={"points": {ids[0]: 10}}).status_code, 409)
        self.assertEqual(self.t.put(url, json={"points": dict(zip(ids, (0, 1, 1, 1)))}).status_code, 422)
        self.assertEqual(self.t.put(url, json={"points": dict(zip(ids, (20, 20, 20, 40)))}).status_code, 200)
        essay = self.state()["items"][3]
        self.assertEqual((essay["points"], [r["points"] for r in essay["rubric"]]), (40, [40]))
        marks = dict(zip(ids, (1, 1, 0, 0.5)))
        self.t.put(self.url + "/result", json={"students": [{"name": "가", "marks": marks}]})
        from chaeum import report
        self.assertEqual(report.score(marks, self.state()["items"]), 60)
        self.assertIsNone(report.score({ids[0]: 1}, self.state()["items"]))
        # 정답이나 설명만 고치면 배점은 그대로 남는다.
        self.t.put(f"/api/items/{ids[0]}", json={**self.ITEMS[0], "explanation": "잎의 세포에 있다."})
        self.assertEqual(self.state()["items"][0]["points"], 20)
        self.t.put(f"/api/items/{ids[3]}", json={**self.ITEMS[3], "rubric": [{"criterion": "기공", "points": 6}, {"criterion": "수증기", "points": 4}]})
        self.assertEqual(self.state()["items"][3]["points"], 10)
        self.open()
        self.assertEqual(self.t.put(url, json={"points": dict.fromkeys(ids, 5)}).status_code, 409)

    def test_points_split(self):
        for before, total in (((3, 2), 10), ((1, 1, 1), 10), ((2, 2, 1), 7), ((3, 2), 1)):
            item = {"type": "essay", "rubric": [{"points": n} for n in before]}
            points.put(item, total)
            self.assertEqual((sum(r["points"] for r in item["rubric"]), points.of(item)), (total, total))

    def test_student_sees_grading(self):
        """채점이 남은 동안에는 점수를 낼 수 없고, 채점하면 학생 화면이 받는 내용도 바뀐다."""
        code = self.open()
        c = self.enter(code, "20241 김하늘")
        self.assertTrue(all("points" in it and "answer" not in it for it in c.get("/api/exam").json()["items"]))
        c.post("/api/submit", json=self.answers("1", "O", "엽록소", "기공으로 나간다."))
        self.t.post(self.url + "/exam/close")
        self.assertNotIn(self.ids[3], c.get("/api/exam").json()["marks"])
        result = self.state()["result"]
        next(s for s in result["students"] if s["name"] == "20241 김하늘")["marks"][self.ids[3]] = 0.6
        self.t.put(self.url + "/result", json=result)
        self.assertEqual(c.get("/api/exam").json()["marks"][self.ids[3]], 0.6)

    def test_regrade_after_new_answer(self):
        c = self.enter(self.open(), "20241 김하늘")
        c.post("/api/submit", json=self.answers("1", "O", "엽록소", ""))
        self.t.post(self.url + "/exam/close")
        mark = lambda: next(s for s in self.state()["result"]["students"] if s["name"] == "20241 김하늘")["marks"].get(self.ids[2])
        self.state()
        self.assertEqual(mark(), 1)
        self.t.put(f"/api/items/{self.ids[2]}", json={**self.ITEMS[2], "answer": "카로틴", "accepted": []})
        self.assertIsNone(mark())
        self.t.put(f"/api/items/{self.ids[2]}", json={**self.ITEMS[2], "answer": "카로틴", "accepted": ["엽록소"]})
        self.assertEqual(mark(), 1)

    def test_leak_flow(self):
        """찾은 것을 두 문항의 id 로 알리고, 문항을 고치면 사라지며, 새 짝만 다시 묻는다."""
        self.assertTrue(self.state()["leaks"]["checked"] is False)
        a, b = self.state()["items"][:2]
        found = [{"giver": leak.stamp(b), "target": leak.stamp(a), "clue": "빛"}]
        with patch.object(leak, "check", lambda items, known: found):
            got = self.t.post(self.url + "/check").json()
        self.assertEqual(got, {"checked": True, "found": [{"giver": b["id"], "target": a["id"], "clue": "빛"}]})
        self.t.post(self.url + "/leaks/ok", json={"giver": b["id"], "target": a["id"]})
        self.assertEqual(self.state()["leaks"], {"checked": True, "found": []})
        with patch.object(leak, "check", lambda items, known: found):
            self.t.post(self.url + "/check")
        self.t.put(f"/api/items/{b['id']}", json={**self.ITEMS[1], "question": "광합성에는 물이 필요하다."})
        self.assertEqual(self.state()["leaks"], {"checked": False, "found": []})

    def test_leak_pairs(self):
        giver = {"type": "ox", "question": "엽록소는 초록색 색소이다.", "choices": [], "answer": "O"}
        target = {"type": "short", "question": "엽록체에 있는 초록색 물질은?", "choices": [], "answer": "엽록소"}
        self.assertEqual(leak.closeness(giver, target), 1.0)
        self.assertEqual(leak.closeness({**giver, "answer": "X"}, target), 0.0)
        # 낱말만 같고 다른 것을 묻는 문항은 단서가 아니다.
        self.assertEqual(leak.closeness({**giver, "question": "엽록소는 뿌리에 많다."}, {**target, "question": "빛을 받아들이는 물질은?"}), 0.0)
        with patch.object(llm, "chat_json", side_effect=AssertionError):  # 질문이 정답을 그대로 말하면 모델에게 묻지 않는다.
            self.assertEqual(len(leak.check([giver, target], set())), 1)
        giver = {**giver, "type": "choice", "question": "초록색을 띠는 것은?", "choices": ["엽록소는 초록색 색소이다.", "물"], "answer": 0}
        asked = []
        def says(_s, user, *a, **k):
            asked.append(user)
            return {"results": [{"clue": "엽록소는 초록색 색소이다.", "verdict": "알려줌"}]}
        with patch.object(llm, "chat_json", says):
            self.assertEqual([f["giver"] for f in leak.check([giver, target], set())], [leak.stamp(giver)])
            self.assertEqual(leak.check([giver, target], {leak.stamp(giver), leak.stamp(target)}), [])
        self.assertEqual(len(asked), 1)
        with patch.object(llm, "chat_json", lambda *a, **k: {"results": [{"clue": "글에 없는 말을 지어냄", "verdict": "알려줌"}]}):
            self.assertEqual(leak.check([giver, target], set()), [])

    def answers(self, *values):
        return {"answers": dict(zip(self.ids, values))}

    def marks(self, name):
        got = next(s["marks"] for s in self.state()["result"]["students"] if s["name"] == name)
        return [got.get(i) for i in self.ids]

    def test_whole_exam(self):
        code = self.open()
        self.assertEqual(self.t.delete(f"/api/items/{self.ids[0]}").status_code, 409)  # 보는 동안 문항을 바꾸지 못한다.
        a = self.enter(f"{code[:3]} {code[3:]}", "20241 김하늘")
        paper = a.get("/api/exam")
        for hidden in ("answer\"", "explanation", "misconceptions", "rubric", "엽록소", "accepted", "source"):
            self.assertNotIn(hidden, paper.text)
        a.put("/api/answers", json=self.answers("1", "X"))
        self.assertEqual(a.get("/api/exam").json()["answers"], {self.ids[0]: "1", self.ids[1]: "X"})  # 새로고침해도 남는다.
        self.assertEqual(self.marks("20241 김하늘"), [None] * 4)
        a.post("/api/submit", json=self.answers("1", "X", "엽 록소", "잎에서 물이 나간다"))
        self.assertEqual(self.marks("20241 김하늘"), [1, 0, 1, None])
        a.put("/api/answers", json=self.answers("0", "O"))  # 제출한 뒤에는 바뀌지 않는다.
        self.assertEqual(self.marks("20241 김하늘"), [1, 0, 1, None])
        done = a.get("/api/exam").json()
        self.assertEqual((done["submitted"], done["items"]), (True, []))  # 끝나기 전에는 정답을 보내지 않는다.
        self.assertTrue(self.enter(code, "20241 김하늘", start=False)["submitted"])
        b = self.enter(code, "20242 이바다")
        b.put("/api/answers", json=self.answers("0", "", "엽록체"))
        self.t.post(self.url + "/exam/close")
        self.assertEqual(self.marks("20242 이바다"), [0, 0, None, 0])  # 풀던 답을 걷고, 다르게 쓴 단답은 교사가 본다.
        self.enter(code, "20243 박구름", 404)
        self.assertEqual(self.marks("20243 박구름"), [None] * 4)  # 결시한 학생도 채점표에 남는다.
        s = self.state()["result"]
        next(x for x in s["students"] if x["name"] == "20241 김하늘")["marks"][self.ids[3]] = 0.6
        self.t.put(self.url + "/result", json=s)
        shown = a.get("/api/exam").json()
        self.assertEqual((shown["marks"][self.ids[3]], shown["items"][2]["answer"]), (0.6, "엽록소"))
        self.assertEqual(self.t.get(self.url + "/result.xlsx").status_code, 200)
        self.t.post(self.url + "/plans/하")
        self.assertIn("실제로 쓴 오답: '핵' 1명", fake_llm.plan_prompt)
        self.assertNotIn("20242 이바다", fake_llm.plan_prompt)

    def test_late_save_from_teacher_keeps_new_submission(self):
        code = self.open()
        old = self.state()["result"]
        self.enter(code, "20241 김하늘").post("/api/submit", json=self.answers("1", "O"))
        self.t.put(self.url + "/result", json=old)
        self.assertEqual(self.marks("20241 김하늘"), [1, 1, 0, 0])

    def test_personal_code(self):
        code, mine = self.open(minutes=15), self.me("20241 김하늘")
        self.assertRegex(mine, "^[A-HJKMNP-Z2-9]{6}$")
        info = self.enter(code, f"{mine[:3].lower()} {mine[3:]}", start=False)  # 소문자나 띄어쓰기는 상관없다.
        self.assertEqual((info["name"], info["room"], info["count"], info["minutes"], info["going"]), ("20241 김하늘", "3반", 4, 15, False))
        self.assertEqual(self.state()["exam"]["entries"], [])  # 확인만 한 학생은 아직 시작하지 않았다.
        self.enter(code, "20251 최나무", 404, room="4반")
        self.enter(code, "ZZZZZZ", 404)
        old = self.enter(code, "20241 김하늘")
        old.put("/api/answers", json=self.answers("1"))
        started = self.state()["exam"]["entries"][0]["started"]
        new = self.enter(code, "20241 김하늘")  # 기기를 바꾸어도 이어서 풀고, 먼저 쓰던 기기는 나간다.
        self.assertEqual(new.get("/api/exam").json()["answers"], {self.ids[0]: "1"})
        self.assertEqual(old.put("/api/answers", json=self.answers("0")).status_code, 401)
        self.assertEqual([e["started"] for e in self.state()["exam"]["entries"]], [started])

    def test_codes_stay_when_class_changes(self):
        before = self.me("20241 김하늘")
        self.t.put("/api/rosters", json={"name": "3반", "students": ["20241 김하늘", "20244 정바람"]})
        self.assertEqual(self.me("20241 김하늘"), before)
        self.assertEqual(len({before, self.me("20244 정바람")}), 2)
        self.t.post("/api/rosters/codes", params={"name": "3반"})
        self.assertNotEqual(self.me("20241 김하늘"), before)
        self.assertEqual(self.t.get("/api/rosters/codes", params={"name": "없는 반"}).status_code, 404)
        self.assertEqual(self.t.post(self.url + "/exam", json={"room": "없는 반"}).status_code, 422)
        with patch("chaeum.pdf.render", lambda url: url.encode()):
            self.assertIn("view=codes&room=3", self.t.get("/api/rosters/codes.pdf", params={"name": "3반"}).text)

    def test_time_runs_out(self):
        code = self.open(minutes=10)
        a = self.enter(code, "20241 김하늘")
        self.assertLessEqual(a.get("/api/exam").json()["left"], 600)
        a.put("/api/answers", json=self.answers("1"))
        with db.connect() as con:
            con.execute("UPDATE exam SET begun='2020-01-01T00:00:00'")
        self.assertTrue(a.put("/api/answers", json=self.answers("0")).json()["submitted"])
        self.assertEqual(self.marks("20241 김하늘"), [1, 0, 0, 0])
        self.assertFalse(self.state()["exam"]["open"])  # 시간이 다 되면 저절로 끝난다.

    def test_waiting_room(self):
        code = self.open(begin=False, minutes=10)
        a = self.enter(code, "20241 김하늘")
        paper = a.get("/api/exam")
        self.assertTrue(paper.json()["waiting"])
        self.assertNotIn("광합성이 일어나는 곳", paper.text)  # 시작하기 전에는 문항이 보이지 않는다.
        self.assertEqual(a.put("/api/answers", json=self.answers("1")).status_code, 409)
        self.t.post(self.url + "/exam/begin")
        paper = a.get("/api/exam").json()
        self.assertEqual((len(paper["items"]), 590 < paper["left"] <= 600), (4, True))
        self.t.post(self.url + "/exam/more", json={"minutes": 5})
        self.assertGreater(a.put("/api/answers", json=self.answers("1")).json()["left"], 890)

    def test_cancel_before_start(self):
        code = self.open(begin=False)
        a = self.enter(code, "20241 김하늘")
        self.t.post(self.url + "/exam/close")
        self.assertEqual(a.get("/api/exam").status_code, 401)
        self.assertEqual((self.marks("20241 김하늘"), self.state()["exam"]["entries"]), ([None] * 4, []))
        self.open(begin=False)
        self.assertEqual(self.state()["exam"]["begun"], "")

    def test_answer_key_corrected_after_exam(self):
        code = self.open(show=False)
        a = self.enter(code, "20241 김하늘")
        a.post("/api/submit", json=self.answers("0", "O", "초록", "답"))
        self.t.post(self.url + "/exam/close")
        self.assertEqual(a.get("/api/exam").json()["items"], [])  # 정답을 보이지 않기로 한 시험
        self.t.put(self.url + "/result", json=self.state()["result"])
        self.t.put(f"/api/items/{self.ids[0]}", json={**self.ITEMS[0], "answer": 0})
        self.assertEqual(self.marks("20241 김하늘"), [1, 1, None, None])

    def test_seat_can_be_reset(self):
        code = self.open()
        a = self.enter(code, "20241 김하늘")
        a.post("/api/submit", json=self.answers("1"))
        self.t.put(self.url + "/result", json=self.state()["result"])
        self.t.delete(self.url + "/exam/entry", params={"name": "20241 김하늘"})
        self.assertEqual(a.get("/api/exam").status_code, 401)
        self.assertEqual(self.marks("20241 김하늘"), [None] * 4)
        self.enter(code, "20241 김하늘")

    def test_student_server_has_nothing_else(self):
        c = TestClient(exam.student_app)
        for path in ("/api/lessons", self.url, "/app.js", "/index.html", "/docs", "/openapi.json"):
            self.assertEqual(c.get(path).status_code, 404, path)
        self.assertEqual(c.get("/").status_code, 200)

    def test_guessing_codes_is_slowed(self):
        self.open()
        for _ in range(20):
            self.enter("000000", "20241 김하늘", 404)
        self.enter("000000", "20241 김하늘", 429)

    def test_short_answer_written_differently(self):
        item = {"type": "short", "answer": "41,819원", "accepted": []}
        for text, want in (("41819 원.", 1), ("41,819원", 1), ("4,1819원", None), ("  ", 0), (None, None)):
            self.assertEqual(exam.grade(item, text), want, text)
        self.assertIsNone(exam.grade({"type": "short", "answer": "3.5", "accepted": []}, "35"))


    def test_same_name_in_two_classes(self):
        self.t.put("/api/rosters", json={"name": "5반", "students": ["20241 김하늘", "최나무"]})
        self.addCleanup(self.t.delete, "/api/rosters", params={"name": "5반"})
        code = self.open()
        self.enter(code, "20241 김하늘").post("/api/submit", json={"answers": {self.ids[1]: "O"}})
        self.t.post(self.url + "/exam/close")
        self.open(room="5반", begin=False)
        self.assertEqual(self.state()["exam"]["expected"], ["20241 김하늘 (5반)", "최나무"])
        c = self.enter(code, "20241 김하늘", room="5반")
        self.t.post(self.url + "/exam/begin")
        c.post("/api/submit", json={"answers": {self.ids[1]: "X"}})
        marks = {s["name"]: s["marks"].get(self.ids[1]) for s in self.state()["result"]["students"]}
        self.assertEqual((marks["20241 김하늘"], marks["20241 김하늘 (5반)"]), (1, 0))
        self.t.post(self.url + "/exam/close")
        self.open()  # 앞 반이 다시 보아도 이름이 바뀌지 않는다.
        self.assertIn("20241 김하늘", self.state()["exam"]["expected"])
        self.assertEqual(self.t.put(self.url + "/result", json=self.state()["result"]).status_code, 200)

    def test_answers_that_cannot_be_chosen(self):
        c = self.enter(self.open(), "20241 김하늘")
        c.post("/api/submit", json={"answers": {self.ids[0]: "abc", self.ids[1]: "Z"}})
        self.assertEqual(self.state()["exam"]["entries"][0]["answers"][self.ids[0]], "")
        self.t.post(self.url + "/exam/close")
        with db.connect() as con:  # 예전 버전이 저장한 답과 시험 뒤에 없앤 보기
            con.execute("UPDATE entry SET answers=?", (db.dumps({self.ids[0]: "4", self.ids[1]: "O"}),))
        self.assertEqual(exam.common_wrong(self.state()), {})

    def test_class_is_kept_during_exam(self):
        self.open()
        for call in (self.t.delete, lambda url, params: self.t.post(url + "/codes", params=params)):
            self.assertEqual(call("/api/rosters", params={"name": "3반"}).status_code, 409)
        self.assertEqual(self.t.post(self.url + "/exam/more", json={"minutes": 5}).status_code, 409)  # 시간 제한이 없다.
        self.t.post(self.url + "/exam/close")

    def test_other_sites_are_refused(self):
        self.assertEqual(self.t.get("/api/rosters", headers={"host": "evil.example"}).status_code, 403)
        self.assertEqual(self.t.post(self.url + "/exam/close", headers={"origin": "http://evil.example"}).status_code, 403)
        self.assertEqual(self.t.get("/api/rosters", headers={"origin": "http://localhost:8020"}).status_code, 200)

    def test_excel_with_control_characters(self):
        self.t.put(self.url + "/result", json={"students": [{"name": "가\x0b나", "marks": {}}]})
        self.assertEqual(self.t.get(self.url + "/result.xlsx").status_code, 200)


class FixTest(unittest.TestCase):
    def names(self, name, text):
        return roster.read(name, text.encode() if isinstance(text, str) else text)

    def test_roster_order_and_same_names(self):
        self.assertEqual(self.names("a.txt", "김민수\n20101\n이영희\n20102\n박철수\n20103"), ["20101 김민수", "20102 이영희", "20103 박철수"])
        self.assertEqual(self.names("a.txt", "이름\n김민수\n이영희\n김민수"), ["김민수", "이영희", "김민수 (2)"])
        self.assertEqual(self.names("a.csv", "이름,번호,이름,번호\n김민수,1,이영희,2"), ["1 김민수", "2 이영희"])
        self.assertEqual(self.names("a.txt", "번호 이름\n1 김 민 수\n3 남궁 민수"), ["1 김민수", "3 남궁민수"])
        self.assertEqual(self.names("a.csv", "번호,이름\n1,정원\n2,김민수"), ["1 정원", "2 김민수"])

    def test_roster_with_stray_cell(self):
        from openpyxl import Workbook
        book, buf = Workbook(), io.BytesIO()
        for row in (["번호", "이름"], [1, "김민수"], [2, "이영희"]):
            book.active.append(row)
        book.active.cell(200000, 1000, "x")
        book.save(buf)
        began = time.monotonic()
        self.assertEqual(self.names("a.xlsx", buf.getvalue()), ["1 김민수", "2 이영희"])
        self.assertLess(time.monotonic() - began, 5)

    def test_math_text(self):
        plain = generate._plain_math
        self.assertEqual(plain(r"\frac{1}{2}"), "(1)/(2)")
        self.assertEqual(plain("$2^{n+1}$"), "2ⁿ⁺¹")
        self.assertEqual(plain(r"\frac{x^{2}}{2}"), "(x²)/(2)")
        self.assertEqual(plain("The book costs $5 and the pen costs $3."), "The book costs $5 and the pen costs $3.")
        wrong = [{"text": rf"\frac{{1}}{{{n}}}", "reason": "그렇게 계산했다고 생각했다."} for n in (3, 4, 5, 6)]
        item = generate.build_item("choice", {"question": "반을 분수로 나타내면?", "correct": r"\frac{1}{2}", "wrong": wrong, "explanation": "반이에요."}, random.Random(1))
        self.assertEqual(item["choices"][item["answer"]], "(1)/(2)")
        self.assertEqual(generate._hide_ending("(      ) 이하의 수, (      )라고 한다"), "(      ) 이하의 수, (      )(이)라고 한다")

    def test_opposite_words_and_units(self):
        for a, b in (("비대칭", "대칭"), ("불포화지방", "포화지방"), ("5 km", "5 m")):
            self.assertFalse(same_answer(a, b), a)
        self.assertTrue(same_answer("1000", "1,000"))

    def test_contents_page_is_not_the_end(self):
        pages = [{"id": i, "file": "a.pdf", "no": i, "unit": "쪽", "text": f"광합성 {i}단계에서는 식물이 빛에너지를 이용하여 양분을 만든다."} for i in range(1, 11)]
        pages[0]["text"] = "차례\n광합성의 원리 3\n참고문헌 120"
        pages[8]["text"] += "\n참고문헌\n홍길동. 식물의 이해를 돕는 책이다."
        used = {s["page_id"] for s in Index(pages).sentences}
        self.assertIn(5, used)
        self.assertNotIn(10, used)

    def test_leak_does_not_hide_wrong_answer(self):
        with patch.object(llm, "chat_json", fake_llm), patch.object(generate, "_told", lambda *_: generate.LEAK), \
                patch.object(generate, "_solve", lambda *_: "다시 풀었더니 다른 답"):
            item = generate.make_item(Index([{"id": 1, "file": "a", "no": 1, "unit": "쪽", "text": TEXT}]), {"title": "a", "subject": "", "grade": "", "objectives": ["광합성"], "concepts": []},
                                      {"type": "choice", "difficulty": "중", "objective": "광합성", "form": "basic"}, [])
        self.assertIn("다시 풀었더니 다른 답", item["notes"])

    def test_item_is_kept_when_model_stops(self):
        def solve(*_):
            solve.n += 1
            if solve.n > 1:
                raise llm.LLMError("끊김")
            return "다시 풀었더니 다른 답"
        solve.n = 0
        with patch.object(llm, "chat_json", fake_llm), patch.object(generate, "_solve", solve):
            item = generate.make_item(Index([{"id": 1, "file": "a", "no": 1, "unit": "쪽", "text": TEXT}]), {"title": "a", "subject": "", "grade": "", "objectives": ["광합성"], "concepts": []},
                                      {"type": "choice", "difficulty": "중", "objective": "광합성", "form": "basic"}, [])
        self.assertTrue(item["notes"])

    def test_hwpx_gaps_and_docx_cells(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("Contents/section0.xml", '<s xmlns:h="x"><h:p><h:t>광합성은<h:tab/>빛을<h:nbSpace/>써서 양분을 만드는 과정이다. 엽록체에서 일어나며 산소가 함께 나온다.</h:t></h:p></s>')
        self.assertIn("광합성은 빛을 써서", extract("a.hwpx", buf.getvalue())[0][0]["text"])
        from docx import Document
        doc, buf = Document(), io.BytesIO()
        table = doc.add_table(1, 3)
        table.cell(0, 0).merge(table.cell(0, 1)).text = "합친 칸에 적힌 광합성의 정의와 설명"
        table.cell(0, 2).add_table(1, 1).cell(0, 0).text = "안쪽 표에 적힌 엽록체와 엽록소의 설명"
        doc.save(buf)
        text = extract("a.docx", buf.getvalue())[0][0]["text"]
        self.assertEqual(text.count("합친 칸"), 1)
        self.assertIn("안쪽 표", text)

    def test_huge_archive(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("Contents/section0.xml", "0" * 3000)
        with patch("chaeum.extract.MAX_UNPACKED", 1000), self.assertRaisesRegex(ExtractError, "너무 커서"):
            extract("a.hwpx", buf.getvalue())


class ApiTest(unittest.TestCase):
    def test_flow(self):
        with patch.object(llm, "chat_json", fake_llm), patch.object(llm, "status", lambda: READY), \
                TestClient(app, base_url="http://localhost") as c:
            r = c.post("/api/lessons", files={"files": ("광합성.txt", TEXT.encode())}, data={"grade": "중2"})
            lid = r.json()["id"]
            url = f"/api/lessons/{lid}"
            body = {"counts": {"choice": 2}, "mix": {"하": 1, "중": 1, "상": 0}}
            self.assertEqual(c.post(url + "/sets", json=body).status_code, 422)  # 목표 없음
            c.post(url + "/analyze")
            self.assertEqual(c.get(url).json()["objectives"], ["광합성을 설명할 수 있다"])
            sid = c.post(url + "/sets", json=body).json()["id"]
            for _ in range(100):
                s = c.get(f"/api/sets/{sid}").json()
                if s["status"] != "running":
                    break
                time.sleep(0.05)
            self.assertEqual((s["status"], len(s["items"]), s["message"]), ("done", 2, ""))
            self.assertEqual(c.patch(f"/api/sets/{sid}", json={"title": " "}).status_code, 422)
            c.patch(f"/api/sets/{sid}", json={"title": "광합성 쪽지시험"})
            c.patch(url, json={"title": "새 제목", "grade": "", "subject": "과학"})
            s = c.get(f"/api/sets/{sid}").json()
            self.assertEqual((s["title"], s["lesson"]["title"], s["lesson"]["grade"], s["lesson"]["subject"]), ("광합성 쪽지시험", "새 제목", "", "과학"))
            a, b = s["items"]
            self.assertEqual(a["notes"], [])
            self.assertEqual(c.put(f"/api/sets/{sid}/order", json={"ids": [b["id"], a["id"]]}).status_code, 200)
            self.assertEqual(c.put(f"/api/sets/{sid}/order", json={"ids": [a["id"]]}).status_code, 409)
            edit = {"question": "고친 문항", "choices": ["가", "나"], "answer": 5}
            self.assertEqual(c.put(f"/api/items/{a['id']}", json=edit).status_code, 422)
            edit["answer"] = 1
            self.assertEqual(c.put(f"/api/items/{a['id']}", json=edit).status_code, 200)
            marks = {str(a["id"]): 0, str(b["id"]): 1}
            res = {"students": [{"name": "홍길동", "marks": marks}], "cut": {"high": 80, "mid": 50}}
            self.assertEqual(c.put(f"/api/sets/{sid}/result", json=res).status_code, 200)
            plan = c.post(f"/api/sets/{sid}/plans/하").json()
            self.assertTrue(plan["used_result"])
            self.assertEqual((plan["focus"][0]["explanation"], plan["steps"][0]["teacher_talk"]), ("고친 설명", "k"))
            with patch("chaeum.pdf.render", lambda url: url.encode()):
                r = c.get(f"/api/sets/{sid}/pdf", params={"view": "student"})
                self.assertTrue(r.text.endswith(f"/print?set={sid}&view=student"))
                self.assertIn("%EC%8B%9C%ED%97%98%EC%A7%80.pdf", r.headers["content-disposition"])
                for level, code in (("상", 422), ("하", 200)):
                    self.assertEqual(c.get(f"/api/sets/{sid}/pdf", params={"view": "tasks", "level": level}).status_code, code)
            self.assertIn("오답률 100%", fake_llm.plan_prompt)
            self.assertNotIn("홍길동", fake_llm.plan_prompt)
            c.post(f"/api/items/{a['id']}/regenerate")
            s = c.get(f"/api/sets/{sid}").json()
            self.assertNotIn(str(a["id"]), s["result"]["students"][0]["marks"])
            c.delete(url)
            self.assertEqual(c.get(f"/api/sets/{sid}").status_code, 404)

    def test_one_bad_item_does_not_stop_the_set(self):
        real, calls = generate.make_item, []

        def flaky(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise KeyError("beliefs")
            return real(*args, **kwargs)
        with patch.object(llm, "chat_json", fake_llm), patch.object(llm, "status", lambda: READY), \
                patch.object(generate, "make_item", flaky), TestClient(app, base_url="http://localhost") as c:
            lid = c.post("/api/lessons", files={"files": ("a.txt", TEXT.encode())}, data={"objectives": "목표"}).json()["id"]
            sid = c.post(f"/api/lessons/{lid}/sets", json={"counts": {"choice": 2}, "mix": {"중": 1}}).json()["id"]
            for _ in range(100):
                s = c.get(f"/api/sets/{sid}").json()
                if s["status"] != "running":
                    break
                time.sleep(0.05)
            self.assertEqual((s["status"], len(s["items"])), ("done", 1))
            self.assertIn("1개", s["message"])

    def test_scope_add_and_excel(self):
        with patch.object(llm, "chat_json", fake_llm), patch.object(llm, "status", lambda: READY), TestClient(app, base_url="http://localhost") as c:
            lid = c.post("/api/lessons", files=[("files", (f"{n}.txt", f"{n} 단원. {TEXT}".encode())) for n in "가나다"], data={"objectives": "광합성"}).json()["id"]
            pages = [p["id"] for p in c.get(f"/api/lessons/{lid}").json()["pages"]]
            body = {"counts": {"choice": 2}, "mix": {"중": 1}, "scope": [pages[1], pages[1]]}
            self.assertEqual(c.post(f"/api/lessons/{lid}/sets", json={**body, "scope": [pages[2], pages[0]]}).status_code, 422)
            sid = c.post(f"/api/lessons/{lid}/sets", json=body).json()["id"]
            for _ in range(100):
                s = c.get(f"/api/sets/{sid}").json()
                if s["status"] != "running":
                    break
                time.sleep(0.05)
            new = c.post(f"/api/sets/{sid}/items", json={"type": "choice", "difficulty": "하"}).json()["id"]
            own = {"type": "ox", "question": "=1+1은 2이다.", "answer": "O"}
            self.assertEqual(c.post(f"/api/sets/{sid}/items/own", json={**own, "answer": "Q"}).status_code, 422)
            self.assertEqual(c.post(f"/api/sets/{sid}/items/own", json={**own, "question": "  "}).status_code, 422)
            mine = c.post(f"/api/sets/{sid}/items/own", json=own).json()["id"]
            c.post(f"/api/items/{new}/regenerate")
            items = c.get(f"/api/sets/{sid}").json()["items"]
            self.assertEqual([it["id"] for it in items[2:]], [new, mine])
            self.assertEqual({it["source"]["file"] for it in items}, {"나.txt", "직접 작성"})
            url = f"/api/sets/{sid}/result.xlsx"
            self.assertEqual(c.get(url).status_code, 422)
            marks = {str(it["id"]): int(i > 0) for i, it in enumerate(items[:3])}
            c.put(f"/api/sets/{sid}/result", json={"students": [{"name": "=1 가온", "marks": marks}, {"name": "2 나래", "marks": {}}], "cut": {"high": 80, "mid": 50}})
            from openpyxl import load_workbook
            first, second = load_workbook(io.BytesIO(c.get(url).content)).worksheets
            rows = list(first.values)
            self.assertEqual(rows[1], ("=1 가온", "X", "O", "O", None, None, "채점 중", None))  # 한 문항을 아직 채점하지 않았다.
            self.assertEqual(rows[2][-3:], (None, None, None))
            self.assertEqual(rows[3][:6], ("배점", 5, 5, 5, 5, 20))
            self.assertEqual(rows[4][:3], ("정답률", 0, 1))
            self.assertEqual((first["A2"].data_type, second["E5"].data_type), ("s", "s"))
            c.delete(f"/api/lessons/{lid}")

    def test_title_from_material(self):
        def titled(*args, **kwargs):
            return {**fake_llm(*args, **kwargs), "title": "광합성과 증산 작용"}
        with patch.object(llm, "chat_json", titled), TestClient(app, base_url="http://localhost") as c:
            for typed, want in (("", "광합성과 증산 작용"), ("내 제목", "내 제목")):
                lid = c.post("/api/lessons", files={"files": ("ds5.txt", TEXT.encode())}, data={"title": typed}).json()["id"]
                c.post(f"/api/lessons/{lid}/analyze")
                self.assertEqual(c.get(f"/api/lessons/{lid}").json()["title"], want)
                c.delete(f"/api/lessons/{lid}")

    def test_settings(self):
        with patch.object(llm, "status", lambda: READY), TestClient(app, base_url="http://localhost") as c:
            self.assertEqual(c.get("/api/settings").json(), {"school": "", "high": 80, "mid": 50})
            self.assertEqual(c.put("/api/settings", json={"high": 50, "mid": 60}).status_code, 422)
            c.put("/api/settings", json={"school": " 채움중 ", "high": 90, "mid": 60})
            self.assertEqual(c.get("/api/settings").json(), {"school": "채움중", "high": 90, "mid": 60})
            c.put("/api/settings", json={"school": "", "high": 80, "mid": 50})

    def test_pages_are_not_cached(self):
        with TestClient(app, base_url="http://localhost") as c:
            for url in ("/", "/print", "/app.js", "/app.css"):
                r = c.get(url)
                self.assertEqual((r.status_code, r.headers["cache-control"]), (200, "no-cache"))

    def test_model_down_is_reported(self):
        def down(*_a, **_k):
            raise llm.LLMError("모델 서버에 연결할 수 없습니다.")
        with patch.object(llm, "chat_json", down), patch.object(llm, "status", lambda: READY), TestClient(app, base_url="http://localhost") as c:
            lid = c.post("/api/lessons", files={"files": ("a.txt", TEXT.encode())},
                         data={"objectives": "목표"}).json()["id"]
            sid = c.post(f"/api/lessons/{lid}/sets", json={"counts": {"ox": 3}, "mix": {"중": 1}}).json()["id"]
            for _ in range(100):
                s = c.get(f"/api/sets/{sid}").json()
                if s["status"] != "running":
                    break
                time.sleep(0.05)
            self.assertEqual(s["status"], "failed")
            self.assertIn("연결", s["message"])


if __name__ == "__main__":
    unittest.main()
