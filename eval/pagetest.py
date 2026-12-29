"""mock 모델 응답으로 보고서 검토, 이어하기, 결과 화면을 확인한다. 모델을 부르지 않아 비용이 없다.

python -m eval.pagetest
"""
import contextlib
import io
import json
import re
import tempfile
from html import escape
from pathlib import Path
from unittest.mock import patch

import anthropic
import httpx

import tieout.__main__ as command
import tieout.page as pages
import tieout.sentences as source
from eval.fixture import RCEPT
from eval.selftest import Fake, use, verdict
from tieout.change import changes, wording
from tieout.evidence import find, looked, places, proof, written
from tieout.graph import solve
from tieout.lookup import Down, Lookup
from tieout.page import lit, render, table
from tieout.parse import Unread, check, to_blocks
from tieout.pipeline import Job, run
from tieout.report import Report
from tieout.site import build
from tieout.sentences import sentences, to_review
from tieout.server import serve
from tieout.tools import FINANCIALS, FIND, MASK, NOWHERE, SEARCH, hide

WRONG, PART, NONE, SAME, LOST = ("R&D <당기> 창고 임차료는 98,765백만원입니다", "임차료 합계는 1조 3,983억원이고 점포는 12개입니다", "기부금은 55,111백만원으로 <당기> 중 집행했습니다",
                                 "창고 임차료는 98,265백만원입니다", "접대비는 66,222백만원입니다")
BLOCKS = [("title", "1. 사업의 개요"), *(("text", x) for x in (WRONG, PART, NONE, SAME, LOST)),
          ("title", "3. 연결재무제표 주석"), ("title", "26. 임차료 (연결)"), ("text", "담보로 잡힌 토지는 77,123백만원입니다"),
          ("text", "전기 (단위: 백만원)"), ("row", "구분 | 당기 | 전기"), ("row", "창고 임차료 | 98,265 | 91,002"),
          ("text", "당기 (단위: 백만원)"), ("row", "구분 | 당기 | 전기"), ("row", "창고 임차료 | 98,265 | 91,002"), ("row", "임차료 합계 | 1,398,265 | 1,291,002"),
          ("title", "4. 재무제표"), ("title", "VIII. 임원 및 직원 등에 관한 사항"), ("text", "임원 보수는 직원 평균의 8.0%입니다")]
TABLE = [use("search_report", query="창고 임차료")]
BAD = verdict("불일치", "98,265", wrong="98,765백만원", right="98,265백만원")
TURNS = {WRONG: (TABLE, [BAD], [BAD]), PART: (TABLE, [verdict("일치", "1,398,265", left="점포 12개")]), NONE: ([verdict("확인불가")],),
         SAME: (TABLE, [verdict("일치", "98,265")]), LOST: ("max_tokens",)}


class Client:
    """문장마다 mock 대화를 하나씩 둔다. broken에 든 문장은 API 오류를 낸다."""

    def __init__(self, broken=()):
        self.messages, self.broken, self.fakes = self, broken, {}

    def create(self, messages, **k):
        s = messages[0]["content"].split("검토할 문장: ")[1]
        if s in self.broken:
            raise anthropic.APIStatusError("overloaded", response=httpx.Response(529, request=httpx.Request("POST", "https://example.com")), body=None)
        return self.fakes.setdefault(s, Fake(TURNS[s])).create(messages, **k)


def go(folder, client=None, workers=4, blocks=BLOCKS, look=None, **k):
    client, report = client or Client(), Report("삼성SDI", blocks)
    job = Job(client, report, look, Path(folder) / "문장", Path(folder) / "결과.html", **k)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.nullcontext(look) if look else Lookup(serve(lambda _: report)) as job.look:
        run(job, workers)
    return job, set(client.fakes), job.page.read_text(encoding="utf-8")


def top(page):
    return [int(n) for n in re.findall(r"<b>(\d+)</b></div>", page)]


CASES = []


def case(f):
    CASES.append(f)
    return f


@case
def 평가와_같은_문장_그래프의_기록이_그대로_저장된다(d):
    job, _, _ = go(d)
    items, _ = to_review("삼성SDI", BLOCKS)
    assert [x["sentence"] for x in items] == [WRONG, PART, NONE, SAME, LOST]
    with Lookup(serve(lambda _: job.report)) as look:
        for x in items:
            rec = json.loads(job.path(x).read_text(encoding="utf-8"))
            assert rec.pop("item") == x and rec == json.loads(json.dumps(solve(Client(), job.model, look, x))), x["sentence"]


