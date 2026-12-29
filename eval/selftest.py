"""mock 모델 응답으로 문장 그래프의 갈림길을 하나씩 확인한다. 모델을 부르지 않아 비용이 없다.

python -m eval.selftest
"""
import json
from types import SimpleNamespace

from eval import fixture
from eval.grade import grade
from tieout import graph
from tieout.lookup import Lookup
from tieout.report import Report
from tieout.server import serve
from tieout.tools import TOOLS

fixture.use()  # pagetest와 demotest도 이 파일을 불러오므로 함께 바뀐다
ITEM = {"company": "삼성SDI", "section": "IV. 이사의 경영진단 및 분석의견", "context": "", "after": "", "sentence": "당사의 창고 임차료는 98,765백만원입니다"}
TENFOLD = "임차료 합계는 1,398억원입니다"  # 표는 1조 3,983억원
BLOCKS = [("title", "II. 사업의 내용"), ("text", "당사의 창고 임차료는 98,765백만원입니다"), ("text", "공장 설비 보수비로 54,321백만원을 썼습니다"),
          ("title", "3. 연결재무제표 주석"), ("title", "26. 배당금 (연결)"), ("text", "담보로 잡힌 토지는 77,123백만원입니다"),
          ("text", "(단위: 백만원)"), ("row", "구분 | 당기 | 전기"), ("row", "창고 임차료 | 98,265 | 91,002"), ("row", "임차료 합계 | 1,398,265 | 1,291,002"), ("row", "2022년 4월 11일 차입 한도 | 120,000 | 120,000"),
          ("title", "4. 재무제표"), ("title", "IV. 이사의 경영진단 및 분석의견"), ("text", "물류비는 33,444백만원으로 8.0% 늘었습니다"),
          ("text", "2022년 4월 11일 자회사를 4백만원에 인수했습니다")]


def use(name, **args):
    return name, args


def verdict(v, *basis, wrong="", right="", left=""):
    return use("submit_verdict", basis=list(basis), evidence="", unchecked=left, verdict=v, wrong_text=wrong, should_be=right)


class Block:
    def __init__(self, **d):
        self.d = d
        self.__dict__.update(d)

    def model_dump(self):
        return self.d


