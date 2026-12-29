"""판정이 근거로 댄 숫자와 문장에 적힌 금액이 어느 표의 어느 행에 있는지 찾는다. 결과 화면에만 쓰고 판정에는 쓰지 않는다. 모델을 쓰지 않는다.

기록에는 어떤 도구를 불렀는지만 있고 결과는 없다. 도구는 같은 입력에 늘 같은 결과를 내므로 다시 불러 모델이 본 것을 되살린다."""
import itertools
import re

from tieout.dart import FS, num
from tieout.money import CELL as AMOUNT, WON, said, say, unmark
from tieout.report import TOLD
from tieout.search import tokens
from tieout.sentences import ARTICLE, amounts
from tieout.tools import LOOKUPS, RUN, bare, calculate, calculated, minor, near, numbers

CELL = " | "
SHEET = {"BS": "재무상태표", "IS": "손익계산서", "CF": "현금흐름표"}
NAME = {u: k for k, u in WON.items()}
UNIT = re.compile(r"\(\s*단위[^)]*\)")
PLAIN = re.compile(r"(?<![\d,.])(?:(\d[\d,]*)\s*조\s*)?(\d[\d,]*)\s*원(?![재가])")  # '5,000원', 그리고 '억'을 빠뜨린 '1조 1,247원'도 적힌 그대로 읽는다


def matched(text, want):
    """want 가운데 이 글에 있는 숫자 {숫자: 글에 적힌 숫자}. 원 단위 금액을 백만원으로 옮긴 것처럼 길게 반올림한 것도 찾는다."""
    have, out = numbers(text), {}
    for n in want:
        m = n if n in have else next((h for h in have if near(n, {h})), None) if len(bare(n)) >= 5 else None
        if m:
            out[n] = m
    return out


def written(text):
    """글에 적힌 금액을 나온 순서대로: (표기, 원 단위 값, 반올림 오차). 같은 표기는 한 번만."""
    rest = ARTICLE.sub(" ", text)
    found = [(t if t in rest else t.removesuffix("원"), v, tol) for t, v, tol in said(rest)]  # said는 '6,137억'처럼 '원'을 뺀 것에 '원'을 붙인다
    for t, _, _ in found:
        rest = rest.replace(t, "□")
    found += [(m[0], int((m[1] or "0").replace(",", "")) * 10 ** 12 + int(m[2].replace(",", "")), 0) for m in PLAIN.finditer(rest)]
    return sorted({f[0]: f for f in found}.values(), key=lambda f: text.find(f[0]))


def rows_with(report, sentence, value, tol):
    """같은 금액이 있는 재무제표 계정과 표의 행을 find_number와 같은 기준으로 찾는다. 문장과 이름이 비슷한 행부터이고, 같은 행을 옮겨 적은 표는 하나만 남긴다."""
    plain = sentence
    for text, _, _ in written(sentence):
        plain = plain.replace(text, " ")
    words = set(tokens(plain))  # 금액과 단위의 글자는 이름이 아니다

    def alike(r):
        name = set(tokens(UNIT.sub(" ", f"{r['title']} {' '.join(r['notes'])} {r['text'].split(CELL)[0]}")))
        return len(name & words) / max(1, len(name))

    def same(numbers, units):
        return {n for n in numbers if any(abs(int(n) * u - value) <= tol for u in units)}

    found = [(line(f"{a['fs']} {a['statement']}", ["(단위: 원)"], [f"계정 | {a['year']}"], f"{a['account']} | {won(a['amount'])}", 1), [1])
             for a in report._accounts(value, tol)]
    found += [(of_row(r), r["units"]) for r in report.rows if sentence not in r["text"] and same(r["values"], r["units"])]
    found.sort(key=lambda f: (len(f[1]) > 1, -alike(f[0])))  # 단위를 모르는 표는 우연히 맞았을 수 있어 뒤에 둔다
    rows = {}
    for r, units in found:
        rows.setdefault(r["text"], {**r, "marks": same({n for n in numbers(r["text"]) if "." not in n}, units)})
    return list(rows.values())