@case
def 끝난_문장은_다시_돌리지_않는다(d):
    _, called, page = go(d, limit=2)
    assert called == {WRONG, PART} and top(page) == [1, 2, 5] and "아직 돌리지 않음 3" in page
    _, called, page = go(d)
    assert called == {NONE, SAME, LOST} and top(page) == [1, 5, 2] and "아직 돌리지 않음" not in page
    _, called, again = go(d)
    assert not called and again == page
    changed = [(k, t.replace("77,123", "77,124").replace(WRONG, WRONG.replace("창고", "본사"))) for k, t in BLOCKS]
    TURNS[WRONG.replace("창고", "본사")] = TURNS[WRONG]
    assert WRONG.replace("창고", "본사") in go(d, blocks=changed)[1], "문장이 바뀌었는데 옛 결과를 썼다"


@case
def API_오류로_멈춰도_끝난_문장은_남고_이어서_돈다(d):
    job, called, page = go(d, Client(broken={PART}), workers=1)
    assert "529" in job.stop and called == {WRONG} and top(page) == [1, 1, 6]
    job, called, page = go(d)
    assert not job.stop and called == {PART, NONE, SAME, LOST} and top(page) == [1, 5, 2]


@case
def 비용을_넘으면_남은_문장을_시작하지_않는다(d):
    job, called, page = go(d, workers=1, max_usd=0.0001)
    assert "비용" in job.stop and job.todo == 5 and called == {WRONG} and top(page) == [1, 1, 6]


@case
def 지적은_네_줄만_보이고_나머지는_접혀_있다(d):
    page = go(d)[2]
    look = page.split('<details class="list">')[0]
    shown, more = look.split('<details class="more">')
    assert "<small>적힌 값</small>98,765백만원</span><i>→</i><span><small>AI가 본 값</small>98,265백만원</span>" in shown and '<span class="kind">불일치</span>' in shown
    assert "<p>R&amp;D &lt;당기&gt; 창고 임차료는 <mark>98,765백만원</mark>입니다</p>" in shown and shown.count("<mark>") == 1
    assert '<p class="proof">근거: 26. 임차료 (연결) · 창고 임차료 · <b>98,265백만원 (983억원)</b></p>' in shown and "적힌 숫자가 있는 표" not in shown
    assert not re.search(r"AI의 설명|AI의 제안|조회한 것|dart\.fss|<table", shown), "접혀야 할 것이 보인다"
    for x in ("<dt>위치</dt><dd>1. 사업의 개요</dd>", "<dt>AI의 제안</dt><dd>98,265백만원</dd>", "AI가 실제로 조회한 것 1번", "<li>이름으로 찾기: 창고 임차료 <span>→ 본문 조각", f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={RCEPT}", "26. 임차료 (연결)", "(단위: 백만원)",
              "<td>창고 임차료</td><td><mark>98,265</mark><br><small>983억원</small></td><td>91,002</td>"):
        assert x in more, x
    assert "임차료 합계" not in look, "근거가 아닌 행을 보여 줬다"
    assert not re.search(r"<details[^>]* open|<script|<img|<link|@import|url\(", page) and "<당기>" not in page and "틀림" not in page


@case
def 나머지는_제목과_개수만_보이고_펼치면_문장과_이유가_한_줄씩_나온다(d):
    _, part, none, same = go(d)[2].split('<details class="list">')
    for text, name, rows in ((part, "일부 확인 1", [(PART, "확인 못 한 숫자: 점포 12개")]), (same, "일치 1", [(SAME, "근거: 26. 임차료 (연결) · 창고 임차료 · <b>98,265백만원 (983억원)</b>")]),
                             (none, "확인불가 2", [(NONE, None), (LOST, "정해진 횟수 안에 판정을 내지 못함")])):
        assert text.startswith(f"<summary>{name}</summary>"), text[:60]
        got = re.findall(r'<li tabindex="0"><p>(.*?)</p><p class="sub">(.*?)</p></li>', text)
        assert [g[0] for g in got] == [escape(s) for s, _ in rows] and all(why in (None, g[1]) and g[1] for g, (_, why) in zip(got, rows)), got


@case
def 안내는_두_줄이고_검토하지_않은_이유가_보인다(d):
    intro = go(d)[2].split("</h1>")[1].split('<div class="top">')[0]
    assert intro.count("<p") == 2 and "오탐이 있을 수 있으니" in intro and "다른 섹션의 비율·숫자 1" in intro and "재무제표 주석 1" in intro


def finding(sentence, wrong, right, verdict="불일치", basis=("98,265",)):
    return {"item": {"section": "1. 사업의 개요", "context": "", "sentence": sentence}, "calls": [{"tool": "search_report", "input": {"query": "창고 임차료"}}],
            "submission": {"verdict": verdict, "wrong_text": wrong, "should_be": right, "basis": list(basis), "evidence": "<표>에 없음", "unchecked": ""}}