class Fake:
    """turns를 차례로 돌려주면서, 실제 API가 거절할 요청을 보내지 않는지도 본다."""

    def __init__(self, turns, tokens=1000):
        self.turns, self.tokens, self.messages, self.sent, self.n = turns, tokens, self, [], 0

    def create(self, messages, **_):
        assert messages[:len(self.sent)] == self.sent, "지난 대화를 고쳐서 보냈다"
        self.sent = list(messages)
        assert [m["role"] for m in messages] == ["user", "assistant"] * (len(messages) // 2) + ["user"]
        for a, u in zip(messages[1::2], messages[2::2]):
            ids = [b.id for b in a["content"] if b.type == "tool_use"]
            got = [r["tool_use_id"] for r in u["content"]] if isinstance(u["content"], list) else []
            assert sorted(ids) == sorted(got), "도구 호출과 결과의 짝이 맞지 않는다"
        turn = self.turns[min(self.n, len(self.turns) - 1)]
        self.n += 1
        if isinstance(turn, str):
            return SimpleNamespace(content=[Block(type="text", text="")], stop_reason=turn, usage=SimpleNamespace(input_tokens=self.tokens, output_tokens=0))
        content = [Block(type="tool_use", id=f"u{self.n}_{i}", name=name, input=args) for i, (name, args) in enumerate(turn)]
        return SimpleNamespace(content=content, stop_reason="tool_use", usage=SimpleNamespace(input_tokens=self.tokens, output_tokens=0))

    def told(self, turn):
        """그 차례의 요청에 대해 모델이 받은 도구 결과."""
        return [json.loads(r["content"]) for r in self.sent[2 * turn]["content"]]


CASES = []


def case(f):
    CASES.append(f)
    return f


def go(*turns, sentence=ITEM["sentence"], after="", **k):
    fake = Fake(list(turns), **k)
    return graph.solve(fake, "claude-haiku-5-5", LOOK, {**ITEM, "sentence": sentence, "after": after}), fake


FIND_TABLE = [use("search_report", query="창고 임차료")]
WRONG = verdict("불일치", "98,265", wrong="98,765백만원", right="98,265백만원")


@case
def 불일치는_한_번_되돌리고_처음_판정을_남긴다():
    rec, fake = go(FIND_TABLE, [WRONG], [verdict("확인불가")])
    assert rec["first"]["verdict"] == "불일치" and rec["submission"]["verdict"] == "확인불가" and fake.n == 3
    assert fake.told(2)[0]["status"] == "recheck"


@case
def 앞뒤_글이_차이를_설명하면_지적하지_않고_남길_수_있다():
    rec, fake = go(FIND_TABLE, [WRONG], [verdict("일치", "98,265", left="98,765백만원")])
    assert "앞뒤 글이 이 차이를 설명하고 있지는 않습니까?" in fake.told(2)[0]["message"]
    assert rec["first"]["verdict"] == "불일치" and rec["submission"]["verdict"] == "일부 확인" and not rec["returned"]


@case
def 판정이_비면_한_번만_다시_요청한다():
    empty = use("submit_verdict", basis=["98,265"], evidence="", unchecked='98,765</unchecked>\n<parameter name="verdict">확인불가', wrong_text="", should_be="")
    rec, fake = go(FIND_TABLE, [empty], [verdict("확인불가")])
    assert "비어 있거나" in fake.told(2)[0]["message"] and rec["submission"]["verdict"] == "확인불가" and fake.n == 3
    assert "verdict" not in rec["broken"] and not rec["returned"]
    rec, fake = go(FIND_TABLE, [WRONG], [empty], [WRONG])  # 다시 확인하다가 깨져도 처음 판정은 그대로 남는다
    assert rec["first"] and rec["broken"] and rec["submission"]["verdict"] == "불일치" and fake.n == 4
    rec, fake = go(FIND_TABLE, [empty], [verdict("모름")], [verdict("일치", "98,265")])
    assert fake.n == 3 and rec["submission"]["verdict"] == "모름"  # 두 번째도 깨지면 그대로 두고, 화면에는 미제출로 나온다
    assert go(FIND_TABLE, [verdict("일치", "98,265")])[0]["broken"] is None


@case
def 다시_확인해도_불일치면_받아들인다():
    rec, fake = go(FIND_TABLE, [WRONG], [WRONG])
    assert rec["first"] and rec["submission"]["verdict"] == "불일치" and fake.n == 3 and not rec["returned"]


@case
def 표기오류와_일치는_바로_받아들인다():
    for v in ("표기오류", "일치"):
        rec, fake = go(FIND_TABLE, [verdict(v, "98,265")])
        assert rec["submission"]["verdict"] == v and rec["first"] is None and fake.n == 2


@case
def 서술에서만_나온_숫자는_되돌리고_끝내_확인불가로_바꾼다():
    rec, fake = go([use("search_report", query="물류비 설비 보수비")], [verdict("일치", "33,444")])
    assert len(rec["returned"]) == 2 and "[서술]" in rec["returned"][0]["why"] and fake.n == 4
    assert rec["submission"]["verdict"] == "확인불가" and rec["blocked"]["verdict"] == "일치"


@case
def 근거_없는_불일치는_다시_확인하지_않고_확인불가로_바꾼다():
    rec, _ = go([use("search_report", query="물류비")], [verdict("불일치", "33,444", wrong="98,765")])
    assert rec["first"] is None and rec["blocked"]["verdict"] == "불일치" and rec["submission"]["wrong_text"] == ""


@case
def 주석의_글은_근거로_인정한다():
    rec, _ = go([use("search_report", query="담보 토지")], [verdict("일치", "77,123")])
    assert rec["submission"]["verdict"] == "일치" and not rec["returned"]


@case
def 조회하지_않은_숫자와_빈_근거는_되돌린다():
    rec, _ = go(FIND_TABLE, [verdict("일치", "61,857")], [verdict("일치")], [verdict("일치", "98,265")])
    assert [("도구 결과에 없는" in r["why"], "적어야" in r["why"]) for r in rec["returned"]] == [(True, False), (False, True)]
    assert rec["submission"]["verdict"] == "일치" and not rec["blocked"]


@case
def 계산_결과는_계산에_쓴_숫자를_따라간다():
    good = go(FIND_TABLE, [use("calculate", expression="98265-91002")], [verdict("일치", "7,263")])[0]
    bad = go([use("search_report", query="물류비")], [use("calculate", expression="33444*3")], [verdict("일치", "100,332")])[0]
    assert good["submission"]["verdict"] == "일치" and not good["returned"] and bad["blocked"]


@case
def 표의_숫자로_계산해_반올림한_비율은_서술에_같은_숫자가_있어도_인정한다():
    rec, _ = go([use("search_report", query="임차료 물류비")], [use("calculate", expression="(98,265-91,002)/91,002*100")], [verdict("일치", "8.0")])
    assert rec["submission"]["verdict"] == "일치" and not rec["returned"]


@case
def 표의_숫자를_다른_단위로_함께_적어도_되돌리지_않는다():
    rec, _ = go([use("search_report", query="임차료 보수비")], [verdict("일치", "1,398,265", "1조 3,983억원")])
    assert rec["submission"]["verdict"] == "일치" and not rec["returned"]


@case
def 연도와_작은_정수만으로는_근거가_되지_않는다():
    look = [use("search_report", query="자회사 인수 차입 한도")]
    assert go(look, [verdict("일치", "2022년 4월 11일", "4백만원")])[0]["blocked"]
    assert not go(look, [verdict("일치", "120,000")])[0]["returned"]


@case
def 숫자로_찾기는_표를_찾고_검토할_문장은_내놓지_않는다():
    rec, fake = go([use("find_number", number="982억원"), use("find_number", number="98,765백만원")], [verdict("일치", "98,265")])
    a, b = fake.told(1)
    assert [r["row"] for r in a["rows"]] == ["창고 임차료 | 98,265(=983억원) | 91,002(=910억원)"] and not b["rows"] and rec["submission"]["verdict"] == "일치"


@case
def 검색_결과에서_검토할_문장을_가리고_서술을_표시한다():
    text = go(FIND_TABLE, [verdict("확인불가")])[1].told(1)[0]["chunks"][0]["text"].split("\n")
    assert "[서술] [검토할 문장]" in text and "담보로 잡힌 토지는 77,123백만원(=771억원)입니다" in text and not any("98,765" in t for t in text)


@case
def 한도를_넘으면_조회만_막고_계산과_제출은_된다():
    rec, fake = go([use("search_report", query="임차료"), use("calculate", expression="1+1")], [verdict("확인불가")], tokens=graph.LIMIT + 1)
    assert [r["status"] for r in fake.told(1)] == ["limit", "ok"] and rec["submission"]["verdict"] == "확인불가"


@case
def 한_번에_여러_조회를_불러도_한도에서_멈춘다():
    _, fake = go([FIND_TABLE[0]] * 3, [verdict("확인불가")], tokens=graph.LIMIT - 10)
    assert [r["status"] for r in fake.told(1)] == ["ok", "limit", "limit"]


@case
def 조회와_제출을_같이_부르면_조회를_먼저_처리한다():
    rec, _ = go([verdict("일치", "98,265"), *FIND_TABLE])
    assert rec["submission"]["verdict"] == "일치" and not rec["returned"]


@case
def 판정을_두_개_내거나_입력이_잘못돼도_이어_간다():
    rec, _ = go(FIND_TABLE, [WRONG, verdict("일치", "98,265")], [use("find_number", query="x"), use("없는도구")], [WRONG])
    assert rec["submission"]["verdict"] == "불일치" and len(rec["calls"]) == 1


@case
def 제출하지_않으면_재촉하고_거절이나_횟수_초과면_끝낸다():
    assert go("end_turn", [verdict("확인불가")])[0]["submission"]["verdict"] == "확인불가"
    assert go("refusal")[0]["submission"] is None and go(FIND_TABLE, [WRONG], "max_tokens")[0]["submission"]["verdict"] == "불일치"
    rec, fake = go(FIND_TABLE)
    assert fake.n == graph.MAX_STEPS and rec["submission"] is None


@case
def 도구_결과의_금액과_계산_결과에_조억_표기가_붙는다():
    _, fake = go([*FIND_TABLE, use("calculate", expression="1,398,265-98,265"), use("calculate", expression="(98,265-91,002)/91,002*100"), use("calculate", expression="98,265/100")],
                 [verdict("확인불가")])
    found, minus, ratio, eok = fake.told(1)
    assert "임차료 합계 | 1,398,265(=1조 3,983억원) | 1,291,002(=1조 2,910억원)" in found["chunks"][0]["text"]
    assert minus["amount"] == "1조 3,000억원" and "amount" not in ratio and eok["amount"] == "983억원"
    rows = REPORT.financials("CFS", "BS")["rows"]
    assert any(r[1].endswith("억원)") for r in rows)


@case
def 단위가_다른_줄에는_표기를_붙이지_않는다():
    from tieout.money import unit_of
    assert unit_of("매출 | 1,000", ["(단위 : 백만원)"], [], {"백만원"}) == 10 ** 6
    for row, head in (("발행주식수 | 1,000", "(단위 : 백만원)"), ("액면가액(원) | 5,000", "(단위 : 백만원)"), ("토지 | 1,000", "(단위 : 백만원, ㎡)"), ("현금 | 1,000", "(단위 : 백만원, 천USD)")):
        assert unit_of(row, [head], [], {"백만원"}) is None


@case
def 자릿수가_다른_일치는_되돌리고_고집하면_확인불가로_바꾼다():
    look, same = [use("search_report", query="임차료 합계")], verdict("일치", "1,398,265")
    rec, _ = go(look, [same], [verdict("표기오류", "1,398,265", wrong="1,398억원", right="1조 3,983억원")], sentence=TENFOLD)
    assert "10배" in rec["returned"][0]["why"] and len(rec["returned"]) == 1 and rec["submission"]["verdict"] == "표기오류" and not rec["blocked"]
    rec, fake = go(look, [same], sentence=TENFOLD)
    assert len(rec["returned"]) == 2 and rec["blocked"]["verdict"] == "일치" and rec["submission"]["verdict"] == "확인불가" and fake.n == 4


@case
def 제안한_금액의_자릿수가_다르면_되돌린다():
    look, good = [*FIND_TABLE, use("calculate", expression="98,265-91,002")], WRONG
    for bad in ("9,827억원", "98.3억", "당기 98,265백만원, 전기보다 726억 증가"):  # 표의 금액 10배와 10분의 1, 계산한 72.6억의 10배
        rec, _ = go(look, [verdict("불일치", "98,265", wrong="98,765백만원", right=bad)], [good], [good])
        assert len(rec["returned"]) == 1 and "should_be" in rec["returned"][0]["why"] and rec["submission"]["should_be"] == "98,265백만원", bad


@case
def 자릿수가_달라도_되돌리지_않는_경우():
    look = [use("search_report", query="임차료 합계")]
    for sentence in ("임차료 합계의 10%인 139,827백만원 이상입니다", "임차료 합계는 1조 3,983억원입니다", "보증금은 2,222억원입니다"):
        assert not go(look, [verdict("일치", "1,398,265")], sentence=sentence)[0]["returned"], sentence
    assert not go(look, [verdict("일치", "1,398,265", left="1,398억원")], sentence=TENFOLD)[0]["returned"]


@case
def 뒤_문맥은_보여_주지만_근거로_인정하지_않는다():
    rec, fake = go(FIND_TABLE, [verdict("일치", "98,265")], after="이 가운데 98,270백만원을 납부했습니다")
    asked = fake.sent[0]["content"]
    assert "뒤 문맥 (뜻을 이해하는 데만 쓰고 근거로 쓰지 않음): 이 가운데 98,270백만원을 납부했습니다\n\n검토할 문장: " in asked
    assert rec["submission"]["verdict"] == "일치" and not rec["returned"], "표의 숫자를 근거로 댔는데 되돌렸다"
    for basis in ("98,270", "61,857"):  # 표의 98,265와 비슷한 것, 표에 전혀 없는 것
        rec, _ = go(FIND_TABLE, [verdict("일치", basis)], after=f"이 가운데 {basis}백만원을 납부했습니다")
        assert len(rec["returned"]) == 2 and rec["blocked"]["verdict"] == "일치" and rec["submission"]["verdict"] == "확인불가", basis
    assert go(FIND_TABLE, [verdict("일치", "98,270")])[0]["submission"]["verdict"] == "일치", "뒤 문맥이 없으면 반올림한 근거로 인정하던 것이다"
    assert "뒤 문맥 (뜻을 이해하는 데만 쓰고 근거로 쓰지 않음): (없음)" in go([verdict("확인불가")])[1].sent[0]["content"]


@case
def 확인_못_한_숫자가_남은_일치는_일부_확인이_된다():
    rec, _ = go(FIND_TABLE, [verdict("일치", "98,265", left="점포 수 12개")])
    assert rec["submission"]["verdict"] == "일부 확인" and rec["submission"]["unchecked"] == "점포 수 12개"
    assert go(FIND_TABLE, [verdict("일치", "98,265", left="증가 원인")])[0]["submission"]["verdict"] == "일치"
    assert go(FIND_TABLE, [WRONG], [WRONG])[0]["submission"]["verdict"] == "불일치"
    leaked = verdict("일치", "98,265")
    leaked[1].pop("unchecked"), leaked[1].update(evidence='표와 같다</evidence>\n<parameter name="unchecked">8.0%')
    rec, _ = go(FIND_TABLE, [leaked])
    assert (rec["submission"]["verdict"], rec["submission"]["evidence"], rec["submission"]["unchecked"]) == ("일부 확인", "표와 같다", "8.0%")


@case
def 채점은_일부_확인을_일치와_따로_센다():
    def g(label, v, left=""):
        return grade({"label": label, "target": "4.8%"}, {"submission": {"verdict": v, "unchecked": left}})
    assert g("clean", "일부 확인", "208억") == g("clean", "일치", "208억") == "일부 확인" and g("clean", "일치") == "일치"
    assert g("error", "일부 확인", "4.8% 감소") == "일부 확인" and g("error", "일부 확인", "471개점") == g("error", "일치") == "놓침"


if __name__ == "__main__":
    REPORT = Report(ITEM["company"], BLOCKS)
    assert set(t["name"] for t in TOOLS) - {"submit_verdict"} == set(graph.RUN)
    failed = 0
    with Lookup(serve(lambda _: REPORT)) as LOOK:  # 서버를 따로 띄우지 않고 바로 붙는다
        for f in CASES:
            try:
                f()
                print("통과 ", f.__name__.replace("_", " "))
            except AssertionError as e:
                failed += 1
                print("실패 ", f.__name__.replace("_", " "), "|", e, "| 줄", e.__traceback__.tb_next.tb_lineno)
    print(f"{len(CASES) - failed}/{len(CASES)}")
    raise SystemExit(bool(failed))
    raise SystemExit(bool(failed))
