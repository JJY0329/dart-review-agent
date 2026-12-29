"""데모를 mock 모델과 mock OpenDART로 확인한다. 모델도 네트워크도 쓰지 않아 비용이 없다.

python -m eval.demotest
"""
import contextlib
import io
import logging
import os
import tempfile
import time
from pathlib import Path
from threading import Event
from unittest.mock import patch

import requests
from starlette.testclient import TestClient

import tieout.dart as dart
import tieout.demo as demo
import tieout.fetch as source
from eval.pagetest import BLOCKS, LOST, NONE, PART, SAME, WRONG, Client
from tieout.lookup import Lookup
from tieout.parse import Unread
from tieout.report import Report
from tieout.server import serve

for name in ("httpx", "httpx2"):
    logging.getLogger(name).setLevel(logging.WARNING)  # 요청마다 찍는 줄을 끈다
KEY = "비밀키1234"
BOTH = {"ANTHROPIC_API_KEY": KEY, "DART_API_KEY": KEY}
CASES = []


def case(f):
    CASES.append(f)
    return f


@contextlib.contextmanager
def site(folder, keys={}, client=None, ready=True, report=None):
    """빈 폴더에서 켠 데모. ready이면 보고서를 이미 받아 둔 것으로 본다. 모델을 부르면 made에 남는다."""
    made = []

    def model(**_):
        made.append(1)
        return client or Client()

    fake = Report("삼성SDI", BLOCKS)
    fake.company = "이마트"
    demo.now = None
    demo.report_of.cache_clear()
    with (patch.dict(os.environ, {"ANTHROPIC_API_KEY": "", "DART_API_KEY": "", **keys}), patch.object(demo, "REPORTS", Path(folder)),
          patch.object(demo.anthropic, "Anthropic", model), patch.object(demo, "report_of", report or (lambda _: fake)),
          patch.object(demo, "fetched", (lambda _: ready) if isinstance(ready, bool) else ready), patch.object(demo, "Lookup", lambda: Lookup(serve(lambda _: fake))),
          contextlib.redirect_stdout(io.StringIO()), TestClient(demo.app, base_url="http://localhost:8000") as web):
        yield web, made
        wait()


def wait():
    end = time.time() + 20
    while demo.now and not demo.now.over:
        assert time.time() < end, "끝나지 않는다"
        time.sleep(0.02)


@case
def 키가_없어도_저장된_두_회사의_결과가_그대로_보인다(d):
    with site(d, ready=False) as (web, made):
        first = web.get("/").text
        assert "검토한 문장 55" in first and "검토한 문장 49" in first and 'href="/new/' not in first, first
        assert "ANTHROPIC_API_KEY와 DART_API_KEY가 필요합니다" in first and "현대모비스" in first
        for c in ("삼성SDI", "SK하이닉스"):
            page = web.get(f"/result/{c}").text
            assert page.count("회사 고르기") == page.count('href="/"') == 1 and page == demo.back((demo.SAMPLES / f"{c}.html").read_text(encoding="utf-8"), "/")


@case
def 키가_없으면_새로_검토할_수_없다(d):
    for ready in (True, False):
        with site(d, ready=ready) as (web, made):
            page = web.get("/new/이마트").text
            assert "ANTHROPIC_API_KEY" in page and "<button>" not in page and ("DART_API_KEY" in page) != ready
            for where in ("fetch", "start"):
                assert "<button>" not in web.post(f"/{where}/이마트").text
            assert not made and demo.now is None and not list(Path(d).iterdir())


@case
def 문장_수와_예상_비용을_보고_눌러야_시작한다(d):
    with site(d, BOTH) as (web, made):
        assert 'href="/new/%EC%9D%B4%EB%A7%88%ED%8A%B8"' in web.get("/").text
        page = web.get("/new/이마트").text
        assert "검토할 문장<b>5</b>" in page and "약 $0.03" in page and "$0.10" in page and "검토 시작" in page and KEY not in page
        assert not made and demo.now is None and web.get("/start/이마트").status_code == 405, "확인하기 전에 시작했다"
        web.post("/start/이마트")
        wait()
        page = web.get("/progress/이마트")
        assert page.url.path.startswith("/result/") and "이마트 2024년 사업보고서 숫자 검토" in page.text and "98,765백만원" in page.text
        assert len(made) == 1 and "확인해 볼 곳 1 · 검토한 문장 5" in web.get("/").text and "이어서 검토" not in web.get("/").text


@case
def 검토하는_동안_진행_상황이_보이고_두_번_눌러도_한_번만_돈다(d):
    gate, client = Event(), Client()
    create = client.create

    def slow(messages, **k):
        if not messages[0]["content"].endswith("검토할 문장: " + WRONG):
            gate.wait(20)
        return create(messages, **k)

    client.create = slow
    with site(d, BOTH, client) as (web, made):
        web.post("/start/이마트")
        first = demo.now
        while not first.job.done:
            time.sleep(0.02)
        page = web.get("/progress/이마트").text
        assert "5문장 중 1문장 끝남" in page and 'http-equiv="refresh"' in page and "$0.0" in page, page
        web.post("/start/이마트")
        assert demo.now is first and web.get("/new/현대모비스").url.path.startswith("/progress/") and "진행 상황 보기" in web.get("/").text
        web.post("/stop/이마트")
        assert "하고 있던 문장까지만" in web.get("/progress/이마트").text
        gate.set()
        wait()
        page = web.get("/progress/이마트").text
        assert "검토를 멈췄습니다" in page and "이어서 하기" in page and "지금까지의 결과 보기" in page