@case
def 표기오류만_맨_위이고_적힌_숫자가_있는_표를_알려_준다(_):
    records = [finding("ㄱ 접대비는 98,265백만원입니다", "98,265백만원", "77,000백만원"),
               finding("ㄴ 임차료는 98,765백만원입니다", "98,765백만원", "98,265백만원"),
               finding("ㄷ 창고 임차료는 91,002백만원이고 비중은 7.0%입니다", "91,002백만원이고 비중은 7.0%", "98,265백만원이고 비중은 8.0%"),
               finding("ㄹ 창고 임차료는 98,265백만원 증가했습니다", "98,265백만원 증가", "98,265백만원 감소"),
               finding("ㅁ 임차료는 1조 1,398원입니다", "1조 1,398원", "1조 3,983억원", "표기오류")]
    more = [("title", "9. 비중"), ("row", "본사 | 7.0%"), ("row", "창고 임차료 비중 | 7.0%")]
    items = render(Report("삼성SDI", BLOCKS + more), records, {}, 0).split('<div class="item">')[1:]
    assert [re.search(r"<p>(.)", x)[1] for x in items] == list("ㅁㄱㄴㄷㄹ") and 'class="kind typo">표기오류' in items[0]
    was = "26. 임차료 (연결) · 창고 임차료 · <b>98,265백만원 (983억원)</b>"
    got = [re.findall(r"적힌 숫자가 있는 표: (.*?)</p>", x) for x in items]
    assert got == [[], [was], [], [was.replace("98,265백만원 (983억원)", "91,002백만원 (910억원)"), "9. 비중 · 창고 임차료 비중 · <b>7.0%</b>"], [was]], got
    assert all("오탐" not in x for x in items) and "98,265백만원 증가</span><i>→</i><span><small>AI가 본 값</small>98,265백만원 감소" in items[4]


@case
def AI가_본_값이_없으면_없다고_적는다(_):
    report = Report("삼성SDI", BLOCKS)
    page = render(report, [finding("접대비는 66,222백만원입니다", "66,222백만원", "근거를 찾을 수 없음", basis=())], {}, 0)
    assert "보고서에서 같은 값을 찾지 못함" in page and "근거: AI가 든 숫자를 표에서 찾지 못함" in page
    assert "<dt>AI의 설명</dt><dd>&lt;표&gt;에 없음</dd>" in page.split('<details class="more">')[1]
    page = render(report, [finding("접대비는 98,265백만원입니다", "98,265백만원", "창고 임차료의 값임")], {}, 0)
    assert "AI가 숫자로 제시하지 않음" in page and "찾지 못함" not in page, "표에 있는 값을 찾지 못했다고 적었다"


@case
def 적힌_값과_AI가_본_값을_짝짓는다(_):
    for wrong, right, want in (
            ("영업이익은 1조 1,247원(83.8%) 감소한 2,177억원", "영업이익은 1조 1,247억원(83.8%) 감소한 2,177억원", [("1조 1,247원", "1조 1,247억원")]),
            ("매출 100억원, 이익 20억원", "매출 110억원, 이익 22억원", [("100억원", "110억원"), ("20억원", "22억원")]),
            ("8,306억원", "201억원(20,129,835천원)이며, 8,306억원은 확인되지 않음", [("8,306억원", "201억원")]),
            ("전년 대비 76.5% 증가", "전년 대비 76.5% 감소", [("76.5%", "76.5%")]),
            ("2024년 매출 126,770백만원", "2023년 매출 126,770백만원", [("2024년", "2023년")]),
            ("과징금(2억 7천만원)", "과징금은 2천만원(20백만원)이다", [("2억 7천만원", "2천만원")]),
            ("매출은 5% 증가한 100억원", "매출은 5% 감소한 110억원", [("100억원", "110억원")]),
            ("매출은 100억원", "근거 없음", [("100억원", None)]), ("증가했습니다", "감소했습니다", [])):
        got = [(w["text"], r and r["text"]) for w, r in changes({"wrong_text": wrong, "should_be": right})]
        assert got == want, (wrong, got)
    assert lit("5% 늘어 10억원, 줄어 10억원", "줄어 10억원", ["10억원"]) == "5% 늘어 10억원, 줄어 <mark>10억원</mark>"


