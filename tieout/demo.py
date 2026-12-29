"""브라우저로 보는 데모. 저장된 결과는 키 없이 보이고, 키가 있으면 다른 회사도 새로 검토한다.

python -m tieout.demo    # http://localhost:8000

새로 검토하는 순서: 보고서 받기(무료) → 문장 수와 예상 비용 확인 → 검토 → 결과. 비용이 겹치지 않게 한 번에 한 회사만 한다.
"""
import argparse
import os
import traceback
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import lru_cache
from html import escape
from threading import Lock, Thread
from urllib.parse import quote, urlsplit

import anthropic
import uvicorn
from dotenv import load_dotenv
from starlette.applications import Starlette
from starlette.responses import HTMLResponse, RedirectResponse
from starlette.routing import Route

from tieout.dart import FS, REPORTS as KINDS, ROOT, YEARS, companies, fetched, raw_path
from tieout.fetch import Failed, download, financials
from tieout.lookup import Lookup
from tieout.page import CSS, WAITING, back, counts
from tieout.parse import Unread
from tieout.pipeline import Job, run
from tieout.report import Report
from tieout.sentences import rcept_no, to_review

SAMPLES, REPORTS = ROOT / "docs", ROOT / "reports"  # 저장소에 넣어 둔 결과, 새로 검토한 결과
USD = 0.0052  # 문장 하나의 평균 비용. 삼성SDI와 SK하이닉스 104문장에서 잰 값
MORE = """
form{display:inline} button{font:inherit;font-weight:600;padding:8px 18px;border:0;border-radius:4px;background:#1a56b0;color:#fff;cursor:pointer}
.act{margin-top:22px} .act>*+*{margin-left:16px} .pick{list-style:none;margin:0;padding:0} .pick li{padding:12px 0;border-bottom:1px solid #d5dae1} .pick a{font-size:18px;font-weight:600;margin-right:10px}
.names{margin:12px 0;line-height:2.1} .names>*{margin-right:14px;white-space:nowrap;display:inline-block} progress{width:100%;height:14px;margin-top:22px}
"""


@dataclass
class Work:
    """지금 하는 일 하나: 보고서 받기(job 없음)나 검토."""
    company: str
    job: Job | None = None
    error: str = ""
    over: bool = False


now, LOCK = None, Lock()
report_of = lru_cache(maxsize=4)(Report)


def begin(work, do):
    """일을 뒤에서 시작한다. 이미 하는 일이 있으면 시작하지 않는다."""
    global now
    with LOCK:
        if now and not now.over:
            return
        now = work

    def go():
        try:
            do()
            work.error = work.job.stop if work.job else ""
        except (Failed, Unread) as e:
            work.error = str(e)
        except Exception as e:  # 받을 때 난 오류에는 인증키가 든 주소가 있을 수 있어 종류만 적는다
            work.error = f"예상하지 못한 오류로 멈췄습니다 ({type(e).__name__})."
            if work.job:
                traceback.print_exc()
        work.over = True

    Thread(target=go, daemon=True).start()


def fetch(company):
    if not financials([company]):
        raise Failed("재무제표 일부를 받지 못했습니다. 다시 누르면 남은 것만 받습니다.")
    download({company: rcept_no(company)})


def review(job):
    with job.look:
        run(job)


def new_job(company, client=None, look=None, max_usd=0.0):
    return Job(client, report_of(company), look, REPORTS / company, REPORTS / f"{company}.html", max_usd=max_usd)


def saved(company):
    """저장된 결과 화면과 거기 적힌 (확인해 볼 곳, 검토한 문장) 수. 두 군데 다 있으면 더 많이 검토한 쪽. 없으면 None."""
    found = []
    for folder in (REPORTS, SAMPLES):
        path = folder / f"{company}.html"
        if path.exists():
            page = path.read_text(encoding="utf-8")
            look, done = counts(page)
            found += [(page, look, done)] if done else []
    return max(found, key=lambda f: f[2], default=None)


def missing(company):
    """새로 검토하려면 있어야 하는데 없는 키"""
    need = ["ANTHROPIC_API_KEY", *([] if fetched(company) else ["DART_API_KEY"])]
    return [k for k in need if not os.environ.get(k, "").strip()]


