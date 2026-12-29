"""검토 결과를 브라우저로 여는 HTML 파일 하나로 만든다. 바깥 파일이나 스크립트를 쓰지 않는다."""
import csv
import re
from collections import Counter
from html import escape

from tieout.change import changes, figures, wording
from tieout.dart import ROOT
from tieout.evidence import CELL, find, looked, places, proof, standing
from tieout.money import mark, say, unmark
from tieout.tools import NUMBER

LOOK, PART, NONE, SAME = "확인해 볼 곳", "일부 확인", "확인불가", "일치"
WAITING = "아직 돌리지 않음"
DART = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo="
CHECKED = ROOT / "checked.csv"  # 지적을 원문과 대조해 적어 둔 판단
SEEN = "원문과 대조한 결과"
ORDER = {"오기": 0, "볼 만함": 1, "오탐": 3}  # 보여 주는 순서. 아직 대조하지 않은 지적(2)은 오탐보다 먼저 보인다
MARKS = {"오기": "보고서의 글이 틀렸습니다", "볼 만함": "틀렸다고 할 수는 없지만 확인하거나 고칠 만합니다", "오탐": "글이 맞는데 AI가 틀렸다고 지적했습니다"}
CSS = """
body{margin:0;background:#fff;color:#1c2430;font:16px/1.6 "Apple SD Gothic Neo","Malgun Gothic","Noto Sans KR","Noto Sans CJK KR",sans-serif;word-break:keep-all;overflow-wrap:anywhere}
main{max-width:860px;margin:0 auto;padding:36px 20px 80px}
h1{font-size:25px;line-height:1.35;margin:0 0 6px} h2{font-size:20px;margin:40px 0 0;padding-bottom:8px;border-bottom:2px solid #1c2430} h3{font-size:15px;margin:0;padding-top:8px}
a,summary{color:#1a56b0} summary{cursor:pointer} p,dd{margin:0} mark{background:#ffe08a;color:inherit;padding:1px 2px}
.sub{color:#5b6675;font-size:14px}
.top{display:grid;grid-template-columns:repeat(3,1fr);margin:22px 0 0;border-top:1px solid #d5dae1;border-bottom:1px solid #d5dae1;font-size:14px}
.top div{padding:10px 12px 10px 0} .top b{display:block;font-size:30px;line-height:1.2;font-variant-numeric:tabular-nums} .top .hot b{color:#b3370f}
.item{padding:22px 0 18px;border-bottom:1px solid #d5dae1} .item>*+*{margin-top:8px}
.head{display:flex;justify-content:space-between;align-items:flex-start;gap:16px}
.change{display:flex;flex-wrap:wrap;align-items:flex-end;gap:2px 14px;font-size:24px;font-weight:700;line-height:1.35;font-variant-numeric:tabular-nums} .change+.change{margin-top:6px}
.change small{display:block;font-size:12px;font-weight:400;color:#5b6675} .change i{font-style:normal;font-weight:400;color:#5b6675} .change .none{font-size:17px} .change+.change small{display:none}
.change.say{font-size:18px;font-weight:400} .say b{font-weight:700}
.kind{flex:none;font-size:13px;font-weight:700;padding:3px 9px;border:1px solid #b3370f;border-radius:4px;color:#b3370f} .kind.typo{background:#b3370f;color:#fff}
.proof{font-size:15px} .proof b{font-weight:600}
.seen{font-size:15px;padding:8px 12px;background:#f3f5f8;border-radius:4px} .seen b{margin-right:6px} .seen .typo{color:#b3370f}
.more>summary{font-size:14px} .more>*+*{margin-top:12px}
.list{border-bottom:1px solid #d5dae1} .list>summary{padding:14px 0;font-size:17px;font-weight:600;color:#1c2430} .list ul{list-style:none;margin:0 0 12px;padding:0}
.list li{padding:8px 0;border-top:1px solid #e8ebef;font-size:15px} .list li p{white-space:nowrap;overflow:hidden;text-overflow:ellipsis} .list li:focus p{white-space:normal}
.from{margin-top:32px}
dl{display:grid;grid-template-columns:104px 1fr;gap:6px 12px;margin:0;font-size:15px} dt{color:#5b6675;font-size:14px}
.wide{overflow-x:auto} table{border-collapse:collapse;font-size:14px;line-height:1.5;min-width:50%}
caption{text-align:left;font-weight:600;padding-bottom:6px} caption span{font-weight:400;color:#5b6675}
th,td{border:1px solid #d5dae1;padding:5px 9px;text-align:right;font-weight:400;font-variant-numeric:tabular-nums;white-space:nowrap}
th{background:#f3f5f8;color:#3d4756} td:first-child,th:first-child{text-align:left;white-space:normal;min-width:120px} td small{color:#5b6675}
.num{font-weight:600;font-size:15px;margin-top:10px} .num span{font-weight:400;color:#5b6675;font-size:14px} .group>*+*{margin-top:8px}
ol{margin:6px 0 0;padding-left:24px;font-size:14px} ol span{color:#5b6675}
blockquote{margin:0;padding:10px 14px;background:#f3f5f8;font-size:14px}
@media(max-width:560px){h1{font-size:21px}.top b{font-size:24px}.change{font-size:20px}dl{grid-template-columns:1fr;gap:0}dd{margin-bottom:8px}}
"""