@case
def 숫자는_맞고_표현만_틀렸으면_제안한_문구를_보여_준다(_):
    wrong, right = "비중은 5.4% 줄어든 8.0%이며, 임차료 98,265백만원", "비중은 5.4%p 줄어든 8.0%이며, 임차료 98,265백만원"
    page = render(Report("삼성SDI", BLOCKS), [finding(f"창고 {wrong}입니다", wrong, right)], {}, 0)
    assert "<small>AI가 제안한 문구</small>비중은 <b>5.4%p</b> 줄어든 8.0%이며, 임차료 98,265백만원</span>" in page, page.split('class="item"')[1][:600]
    assert "<p>창고 비중은 <mark>5.4%</mark> 줄어든 8.0%이며, 임차료 98,265백만원입니다</p>" in page and "AI가 본 값" not in page and "제시하지 않음" not in page
    for wrong, right, want in (
            ("증가 원인은 이익 10억원 발생 및 배당금지급 2억원 등", "증가 원인은 이익 10억원 발생이며, 배당금 지급 2억원은 감소 요인", ["발생 및 배당금지급 2억원 등"]),
            ("매출은 100억원 늘었고 비용은 별도 기준 20억원", "매출은 100억원 늘었고 비용은 연결 기준 20억원", ["별도"]),
            ("매출은 100억원", "매출은 110억원", None), ("매출은 100억원", "매출은 110억원이고 100억원은 전기 금액", None),
            ("전년 대비 76.5% 증가", "전년 대비 76.5% 감소", None), ("매출은 100억원", "근거 없음", None), ("증가했습니다", "감소했습니다", None)):
        got = wording({"wrong_text": wrong, "should_be": right})
        assert (got and got[0]) == want and (not got or "".join(t for t, _ in got[1]) == right), (wrong, got)
    page = render(Report("삼성SDI", BLOCKS), [finding("임차료는 98,265백만원 증가했습니다", "98,265백만원 증가", "98,265백만원 감소")], {}, 0)
    assert "<mark>98,265백만원 증가</mark>했습니다" in page, "방향이 틀렸으면 방향까지 칠한다"


@case
def 원문과_대조한_결과가_있으면_그_순서대로_보인다(d):
    names = {"ㄱ": "오탐", "ㄴ": "", "ㄷ": "볼 만함", "ㄹ": "오기", "ㅁ": "오탐", "ㅂ": "", "ㅅ": "오기"}
    records = [finding(f"{n} 임차료는 {i}1,000백만원입니다", f"{n} 임차료는 {i}1,000백만원", "98,265백만원", "표기오류" if n in "ㅁㅂㅅ" else "불일치") for i, n in enumerate(names, 1)]
    (Path(d) / "checked.csv").write_text("company,wrong_text,mark,why\n" + "".join(f'삼성SDI,"{r["submission"]["wrong_text"]}",{m},이유\n' for r, m in zip(records, names.values()) if m), encoding="utf-8")
    order = lambda: "".join(re.search(r"<p>(?:<mark>)?(.)", x)[1] for x in render(Report("삼성SDI", BLOCKS), records, {}, 0).split('<div class="item">')[1:])
    assert order() == "ㅁㅂㅅㄱㄴㄷㄹ", order()
    with patch.object(pages, "CHECKED", Path(d) / "checked.csv"):
        assert order() == "ㅅㄹㄷㅂㄴㅁㄱ", order()


@case
def 원문과_대조한_판단을_그_지적에만_붙이고_공개용_폴더를_만든다(d):
    d = Path(d)
    (d / "checked.csv").write_text('company,wrong_text,mark,why\n삼성SDI,"66,222백만원",오기,"표에는 <98,265>"\n이마트,"55,111백만원",오기,다른 회사\n삼성SDI,"44,000백만원",오탐,지금은 없는 지적\n', encoding="utf-8")
    records = [finding(f"임차료는 {n}백만원입니다", f"{n}백만원", "98,265백만원") for n in ("66,222", "55,111")]
    before = render(Report("삼성SDI", BLOCKS), records, {}, 0)
    with patch.object(pages, "CHECKED", d / "checked.csv"):
        page = render(Report("삼성SDI", BLOCKS), records, {}, 0)
    first, second = page.split('<div class="item">')[1:]
    assert "대조한 결과: 오기</b>표에는 &lt;98,265&gt;" in first and "대조한 결과" not in second + before
    assert '<p class="sub">원문과 대조한 결과: 오기 1</p>' in page and "오탐" not in page.split('<div class="top">')[1]
    (d / "삼성SDI.html").write_text(page, encoding="utf-8")
    (d / "docs").mkdir()
    build(["삼성SDI"], d, d / "docs")
    index, copy = ((d / "docs" / n).read_text(encoding="utf-8") for n in ("index.html", "삼성SDI.html"))
    assert page.count("자료: 삼성SDI 2024년 사업보고서, DART 접수번호 <a") == 1 and re.search(r"자료: 삼성SDI 2024년 사업보고서, DART 접수번호 \d{14}<", index)
    assert 'href="%EC%82%BC%EC%84%B1SDI.html"' in index and "확인해 볼 곳 2 (오기 1) · 검토한 문장 2" in index
    assert copy.count('href="./"') == 1 and copy.replace('\n<p class="sub"><a href="./">← 회사 고르기</a></p>', "") == page