def standing(report, sentence, figure):
    """문장에 적힌 숫자(change.figures)와 같은 값이 있는 표 한 줄: (표 제목, 행 이름, 값). 문장과 이름이 가장 비슷한 행을 고른다. 표에 없으면 None."""
    if figure["kind"] == "금액":
        rows = rows_with(report, sentence, figure["value"], figure["tol"])
    elif figure["kind"] == "비율":
        n = re.sub(r"[^0-9.]", "", figure["text"])
        exact = re.compile(rf"(?<![\d,.]){re.escape(n)}\s*%")
        rows = [{**of_row(row_at(report, b)), "marks": {n}} for b, (kind, text) in enumerate(report.blocks) if kind == "row" and sentence not in text and exact.search(text)]
        words = set(tokens(sentence))
        rows.sort(key=lambda r: -len(words & set(tokens(f"{r['title']} {name_of(r['text'])}"))))
    else:
        return None
    return proof(grouped(rows[:1]), [], [figure])


def places(report, sentence, most=3):
    """문장의 금액마다 같은 값이 있는 표: [(표기, 표 목록, 보여 주지 않은 행의 수)]"""
    out = []
    for text, value, tol in written(sentence):
        rows = rows_with(report, sentence, value, tol)
        out.append((text, grouped(rows[:most]), len(rows[most:])))
    return out


NUMERIC = re.compile(r"[\s(△▲−-]*\d[\d,]*(?:\.\d+)?[\s)%]*")


FRONT = re.compile(r"\s*\d{1,4}(?:\.\d{1,2})*\.?\s*")  # '2022', '07.28'


def front(cells):
    """행 맨 앞에 있는 연도, 날짜, 순번 칸의 수. '2022 | 03.23 | 개인정보보호위원회 | 과태료 | 540'이면 2이다. 값이 아니라 행의 이름이다."""
    n = next((i for i, c in enumerate(cells) if not FRONT.fullmatch(c)), len(cells))
    return n if n < len(cells) and cells[n].strip() and not NUMERIC.fullmatch(cells[n]) else 0


def name_of(text):
    """행의 이름: 숫자가 나오기 전까지의 칸"""
    cells = text.split(CELL)
    skip = front(cells)
    n = next((i for i, c in enumerate(cells) if i >= skip and NUMERIC.fullmatch(c)), len(cells))
    return " ".join(c.strip() for c in cells[:max(n, 1)] if c.strip())


def values(text, unit, marks, row=True):
    """행이나 글에 있는 숫자: {text, won, n, marked}. won은 원 단위 값이고 단위를 모르면 None이다."""
    out = [] if row else [{"text": t, "won": v, "n": None, "marked": bool(marks & numbers(t))} for t, v, _ in written(text)]
    cells = text.split(CELL) if row else []
    for cell in cells[front(cells):]:
        money = unit and AMOUNT.fullmatch(cell.strip())
        minus = "-" if NUMERIC.fullmatch(cell) and cell.strip()[0] in "(△▲−-" else ""
        for m in re.finditer(r"(?<![\d.,])\d[\d,]*(?:\.\d+)?(?!\.?\d)(\s*%)?", cell):  # '2024.10.08' 같은 날짜는 뺀다
            n = m[0].rstrip("% ").replace(",", "")
            out.append({"text": minus + m[0] + (NAME[unit] if money else ""), "won": float(minus + n) * unit if money else None, "n": float(n), "marked": n in marks})
    return out


def proof(tables, sums, wants):
    """근거 한 줄: (표 제목, 행 이름, 값). wants(change.figures의 숫자)와 같은 값이 있는 행, 두 값의 차이가 wants인 행, 같은 값이 나온 계산, 첫 근거 행 순서로 고른다. 근거가 없으면 None."""
    def is_same(v, w):
        if w["kind"] != "금액":
            return v["marked"] and v["n"] == w["value"]
        if v["won"] is not None:
            return abs(abs(v["won"]) - w["value"]) <= w["tol"]
        return v["n"] is not None and any(v["n"] * u == w["value"] for u in (*NAME, 10 ** 4))  # 단위를 모르는 표는 자릿수까지 딱 맞을 때만

    def told(v, w=None):
        about = say(v["won"]) if v["won"] is not None else w and w["kind"] == "금액" and w["text"]
        if not about:
            return v["text"]
        return about if v["won"] is None and about.startswith(v["text"]) else f"{v['text']} ({about})"  # 단위를 모르는 '480'은 '480만원'으로 적는다

    rows = [(t["title"], name_of(r) if t["row"] else "본문", values(r, t["unit"], t["marks"], t["row"])) for t in tables for r in t["rows"]]
    total = [("계산", c["expression"], f"{c['result']:,.10g}") for c in sums]
    for w in wants:
        for title, name, vs in rows:
            for v in vs:
                if is_same(v, w):
                    return title, name, told(v, w)
    for w in wants:
        for title, name, vs in rows if w["kind"] == "금액" else ():
            for a, b in itertools.combinations([v for v in vs if v["marked"] and v["won"] is not None], 2):
                if abs(abs(a["won"] - b["won"]) - w["value"]) <= w["tol"]:
                    return title, name, f"{told(a)}, {told(b)}의 차이"
        for c, line in zip(sums, total):
            if any(abs(abs(c["result"]) * u - w["value"]) <= w["tol"] for u in (NAME if w["kind"] == "금액" else (1,))):
                return line
    first = [(title, name, ", ".join([told(v) for v in vs if v["marked"]][:2])) for title, name, vs in rows if any(v["marked"] for v in vs)]
    return next(iter(first + total), None)