def kind_of(record):
    v = (record["submission"] or {}).get("verdict")
    return LOOK if v in ("불일치", "표기오류") else v if v in (PART, SAME) else NONE


def checked(company):
    """{AI가 틀렸다고 옮긴 부분: (판단, 이유)}. AI가 다시 돌아 다른 곳을 짚으면 옛 판단은 붙지 않는다."""
    if not CHECKED.exists():
        return {}
    with open(CHECKED, encoding="utf-8") as f:
        return {r["wrong_text"]: (r["mark"], r["why"]) for r in csv.DictReader(f) if r["company"] == company}


def tally(marks):
    n = Counter(marks)
    return " · ".join(f"{m} {n[m]}" for m in MARKS if n[m])


def back(page, href):
    """결과 화면 맨 위에 회사 고르는 화면으로 돌아가는 줄을 넣는다. docs/의 화면에 이미 있는 줄은 바꾼다."""
    line = '\n<p class="sub"><a href="{}">← 회사 고르기</a></p>'
    return page.replace(line.format("./"), "").replace("<main>", "<main>" + line.format(href), 1)


def counts(page):
    """결과 화면에 적힌 (확인해 볼 곳, 검토한 문장) 수"""
    return tuple(map(int, re.findall(r"<b>(\d+)</b></div>", page)[:2]))


def lit(sentence, part, texts):
    """문장에서 문제가 되는 숫자만 칠한다. 같은 숫자가 여러 번 나올 수 있어 AI가 틀렸다고 옮긴 부분(part) 안에서 먼저 찾는다."""
    start = max(sentence.find(part), 0) if part else 0
    spots = []
    for t in texts:
        at = sentence.find(t, start)
        at = at if at >= 0 else sentence.find(t)
        if at >= 0 and all(at >= e or at + len(t) <= b for b, e in spots):
            spots.append((at, at + len(t)))
    out, last = "", 0
    for b, e in sorted(spots):
        out += f"{escape(sentence[last:b])}<mark>{escape(sentence[b:e])}</mark>"
        last = e
    return out + escape(sentence[last:])


def digits(text, marks):
    """근거로 댄 숫자를 칠한다."""
    out, at = "", 0
    for m in NUMBER.finditer(text):
        if m[0].replace(",", "") in marks:
            out += escape(text[at:m.start()]) + f"<mark>{escape(m[0])}</mark>"
            at = m.end()
    return out + escape(text[at:])


def cell(text, marks, unit):
    """표의 한 칸. 근거로 댄 금액에는 글의 표기와 견주기 쉽게 조·억 표기를 붙인다."""
    out = digits(text, marks)
    won = [say(w) for n, w in unmark(mark(text, unit))[1] if n in marks] if unit else []
    return out + (f"<br><small>{won[0]}</small>" if won and won[0] else "")


def table(t):
    """근거 표에서 필요한 행만 보여 준다. 원문에서 합쳐진 칸 때문에 칸 수가 다르면, 행은 첫 칸을 늘리고 짧은 머리글은 한 줄로 적는다."""
    title = escape(t["title"])
    if not t["row"]:
        return f"<blockquote><b>{title}</b><br>{digits(t['rows'][0], t['marks'])}</blockquote>"
    rows = [r.split(CELL) for r in t["rows"]]
    head = [h.split(CELL) for h in t["head"]]
    head = [h for h in head if len(h) == 1 or any(c.strip() for c in h[1:])]  # '단기차입금:'처럼 첫 칸만 있는 줄은 첫 묶음의 소제목이라, 다른 행 위에 두면 잘못 읽힌다
    most = max(map(len, rows))
    width = max(most, *(len(h) for h in head)) if head else most

    def line(cells, tag, show):
        first = f' colspan="{width - len(cells) + 1}"' if len(cells) < width else ""
        return "<tr>" + "".join(f"<{tag}{first if i == 0 else ''}>{show(c)}</{tag}>" for i, c in enumerate(cells)) + "</tr>"

    top = "".join(line(h, "th", escape) if len(h) >= most else line([" ".join(filter(None, (c.strip() for c in h)))], "th", escape) for h in head)
    notes = "".join(f" <span>{escape(n)}</span>" for n in t["notes"])
    return (f'<div class="wide"><table><caption>{title}{notes}</caption><thead>{top}</thead><tbody>'
            + "".join(line(r, "td", lambda c: cell(c, t["marks"], t["unit"])) for r in rows) + "</tbody></table></div>")