@case
def 근거_한_줄은_AI가_본_값이_있는_행이다(_):
    def rows(*rows, unit=10 ** 6, marks=("98265", "91002", "20", "1398265")):
        return [{"title": "26. 임차료", "notes": [], "head": [], "unit": unit, "row": True, "rows": list(rows), "marks": set(marks)}]

    want = lambda text: [r for _, r in changes({"wrong_text": "1억원", "should_be": text})]
    two = rows("합계 | 1,398,265 | 5.0%", "창고 | 2024.10.08 | (98,265) | 91,002")
    assert proof(two, [], want("983억원")) == ("26. 임차료", "창고 2024.10.08", "-98,265백만원 (-983억원)")
    assert proof(rows("창고 | 98,265 | 91,002"), [], want("73억원")) == ("26. 임차료", "창고", "98,265백만원 (983억원), 91,002백만원 (910억원)의 차이")
    assert proof(rows("과징금 | 20", unit=None), [], want("2천만원")) == ("26. 임차료", "과징금", "20 (2천만원)")
    assert proof(two, [{"expression": "1+2", "result": 3}], want("3백만원")) == ("계산", "1+2", "3")
    assert proof(rows("창고 | 2024.10.08 | 98,265", marks=("2024.10", "98265")), [], []) == ("26. 임차료", "창고 2024.10.08", "98,265백만원 (983억원)"), "날짜를 숫자로 읽었다"
    fine = "2022 | 03.23 | 원자력안전위원회 | 사업주 | 과태료 | 480 | 원자력안전법제53조"
    for row, name in ((fine, "2022 03.23 원자력안전위원회 사업주 과태료"), (fine[7:], "03.23 원자력안전위원회 사업주 과태료"), ("12.24 | 고용노동부 | 480", "12.24 고용노동부")):
        assert proof(rows(row, unit=None, marks=("03.23", "12.24", "2022", "480")), [], want("480만원")) == ("26. 임차료", name, "480만원"), row
        assert proof(rows(row, unit=None, marks=("03.23", "12.24", "2022", "480")), [], []) == ("26. 임차료", name, "480"), row
    assert proof(rows(" | 98,265 | 91,002 | 비고"), [], []) == ("26. 임차료", "", "98,265백만원 (983억원), 91,002백만원 (910억원)")
    assert proof(rows("12.5 | 98,265"), [], [])[2] == "98,265백만원 (983억원)"
    assert proof(two, [], []) == ("26. 임차료", "합계", "1,398,265백만원 (1조 3,983억원)") and proof([], [], want("983억원")) is None


@case
def 문장의_앞뒤_글을_비슷한_길이로_준다(_):
    long = "나" * 900
    blocks = [("title", "1. 사업의 개요"), ("text", "앞 글입니다. 매출은 100억원입니다. 바로 뒤 글입니다"), ("row", "표 | 1,234"), ("text", "다음 문단입니다"), ("title", "2. 다른 제목"), ("text", long), ("text", "비용은 50억원입니다")]
    first, last = to_review("삼성SDI", blocks)[0]
    assert first["sentence"] == "매출은 100억원입니다" and first["context"] == "1. 사업의 개요 앞 글입니다."
    assert first["after"] == ("바로 뒤 글입니다 다음 문단입니다 2. 다른 제목 " + long)[:800], (len(first["after"]), first["after"][:60])
    assert last["after"] == "" and len(last["context"]) == 800


@case
def 문장이나_앞뒤_문맥이_바뀌면_옛_결과를_쓰지_않는다(d):
    job = go(d)[0]
    x = to_review("삼성SDI", BLOCKS)[0][0]
    assert PART in x["after"] and x["sentence"] not in x["after"] and job.path(x).exists() and not any(job.path({**x, k: "다른 글"}).exists() for k in ("after", "context", "sentence"))


@case
def 법_조항_번호만_있는_문장은_세지도_않는다(_):
    law = "상법 제24조에 따라 제12조의3 및 제16조의 2를 적용합니다"
    fine = "하도급법 제12조의3 위반으로 과징금 2억 7천만원을 냈습니다"
    items, skipped = to_review("삼성SDI", [("title", "XI. 투자자 보호"), ("text", law), ("text", fine), ("title", "3. 연결재무제표 주석"), ("text", law.replace("상법", "세법")), ("text", "세법 제24조에 따른 세율은 5%입니다")])
    assert [x["sentence"] for x in items] == [fine] and dict(skipped) == {"재무제표 주석": 1}, (items, skipped)
    assert all("sentence" in x for x in sentences("삼성SDI"))