def line(title, notes, head, text, unit=None, row=True):
    """표의 한 행이나 주석의 글 한 줄. unit은 금액 단위(원으로 몇인지)이고 모르면 None이다."""
    return {"title": title, "notes": notes, "head": head, "text": text, "unit": unit, "row": row}


def of_row(r):
    notes = [n if len(n) <= 60 else "".join(UNIT.findall(n)) for _, n in r["notes"]]  # 긴 글은 표의 이름이 아니므로 단위만 남긴다
    return line(r["section"], [n for n in notes if n], r["head"], r["text"], r["unit"])


def won(amount):
    v = num(unmark(amount)[0])
    return amount if v is None else f"{v:,}"


def grouped(rows):
    """같은 표의 행을 한 표로 모은다."""
    tables = []
    for r in rows:
        t = next((t for t in tables if r["row"] and all(t[k] == r[k] for k in ("title", "notes", "head"))), None)
        if not t:
            t = {**{k: r[k] for k in ("title", "notes", "head", "unit", "row")}, "rows": [], "marks": set()}
            tables.append(t)
        t["rows"].append(r["text"])
        t["marks"] |= r["marks"]
    return tables


def looked(report, item, calls):
    """에이전트가 부른 도구를 차례로: (한 일, 넣은 것, 나온 것)"""
    out = []
    for c in calls:
        i = c["input"]
        name = {"find_number": "숫자로 찾기", "search_report": "이름으로 찾기", "get_financials": "재무제표 보기", "calculate": "계산"}[c["tool"]]
        asked = f"{FS.get(i['fs_div'], i['fs_div'])} {SHEET.get(i['statement'], i['statement'])}" if c["tool"] == "get_financials" else str(*i.values())
        got = {} if c.get("limit") else RUN[c["tool"]](report.look, item, **i)
        if c.get("limit"):
            result = "조회 한도에 걸려 보지 못함"
        elif c["tool"] == "find_number":
            n = len(got.get("rows", [])) + len(got.get("accounts", []))
            exact = re.search(r"\d[\d,]*(?:\.\d+)?", asked)
            what = "같은 값이" if amounts(asked) or amounts(asked + "원") or not exact else f"'{exact[0]}'이(가) 적힌 그대로"  # 도구가 금액으로 읽지 못하면 첫 숫자만 찾는다
            result = f"{what} 있는 행 {n}개{' 이상' if 'message' in got and n else ''}" if n else f"{what} 있는 행 없음"
        elif c["tool"] == "calculate":
            result = f"{got['result']:,.10g}" if "result" in got else "계산하지 못함"
        else:
            n = len(got.get("chunks") or got.get("rows") or [])
            result = f"{'본문 조각' if c['tool'] == 'search_report' else '계정'} {n}개" if n else "결과 없음"
        out.append((name, asked, result))
    return out