def fields(*pairs):
    return "<dl>" + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in pairs if v) + "</dl>"


def in_tables(report, sentence):
    """문장의 금액마다 같은 값이 있는 표. AI가 아니라 코드가 찾은 것이라 AI의 설명이 맞는지 견주어 볼 수 있다."""
    out = ""
    for text, tables, more in places(report, sentence):
        note = f" <span>이 밖에 {more}곳</span>" if more else "" if tables else " <span>같은 값이 있는 표 없음</span>"
        out += f'<p class="num">{escape(text)}{note}</p>' + "".join(map(table, tables))
    return f'<div class="group"><h3>문장의 숫자가 있는 표 (코드가 찾은 것)</h3>{out or "<p class=sub>문장에 금액이 없습니다.</p>"}</div>'


def line_of(found):
    """근거 한 줄: 표 제목 · 행 이름 · 값"""
    title, name, value = found
    name = name if len(name) <= 50 else name[:50] + "…"
    return " · ".join(filter(None, (escape(title), escape(name), f"<b>{escape(value)}</b>")))


def change(pair, there):
    """적힌 값 → AI가 본 값. 숫자는 같고 방향만 다르면 '증가', '감소'까지 적는다. there는 적힌 값이 있는 표이다."""
    w, r = pair
    turned = r and w["text"] == r["text"]
    mine, his = (f"{f['text']} {f['way']}" if turned else f["text"] for f in (w, r or w))
    if not r:  # 같은 값이 표에 있는데 '찾지 못함'이라고 적으면 거짓이 된다
        his = "AI가 숫자로 제시하지 않음" if there else "보고서에서 같은 값을 찾지 못함"
    return (f'<p class="change"><span><small>적힌 값</small>{escape(mine)}</span><i>→</i>'
            f'<span{"" if r else " class=none"}><small>AI가 본 값</small>{escape(his)}</span></p>')


def say_so(parts):
    """숫자는 맞고 표현만 틀린 지적은 AI가 제안한 문구를 그대로 보여 주고, 바뀐 곳을 굵게 적는다."""
    return f'<p class="change say"><span><small>AI가 제안한 문구</small>{"".join(f"<b>{escape(t)}</b>" if new else escape(t) for t, new in parts)}</span></p>'


def to_look(report, record, link, seen=None):
    """지적 하나. 네 줄만 보이고 나머지는 '자세히'에 접어 둔다. seen은 원문과 대조한 (판단, 이유)이고, 있으면 한 줄 더 보인다."""
    s, x = record["submission"], record["item"]
    pairs, words = changes(s), wording(s)
    wrong = s.get("wrong_text") or ""
    lit_up = [w["said"] if r and w["text"] == r["text"] else w["text"] for w, r in pairs]
    if words:  # 표현만 틀렸으면 맞는 숫자가 아니라 고쳐야 할 표현에 붙은 숫자를 본다
        lit_up, pairs = words[0], [(f, None) for t in words[0] for f in figures(t)]
    tables, sums, lost = find(report, x, record)
    found = proof(tables, sums, [r for _, r in pairs if r])
    did = looked(report, x, record["calls"])
    here = [standing(report, x["sentence"], w) for w, _ in pairs[:2]]
    head = say_so(words[1]) if words else "".join(map(change, pairs[:2], here)) or f'<p class="change"><span class="none"><small>적힌 부분</small>{escape(wrong)}</span></p>'
    more = f'<p class="sub">이 밖에 {len(pairs) - 2}개</p>' if len(pairs) > 2 and not words else ""
    return f"""<div class="item">
<div class="head"><div>{head}{more}</div><span class="kind{' typo' if s['verdict'] == '표기오류' else ''}">{s['verdict']}</span></div>
<p>{lit(x["sentence"], wrong, lit_up)}</p>
<p class="proof">근거: {line_of(found) if found else "AI가 든 숫자를 표에서 찾지 못함"}</p>
{"".join(f'<p class="proof">적힌 숫자가 있는 표: {line_of(h)}</p>' for h in here if h)}
{f'<p class="seen"><b{" class=typo" if seen[0] == "오기" else ""}>{SEEN}: {seen[0]}</b>{escape(seen[1])}</p>' if seen else ""}
<details class="more"><summary>자세히</summary>
{fields(("위치", escape(x["section"])), ("AI의 설명", escape(s.get("evidence") or "")), ("AI의 제안", escape(s.get("should_be") or "")),
        ("확인 못 한 숫자", escape(s.get("unchecked") or "")), ("표에 없는 숫자", lost and f"{escape(', '.join(lost))} (AI가 근거로 들었지만 표에서 찾지 못했습니다)"),
        ("계산", "<br>".join(f"{escape(c['expression'])} = {c['result']:,.10g}" for c in sums)), ("원문", link))}
{in_tables(report, x["sentence"])}
<div class="group"><h3>AI가 근거로 든 표</h3>{"".join(map(table, tables)) or '<p class="sub">AI가 든 숫자가 있는 표를 찾지 못했습니다.</p>'}</div>
<div><h3>AI가 실제로 조회한 것 {len(did)}번</h3><ol>{"".join(f"<li>{name}: {escape(asked)} <span>→ {escape(got)}</span></li>" for name, asked, got in did)}</ol></div>
</details></div>"""