@case
def 확인해_볼_곳이_없어도_화면이_나온다(d):
    page = go(d, blocks=[("title", "1. 사업의 개요"), ("text", SAME), *BLOCKS[6:]])[2]
    assert top(page)[:2] == [0, 1] and "찾지 못했습니다" in page


@case
def 같은_행이_여러_표에_있으면_모델이_본_표를_고른다(_):
    far = [("title", "27. 리스 (연결)"), *(("text", f"리스 계약 {n}번의 조건을 설명하는 글입니다") for n in range(150)), ("text", "보증금 (단위: 백만원)"), ("row", "창고 임차료 | 98,265 | 91,002")]
    report = Report("삼성SDI", BLOCKS[:13] + far)
    for query, title in (("임차료 토지 담보", "26. 임차료 (연결)"), ("리스 계약 149번 보증금", "27. 리스 (연결)")):
        chunks = [c for c in report.search(query)["chunks"] if "창고 임차료 | " in c["text"]]
        report.search = lambda *_, c=chunks[:1], **k: {"chunks": c}  # 표가 든 조각 하나만 본 것으로 한다
        record = {"calls": [{"tool": "search_report", "input": {"query": query}}], "submission": {"basis": ["98,265(=983억원)", "777,777"]}}
        tables, _, lost = find(report, {"sentence": WRONG}, record)
        assert [t["title"] for t in tables] == [title] and lost == ["777,777"], tables
        del report.search


@case
def 쉼표가_없는_숫자의_행도_찾는다(_):
    table = [("text", "투자 (단위: 억원)"), ("row", "부문 | 금액"), ("row", "에너지 | 65,410"), ("row", "전자재료 | 795"), ("title", "9. 점포"), ("row", "직영 점포 | 471")]
    report = Report("삼성SDI", BLOCKS[:13] + table)
    record = {"calls": [{"tool": "search_report", "input": {"query": "전자재료 투자 직영 점포"}}], "submission": {"basis": ["795", "471"]}}
    tables, _, lost = find(report, {"sentence": WRONG}, record)
    assert not lost and sorted((t["title"], t["head"], t["rows"]) for t in tables) == [("26. 임차료 (연결)", ["부문 | 금액"], ["전자재료 | 795"]), ("9. 점포", [], ["직영 점포 | 471"])], tables


@case
def 문장의_금액마다_같은_값이_있는_표를_보여_준다(d):
    page = go(d)[2]
    look = page.split('<details class="list">')[0]
    ours, ai = look.split("<h3>문장의 숫자가 있는 표 (코드가 찾은 것)</h3>")[1].split("<h3>AI가 근거로 든 표</h3>")
    assert "98,765백만원 <span>같은 값이 있는 표 없음</span>" in ours and "<table>" not in ours and "98,265</mark>" in ai
    share = [("title", "4. 주식의 총수 등"), ("text", "다. 종류주식 (우선주) 발행현황"), ("row", " | (단위 : 원)"), ("row", "발행총액(발행주식수) | 8,239,480,000 | 1,647,896")]
    many = [("title", "9. 기타"), *(("row", f"항목 {n} (단위: 백만원) | 8,239 | {n},000") for n in range(1, 6))]
    s = "우선주 납입자본금 8,239백만원과 상이하고 영업이익은 1조 1,247원 감소했으며 주당 5,000원입니다"
    got = places(Report("삼성SDI", BLOCKS + many + share + [("row", s)]), s)
    assert [(text, len([r for x in tables for r in x["rows"]]), more) for text, tables, more in got] == [("8,239백만원", 3, 3), ("1조 1,247원", 0, 0), ("5,000원", 0, 0)], got
    first = got[0][1][0]
    assert first["title"] == "4. 주식의 총수 등" and first["marks"] == {"8239480000"} and "다. 종류주식 (우선주) 발행현황" in first["notes"]
    assert [w[1] for w in written(s)] == [8239 * 10 ** 6, 10 ** 12 + 1247, 5000]
    read = written("제12조의3 위반 과징금(2억 7천만원)과 1,908.5억원, 6,137억, 16조 5,922억원, 3만원을 2024년 원재료 5,000개에 썼습니다")
    assert read == [("2억 7천만원", 27e7, 1e7), ("1,908.5억원", 19085e7, 1e7), ("6,137억", 6137e8, 1e8), ("16조 5,922억원", 165922e8, 1e8), ("3만원", 3e4, 1e4)], read
    read = [w[1] for w in written("43억 6천 9백만원, 1,012억 17백만원, 5천억원, 2천만원")]
    assert read == [4369e6, 101217e6, 5e11, 2e7], read


@case
def 첫_묶음의_소제목은_머리글로_보여_주지_않는다(_):
    t = {"title": "차입금", "notes": [], "head": ["구분 | 당기", "단기차입금: | "], "rows": ["합계 | 1,234"], "marks": set(), "unit": None, "row": True}
    assert "단기차입금" not in table(t) and "<th>당기</th>" in table(t)