def show(title, body, refresh=False, status=200):
    again = '<meta http-equiv="refresh" content="2">' if refresh else ""
    return HTMLResponse(f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">{again}<title>{title}</title><style>{CSS}{MORE}</style></head>
<body><main>
<h1>{title}</h1>
{body}
</main></body></html>
""", status)


def link(where, company, text):
    return f'<a href="/{where}/{quote(company)}">{text}</a>'


def button(where, company, text):
    return f'<form method="post" action="/{where}/{quote(company)}"><button>{text}</button></form>'


def go_to(where, company):
    return RedirectResponse(f"/{where}/{quote(company)}", 303)


def need_keys(names):
    return (f'<p>새로 검토하려면 {"와 ".join(names)}가 필요합니다. 저장된 결과는 키 없이 볼 수 있습니다.</p>'
            '<p class="sub">.env.example을 .env로 복사해 키를 적고 다시 켜세요.</p>')


def known(f):
    """companies.csv에 있는 회사만 받는다. 버튼(POST)은 이 화면에서 누른 것만 받는다. 다른 웹사이트가 몰래 보낸 요청으로 비용이 나가면 안 된다."""
    def inner(request):
        company, origin = request.path_params["company"], request.headers.get("origin")
        if company not in companies():
            return show("없는 회사입니다", '<p><a href="/">처음으로</a></p>', status=404)
        if request.method == "POST" and origin and urlsplit(origin).netloc != request.headers.get("host"):
            return show("다른 사이트에서 온 요청이라 받지 않았습니다", '<p><a href="/">처음으로</a></p>', status=403)
        return f(company)
    return inner


def home(_):
    done = {c: s for c in companies() if (s := saved(c))}
    rows = "".join(f'<li>{link("result", c, escape(c))}<span class="sub">확인해 볼 곳 {look} · 검토한 문장 {n}{" · " + link("new", c, "이어서 검토") if WAITING in page else ""}</span></li>'
                   for c, (page, look, n) in done.items())
    others = [c for c in companies() if c not in done]
    lacking = {c: missing(c) for c in others}
    names = "".join(f"<span>{escape(c)}</span>" if lacking[c] else link("new", c, escape(c)) for c in others)
    busy = f'<p class="act">지금 {escape(now.company)}를 {"검토하고" if now.job else "받고"} 있습니다. {link("progress", now.company, "진행 상황 보기")}</p>' if now and not now.over else ""
    keys = max(lacking.values(), key=len, default=[])
    return show("사업보고서 숫자 검토", f"""<p class="sub">2024년 사업보고서 글에 적힌 숫자를 같은 보고서의 재무제표·주석·표와 맞춰 보고, 다른 곳을 근거와 함께 보여 줍니다.</p>{busy}
<h2>검토한 회사</h2>
<ul class="pick">{rows}</ul>
<h2>다른 회사 새로 검토하기</h2>
<div class="names">{names}</div>
{need_keys(keys) if keys else '<p class="sub">시작하기 전에 문장 수와 예상 비용을 보여 드립니다.</p>'}""")


@known
def result(company):
    """저장된 결과 화면을 그대로 보여 준다. 처음으로 돌아가는 줄만 더한다."""
    found = saved(company)
    return HTMLResponse(back(found[0], "/")) if found else RedirectResponse("/", 303)


@known
def new(company):
    """검토를 시작하기 전에 문장 수와 예상 비용을 보여 주고 확인을 받는다."""
    title, back = f"{escape(company)} 새로 검토", '<a href="/">취소</a>'
    if now and not now.over:
        return go_to("progress", now.company)
    if missing(company):
        return show(title, need_keys(missing(company)) + '<p class="act"><a href="/">처음으로</a></p>')
    if not fetched(company):
        return show(title, f"""<p>먼저 OpenDART에서 재무제표와 사업보고서 원문을 받습니다. 여기까지는 비용이 들지 않습니다.</p>
<p class="sub">받고 나면 검토할 문장 수와 예상 비용을 보여 드립니다.</p><div class="act">{button("fetch", company, "보고서 받기")}{back}</div>""")
    try:
        job = new_job(company)
    except Unread as e:
        return show(title, f'<p>{escape(str(e))} 검토를 시작하지 않았습니다.</p><p class="act"><a href="/">처음으로</a></p>')
    n, done, usd, cap = plan(job)
    return show(title, f"""<div class="top"><div>검토할 문장<b>{n}</b></div><div>예상 비용<b>약 ${usd:.2f}</b></div><div>비용 한도<b>${cap:.2f}</b></div></div>
<p class="sub act">{f"이미 끝난 {done}문장은 빼고 셌습니다. " if done else ""}예상 비용은 문장당 평균 ${USD}로 어림한 값이라 실제와 다를 수 있습니다. 한도를 넘으면 스스로 멈춥니다. 비용은 .env에 적은 Anthropic 계정으로 청구됩니다.</p>
<div class="act">{button("start", company, "검토 시작")}{back}</div>""")


def plan(job):
    """(이번에 돌릴 문장 수, 이미 끝난 문장 수, 예상 비용, 비용 한도)"""
    items, _ = to_review(job.report.company, job.report.blocks)
    n = sum(not job.path(x).exists() for x in items)
    return n, len(items) - n, n * USD, max(0.1, n * USD * 2)


@known
def fetch_it(company):
    if not missing(company) and not fetched(company):
        begin(Work(company), lambda: fetch(company))
    return go_to("progress", company)


@known
def start(company):
    if missing(company) or not fetched(company):
        return go_to("new", company)
    cap = plan(new_job(company))[3]
    job = new_job(company, anthropic.Anthropic(max_retries=6), Lookup(), cap)
    begin(Work(company, job), lambda: review(job))
    return go_to("progress", company)


@known
def stop(company):
    if now and now.company == company and now.job and not now.over:
        now.job.stop = "검토를 멈췄습니다."
    return go_to("progress", company)


@known
def progress(company):
    w = now
    if not w or w.company != company:
        return go_to("progress", w.company) if w and not w.over else go_to("new", company)
    name, job = escape(company), w.job
    if not w.over and not job:
        paths = [raw_path(companies()[company]["corp_code"], y, r, f) for y in YEARS for r in KINDS for f in FS]
        n = sum(p.exists() for p in paths)
        return show(f"{name} 보고서를 받고 있습니다", f'<progress max="{len(paths) + 1}" value="{n}"></progress><p class="sub">재무제표 {n}/{len(paths)}{" · 원문 받는 중" if n == len(paths) else ""}</p>', True)
    if not w.over:
        end = '<span class="sub">하고 있던 문장까지만 끝내고 멈춥니다.</span>' if job.stop else button("stop", company, "멈추기")
        return show(f"{name} 검토하고 있습니다", f"""<progress max="{job.todo or 1}" value="{job.done}"></progress>
<p>{f"{job.todo}문장 중 {job.done}문장 끝남" if job.todo else "준비하고 있습니다"} · 지금까지 ${job.spent:.3f}</p>
<p class="sub">이 창을 닫아도 계속됩니다.</p><div class="act">{end}</div>""", True)
    if not w.error:
        return go_to("result" if job else "new", company)
    seen = link("result", company, "지금까지의 결과 보기") if job and saved(company) else ""
    kept = f'<p class="sub">이번에 {job.done}문장을 끝냈고 ${job.spent:.3f}가 들었습니다. 끝난 문장은 저장돼 있어 이어서 하면 남은 문장만 돕니다.</p>' if job and job.done else ""
    return show(f"{name} {'검토를 마치지 못했습니다' if job else '보고서를 받지 못했습니다'}",
                f'<p>{escape(w.error)}</p>{kept}<p class="act">{link("new", company, "이어서 하기")}{seen}<a href="/">처음으로</a></p>')


@asynccontextmanager
async def closing(_):
    yield
    if now and now.job:  # 끌 때 기다리던 문장까지 돌지 않게 한다
        now.job.stop = now.job.stop or "데모를 꺼서 멈췄습니다."


app = Starlette(lifespan=closing, routes=[
    Route("/", home), Route("/result/{company}", result), Route("/new/{company}", new), Route("/progress/{company}", progress),
    Route("/fetch/{company}", fetch_it, methods=["POST"]), Route("/start/{company}", start, methods=["POST"]), Route("/stop/{company}", stop, methods=["POST"])])


def main():
    ap = argparse.ArgumentParser(prog="python -m tieout.demo")
    ap.add_argument("--host", default="127.0.0.1", help="기본은 이 컴퓨터에서만 열린다")
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args()
    load_dotenv()
    print(f"브라우저에서 http://localhost:{a.port} 를 여세요.", flush=True)
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