def why(report, record):
    """목록에 적는 이유 한 줄. 일치는 근거가 있는 행, 나머지는 확인하지 못한 까닭이다."""
    s = record["submission"]
    if not s:
        return "정해진 횟수 안에 판정을 내지 못함"
    if record.get("blocked"):
        return "AI가 근거로 댄 숫자의 출처나 단위를 코드가 확인하지 못함"
    if s["verdict"] == SAME:
        tables, sums, _ = find(report, record["item"], record)
        found = proof(tables, sums, sorted(figures(record["item"]["sentence"]), key=lambda f: f["kind"] != "금액"))
        if found:
            return "근거: " + line_of(found)
    left = s.get("unchecked")
    return f"확인 못 한 숫자: {escape(left)}" if left else escape(s.get("evidence") or "비교할 근거를 찾지 못함")


def listed(report, name, records):
    """제목과 개수만 보이고, 펼치면 문장과 이유가 한 줄씩 나온다. 잘린 줄은 누르면 모두 보인다."""
    rows = "".join(f'<li tabindex="0"><p>{escape(r["item"]["sentence"])}</p><p class="sub">{why(report, r)}</p></li>' for r in records)
    return f'<details class="list"><summary>{name} {len(records)}</summary><ul>{rows}</ul></details>' if records else ""


def render(report, records, skipped, waiting):
    """records는 보고서 순서의 검토 기록, skipped는 검토하지 않는 문장의 개수 {이유: 개수}, waiting은 아직 돌리지 않은 문장 수."""
    link = f'<a href="{DART}{escape(report.rcept_no)}" target="_blank" rel="noopener">DART에서 보고서 열기</a>'
    group = {k: [r for r in records if kind_of(r) == k] for k in (LOOK, PART, NONE, SAME)}
    left = {**({WAITING: waiting} if waiting else {}), **skipped}
    title = f"{escape(report.company)} {report.year}년 사업보고서 숫자 검토"
    seen = checked(report.company)
    marks = [seen[r["submission"]["wrong_text"]][0] for r in group[LOOK] if r["submission"].get("wrong_text") in seen]
    # 대조한 결과 순서대로. 결과가 같거나 없으면 표기오류를 먼저, 나머지는 보고서 순서대로
    look = sorted(group[LOOK], key=lambda r: (ORDER.get(seen.get(r["submission"].get("wrong_text"), ("",))[0], 2), r["submission"]["verdict"] != "표기오류"))

    return f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>{CSS}</style></head>
<body><main>
<h1>{title}</h1>
<p class="sub">AI가 글의 숫자를 같은 보고서의 표·주석과 맞춰 본 결과입니다. 오탐이 있을 수 있으니 원문을 확인하세요.</p>
<p class="sub">검토하지 않은 문장: {" · ".join(f"{escape(k)} {v}" for k, v in left.items()) or "없음"}</p>
<div class="top"><div class="hot">{LOOK}<b>{len(look)}</b></div><div>검토한 문장<b>{len(records)}</b></div><div>검토하지 않은 문장<b>{sum(left.values())}</b></div></div>
<h2>{LOOK} {len(look)}</h2>
{f'<p class="sub">{SEEN}: {tally(marks)}</p>' if marks else ""}
{"".join(to_look(report, r, link, seen.get(r["submission"].get("wrong_text"))) for r in look) or '<p class="sub">검토한 문장에서는 근거와 다른 곳을 찾지 못했습니다.</p>'}
{"".join(listed(report, k, group[k]) for k in (PART, NONE, SAME))}
<p class="sub from">자료: {escape(report.company)} {report.year}년 사업보고서, DART 접수번호 <a href="{DART}{escape(report.rcept_no)}" target="_blank" rel="noopener">{escape(report.rcept_no)}</a></p>
</main></body></html>
"""