@case
def 실제로_조회한_것을_한_일과_결과로_적는다(_):
    calls = [{"tool": "find_number", "input": {"number": "98,265백만원"}}, {"tool": "find_number", "input": {"number": "1,111백만원"}}, {"tool": "find_number", "input": {"number": "2억 7천만원"}}, {"tool": "find_number", "input": {"number": "12.5%"}},
             {"tool": "get_financials", "input": {"fs_div": "OFS", "statement": "CF"}, "limit": True}, {"tool": "calculate", "input": {"expression": "1300/2"}}]
    got = looked(Report("삼성SDI", BLOCKS), {"sentence": WRONG}, calls)
    assert got == [("숫자로 찾기", "98,265백만원", "같은 값이 있는 행 1개"), ("숫자로 찾기", "1,111백만원", "같은 값이 있는 행 없음"), ("숫자로 찾기", "2억 7천만원", "같은 값이 있는 행 없음"), ("숫자로 찾기", "12.5%", "'12.5'이(가) 적힌 그대로 있는 행 없음"),
                   ("재무제표 보기", "별도 현금흐름표", "조회 한도에 걸려 보지 못함"), ("계산", "1300/2", "650")], got


def xml(cell="<TE ENG='x'>유동자산</TE>", said="매출은 <당기> 1,234백만원이고 R&D와 H&amp;M은 &lsquo;별도&rsquo;입니다"):
    row = f'<TABLE><TBODY><TR>{cell}<TE WIDTH="10">5,678</TE></TR></TBODY></TABLE>'
    return f'''<?xml version="1.0" encoding="utf-8"?><DOCUMENT><BODY><SECTION-1><TITLE ATOC="Y">1. 사업의 개요</TITLE><P>{said}</P>
{row}</SECTION-1><SECTION-1><TITLE ATOC="Y">4. 재무제표</TITLE><P>뒤쪽 글 9,999원<!-- 설명 --></P></SECTION-1></BODY></DOCUMENT>'''.encode()


@case
def 영어_이름에_따옴표가_있어도_끝까지_읽는다(_):
    want = [("title", "1. 사업의 개요"), ("text", "매출은 <당기> 1,234백만원이고 R&D와 H&M은 &lsquo;별도&rsquo;입니다"), ("row", "유동자산 | 5,678"), ("title", "4. 재무제표"), ("text", "뒤쪽 글 9,999원")]
    for name in ('Current assets', '"Advance payments', 'Disposal of shares "', 'income ("FVOCI") assets', '', '"'):
        for tail in (' WIDTH="141" ALIGN="LEFT"', ''):
            got = to_blocks(xml(f'<TE ENG="{name}"{tail}>유동자산</TE>'))
            assert got == want, (name, tail, got)


@case
def 원문을_끝까지_읽지_못하면_알린다(_):
    whole = to_blocks(xml())
    text = xml().decode().split("?>", 1)[1]
    check(text, whole)
    for name, blocks in (("뒤가 잘림", whole[:-1]), ("가운데가 빠짐", whole[:2] + whole[3:]), ("숫자 하나가 다름", [(k, t.replace("5,678", "5,679")) for k, t in whole]), ("순서가 바뀜", whole[::-1]), ("아무것도 못 읽음", [])):
        try:
            check(text, blocks)
        except Unread as e:
            assert "자를 읽었고" in str(e)
        else:
            raise AssertionError(name)
    try:
        to_blocks(xml('<TE ALIGN=""LEFT">유동자산</TE>'))  # 아직 모르는 방식으로 태그가 깨진 원문
    except Unread:
        pass
    else:
        raise AssertionError("깨진 원문을 그냥 지나쳤다")


@case
def 태그_모양의_글자는_글자로_읽고_태그가_깨졌으면_알린다(_):
    said = "<STS> 합작계약과 <CG 2> 냉연, <A3> 규격 12개, H&M<PGBRK/> 지분"
    assert to_blocks(xml(said=said))[1:3] == [("text", "<STS> 합작계약과 <CG 2> 냉연, <A3> 규격 12개, H&M 지분"), ("row", "유동자산 | 5,678")]
    assert to_blocks(xml("<TE>합작<STS> 계약</TE>"))[2] == ("row", "합작<STS> 계약 | 5,678")
    try:
        to_blocks(xml("<TE>유동자산</TH>"))  # 글자는 모두 읽히지만 칸이 어긋날 수 있다
    except Unread as e:
        assert "태그가" in str(e) and "깨져" in str(e), e
    else:
        raise AssertionError("깨진 태그를 그냥 지나쳤다")