@case
def API_오류로_멈추면_알리고_이어서_할_수_있다(d):
    with site(d, BOTH, Client([PART, NONE, SAME, LOST])) as (web, made):
        web.post("/start/이마트")
        wait()
        page = web.get("/progress/이마트").text
        assert "API 오류 529" in page and "이어서 하기" in page and 'http-equiv="refresh"' not in page
    n = len(list(Path(d).glob("이마트/*.json")))
    with site(d, BOTH) as (web, made):
        assert ("이어서 검토" in web.get("/").text) == bool(n)
        page = web.get("/new/이마트").text
        assert f"검토할 문장<b>{5 - n}</b>" in page and (f"이미 끝난 {n}문장" in page) == bool(n)
        web.post("/start/이마트")
        wait()
        assert "검토한 문장 5" in web.get("/").text and "이어서 검토" not in web.get("/").text


@case
def 하나도_못_끝낸_결과는_저장된_결과를_가리지_않는다(d):
    with site(d, BOTH, Client([WRONG, PART, NONE, SAME, LOST])) as (web, made):
        web.post("/start/이마트")
        wait()
        assert (Path(d) / "이마트.html").exists() and demo.saved("이마트") is None and "0문장을" not in (page := web.get("/progress/이마트").text) and "지금까지의 결과 보기" not in page
        (Path(d) / "삼성SDI.html").write_text((Path(d) / "이마트.html").read_text(encoding="utf-8"), encoding="utf-8")
        assert "검토한 문장 55" in web.get("/").text


@case
def 보고서를_못_받으면_인증키_없이_알린다(d):
    def fail(self, url, params, **k):
        raise requests.ConnectionError(f"{url}?crtfc_key={params['crtfc_key']}")

    def odd(names):
        raise ValueError(f"https://opendart.fss.or.kr?crtfc_key={KEY}")

    err = io.StringIO()
    for broken in (patch.object(requests.Session, "get", fail), patch.object(demo, "financials", odd)):
        with broken, patch.object(source.time, "sleep"), patch.object(source, "RAW", Path(d)), patch.object(dart, "RAW", Path(d)), contextlib.redirect_stderr(err), site(d, BOTH, ready=False) as (web, made):
            assert "보고서 받기" in web.get("/new/이마트").text
            web.post("/fetch/이마트")
            wait()
            page = web.get("/progress/이마트").text
            assert "보고서를 받지 못했습니다" in page and "이어서 하기" in page and KEY not in page + err.getvalue(), page
    assert "ValueError" in page and not made


@case
def 보고서를_받으면_문장_수를_보여_준다(d):
    got = []
    with patch.object(demo, "financials", lambda names: not got.append(names)), patch.object(demo, "download", got.append), site(d, BOTH, ready=lambda _: len(got) == 2) as (web, made):
        web.post("/fetch/이마트")
        wait()
        page = web.get("/progress/이마트")
        assert page.url.path.startswith("/new/") and "검토할 문장<b>5</b>" in page.text, page.text
        assert got[0] == ["이마트"] and list(got[1]) == ["이마트"], got


@case
def 끝까지_읽지_못한_보고서는_시작하지_않는다(d):
    def broken(_):
        raise Unread("원문을 끝까지 읽지 못했습니다.")
    with site(d, BOTH, report=broken) as (web, made):
        page = web.get("/new/이마트").text
        assert "끝까지 읽지 못했습니다" in page and "<button>" not in page and not made


@case
def 다른_사이트에서_온_요청과_없는_회사는_받지_않는다(d):
    with site(d, BOTH) as (web, made):
        for origin in ("https://example.com", "null", "http://localhost:9999"):
            assert web.post("/start/이마트", headers={"origin": origin}).status_code == 403
        for path in ("/result/없는회사", "/new/..%2F..%2F.env", "/result/.env"):
            assert web.get(path).status_code == 404, path
        assert not made and demo.now is None
        assert web.post("/start/이마트", headers={"origin": "http://localhost:8000"}).status_code == 200 and made


@case
def 끄면_남은_문장을_시작하지_않는다(d):
    gate, client = Event(), Client()
    create = client.create
    client.create = lambda messages, **k: (gate.wait(20), create(messages, **k))[1]
    with site(d, BOTH, client) as (web, made):
        web.post("/start/이마트")
        job = demo.now.job
        while not job.todo:
            time.sleep(0.02)
        web.__exit__(None, None, None)
        assert "꺼서" in job.stop
        gate.set()
        wait()
        web.__enter__()
        assert job.done <= 4 < job.todo == 5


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
