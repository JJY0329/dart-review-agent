"""GitHub Pages에 올릴 화면을 docs/에 만든다: 회사를 고르는 첫 화면(index.html)과 회사별 결과. 모델을 부르지 않는다.

python -m tieout.site 삼성SDI SK하이닉스    # reports/에 있는 결과를 가져온다
"""
import re
import sys
from html import escape
from urllib.parse import quote

from tieout.dart import ROOT
from tieout.page import CSS, LOOK, MARKS, SEEN, back, counts, tally

MORE = """
.pick{list-style:none;margin:0;padding:0} .pick li{padding:14px 0;border-bottom:1px solid #d5dae1} .pick a{font-size:18px;font-weight:600}
dl{margin-top:14px}
"""


def row(company, page):
    look, done = counts(page)
    source = re.search(r"자료: (.+?), DART 접수번호 <a[^>]*>(\d+)</a>", page)
    marks = tally(re.findall(f"{SEEN}: ([^<]+)</b>", page))
    return (f'<li><a href="{quote(company)}.html">{escape(company)}</a>'
            f'<p class="sub">{LOOK} {look}{f" ({marks})" if marks else ""} · 검토한 문장 {done}</p>'
            f'<p class="sub">자료: {source[1]}, DART 접수번호 {source[2]}</p></li>')


def build(companies, source=ROOT / "reports", target=ROOT / "docs"):
    pages = {c: (source / f"{c}.html").read_text(encoding="utf-8") for c in companies}
    for c, page in pages.items():
        (target / f"{c}.html").write_text(back(page, "./"), encoding="utf-8")
    title = "사업보고서 숫자 검토"
    (target / "index.html").write_text(f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>{CSS}{MORE}</style></head>
<body><main>
<h1>{title}</h1>
<p class="sub">AI가 2024년 사업보고서 글에 적힌 숫자를 같은 보고서의 재무제표·주석·표와 맞춰 보고, 다른 곳을 근거와 함께 짚은 결과입니다.</p>
<h2>회사 고르기</h2>
<ul class="pick">{"".join(row(c, p) for c, p in pages.items())}</ul>
<h2>{SEEN}</h2>
<dl>{"".join(f"<dt>{m}</dt><dd>{what}</dd>" for m, what in MARKS.items())}</dl>
<p class="sub from">자료의 원문은 금융감독원 전자공시시스템(DART)에서 볼 수 있습니다. 이 회사들과 관계없이 만든 개인 프로젝트입니다.</p>
</main></body></html>
""", encoding="utf-8")


if __name__ == "__main__":
    build(sys.argv[1:] or sys.exit("회사 이름을 적어 주세요."))