@case
def 끝까지_읽지_못한_보고서는_모델을_부르지_않고_멈춘다(d):
    def called(*_, **__):
        raise AssertionError("모델을 부르려고 했다")

    old = source.to_blocks, command.anthropic.Anthropic, command.ROOT, command.sys.argv
    source.to_blocks, command.anthropic.Anthropic = lambda _: to_blocks(xml('<TE ALIGN=""LEFT">유동자산</TE>')), called
    command.ROOT, command.sys.argv = Path(d), ["tieout", "삼성SDI"]
    source.blocks.cache_clear()
    try:
        command.main()
    except SystemExit as e:
        assert "삼성SDI: 원문을 끝까지 읽지 못했습니다" in str(e) and "검토를 시작하지 않았습니다" in str(e), e
    else:
        raise AssertionError("멈추지 않았다")
    finally:
        source.to_blocks, command.anthropic.Anthropic, command.ROOT, command.sys.argv = old
        source.blocks.cache_clear()
    assert not list(Path(d).iterdir()), "결과 파일을 만들었다"


@case
def 검토할_문장은_에이전트_쪽에서_가린다(_):
    said = "창고 임차료는 98,765백만원이고 보증금은 1,234,567백만원입니다"
    long = "가" * 570 + " | " + said
    r = Report("삼성SDI", BLOCKS + [("text", f"앞 글 5,000백만원입니다. {said}. 뒤 글 6,000백만원입니다"), ("title", "9. 상세표"), ("text", "(단위: 백만원)"), ("row", said), ("row", "다른 행 | 98,765"), ("row", long)])
    raw = r.search("창고 임차료 보증금")
    assert any("98,765백만원(=988억원)이고 보증금은 1,234,567백만원(=1조 2,346억원)입니다" in c["text"] for c in raw["chunks"]), "서버는 가리지 않는다"
    got = "\n".join(c["text"] for c in hide(raw, said)["chunks"])
    assert "보증금은 1,234" not in got and f"5,000백만원(=50.0억원)입니다. {MASK}. 뒤 글 6,000백만원(=60.0억원)입니다" in got
    assert [x["row"] for x in hide(r.find_number("98,765백만원"), said)["rows"]] == ["다른 행 | 98,765(=988억원)"], "잘린 행에 앞부분만 보여도 뺀다"
    assert hide(r.find_number("1,234,567백만원"), said) == {"status": "ok", "accounts": [], "rows": [], "message": NOWHERE}


@case
def MCP_서버를_따로_띄워도_결과가_같다(_):
    with Lookup() as look:  # 제품이 실제로 띄우는 서버
        tools = look.portal.call(look.client.list_tools).tools
        assert {t.name: (t.description, sorted(t.input_schema["required"]), t.annotations.read_only_hint) for t in tools} == {
            t["name"]: (t["description"], sorted(["company", *t["input_schema"]["required"]]), True) for t in (FIND, SEARCH, FINANCIALS)}
    r = Report("삼성SDI")
    assert r.look("find_number", number="2,177억원")["rows"] and r.look("search_report", query="매입채무 감소")["chunks"], "비교할 결과가 비어 있다"
    with Lookup("eval.fixture") as look:  # 같은 서버에 테스트용 자료를 물린 것
        for name, args in (("find_number", {"number": "2,177억원"}), ("find_number", {"number": "없음"}), ("search_report", {"query": "매입채무 감소"}),
                           ("get_financials", {"fs_div": "CFS", "statement": "IS"}), ("get_financials", {"fs_div": "X", "statement": "IS"})):
            assert json.dumps(look("삼성SDI", name, **args)) == json.dumps(r.look(name, **args)), (name, args)
        try:
            look("없는회사", "search_report", query="매출")
        except Down as e:
            assert "받아 둔 회사: " in str(e) and "삼성SDI" in str(e)
        else:
            raise AssertionError("없는 회사를 그냥 지나쳤다")


@case
def 조회_서버가_멈추면_근거_없음으로_보지_않고_검토를_멈춘다(d):
    def look(*_, **k):
        raise Down("조회 서버가 답하지 않아 멈췄습니다")
    job, called, page = go(d, workers=1, look=look)
    assert "조회 서버" in job.stop and called == {WRONG} and not list(job.folder.glob("*.json")) and top(page) == [0, 0, 7], (called, top(page))


if __name__ == "__main__":
    failed = 0
    for f in CASES:
        with tempfile.TemporaryDirectory() as d:
            try:
                f(d)
                print("통과 ", f.__name__.replace("_", " "))
            except AssertionError as e:
                failed += 1
                print("실패 ", f.__name__.replace("_", " "), "|", e, "| 줄", e.__traceback__.tb_next.tb_lineno)
    print(f"{len(CASES) - failed}/{len(CASES)}")
    raise SystemExit(bool(failed))