def seen(report, item, calls):
    """모델이 조회한 결과 속 재무제표 계정, 표의 행, 재무제표 주석의 글."""
    out = []
    for call in calls:
        if call["tool"] not in LOOKUPS or call.get("limit"):
            continue
        got = RUN[call["tool"]](report.look, item, **call["input"])
        if call["tool"] == "get_financials":
            for row in got.get("rows", []):
                out.append(line(f"{got['fs']} {SHEET[call['input']['statement']]}", ["(단위: 원)"], [CELL.join(got["columns"])], CELL.join([row[0], *map(won, row[1:])]), 1))
        elif call["tool"] == "find_number":
            for a in got.get("accounts", []):
                out.append(line(f"{a['fs']} {a['statement']}", ["(단위: 원)"], [f"계정 | {a['year']}"], f"{a['account']} | {won(a['amount'])}", 1))
            for row in got.get("rows", []):
                text = unmark(row["row"])[0]
                for r in [r for r in report.rows if (r["section"], r["text"][:600], [h[:120] for h in r["head"]]) == (row["section"], text, row["head"])][:1]:
                    out.append(of_row(r))
        else:
            for chunk in got.get("chunks", []):
                lines = [t if t.startswith(TOLD) else unmark(t)[0] for t in chunk["text"].split("\n")]
                section = ""
                for i, t in enumerate(lines):
                    if t.startswith(TOLD) or not numbers(t):
                        continue
                    same = [b for b, x in enumerate(report.blocks) if x == ("row", t)]
                    if same:
                        out.append(of_row(row_at(report, max(same, key=lambda b: around(report.blocks, b, lines, i)))))
                    elif CELL not in t:
                        section = next((x.strip("[]") for x in reversed(lines[:i]) if x.startswith("[") and x.endswith("]") or ("title", x) in report.blocks), section)
                        out.append(line(section, [], [], t, row=False))
    return out


def row_at(report, b):
    """b번째 블록의 행. report.rows에는 '1,234'처럼 쉼표가 든 행만 있어, 없으면 같은 표에 있는 가까운 행의 제목과 머리글을 빌린다."""
    r = min(report.rows, key=lambda r: abs(r["block"] - b))
    if r["block"] == b:
        return r
    between = report.blocks[min(b, r["block"]):max(b, r["block"])]
    if all(kind == "row" for kind, _ in between):
        return {**r, "text": report.blocks[b][1]}
    title = next((t for kind, t in reversed(report.blocks[:b]) if kind == "title"), "")
    return {"section": title, "notes": [], "head": [], "text": report.blocks[b][1], "unit": None}


def around(blocks, b, lines, i):
    """같은 행이 여러 표에 있을 때 어느 표의 것인지 가리려고, 앞뒤로 이어서 같은 줄 수를 센다."""
    n = 0
    for step in (-1, 1):
        k = step
        while 0 <= b + k < len(blocks) and 0 <= i + k < len(lines) and blocks[b + k][1] == lines[i + k].removeprefix(TOLD):
            n, k = n + 1, k + step
    return n


def find(report, item, record):
    """(근거 표 목록, 계산 목록, 표에서 찾지 못한 근거 숫자). 근거로 댄 숫자를 모두 덮을 때까지, 설명에 이름이 나온 표의 행, 많이 덮는 행, 이름이 비슷한 행 순서로 고른다."""
    s = record["submission"]
    basis = [unmark(str(b))[0] for b in s.get("basis") or []]
    want = {n for b in basis for n in numbers(b) if not minor(n)}
    strong = {n for n in want if len(bare(n)) >= 3} or want  # '1.5'처럼 짧은 숫자는 아무 표에나 있으므로 그것만 보고 고르지 않는다
    told = "".join(str(s.get("evidence")).split())
    words = set(tokens(f"{s.get('evidence')} {item['sentence']}"))
    pool = [(r, matched(r["text"], want)) for r in seen(report, item, record["calls"])]

    def worth(p):
        r, got = p
        name = set(tokens(f"{r['title']} {r['text'].split(CELL)[0]}"))
        hit = left & set(got)
        return bool(hit), "".join(r["title"].split()) in told, len(hit), len(name & words) / max(1, len(name))

    left, picked, sums = set(strong), [], []
    while left and pool:
        r, got = max(pool, key=worth)
        if not left & set(got):
            break
        left -= set(got)
        picked.append({**r, "marks": set(got.values())})
    for c in record["calls"]:
        if c["tool"] == "calculate" and left:
            result = calculate(c["input"]["expression"])
            hit = {n for n in left if near(n, calculated("0", result, set(), set())[0])}
            if hit:
                sums.append({"expression": c["input"]["expression"], "result": result["result"]})
                left -= hit
    # '19조 3,302억'처럼 찾은 숫자를 다시 적은 것은 못 찾은 것이 아니다
    return grouped(picked), sums, [b for b in basis if any(n in left and not near(n, strong - left) for n in numbers(b))]
