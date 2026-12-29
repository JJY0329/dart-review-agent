"""모델에게 주는 도구, 판정 형식, 제출한 근거의 출처 확인, 비용 계산."""
import ast
import operator
import re

from tieout.dart import FS, STATEMENTS
from tieout.money import WON, said, say, unmark
from tieout.report import CUT, NOWHERE, TOLD

OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.USub: operator.neg, ast.UAdd: operator.pos}
PRICE = {"claude-haiku-5-5": (0.10, 0.50)}  # 100만 토큰당 달러. 입력이 10만 토큰을 넘는 호출은 5배


def cost(model, usage):
    i, o = PRICE.get(model, (0, 0))
    return (usage.input_tokens * i + usage.output_tokens * o) / 1e6 * (5 if usage.input_tokens > 100_000 else 1)


def calculate(expression):
    def ev(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            return OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and type(n.op) in OPS:
            return OPS[type(n.op)](ev(n.operand))
        raise ValueError
    try:
        return {"status": "ok", "result": ev(ast.parse(str(expression).replace(",", ""), mode="eval").body)}
    except (ValueError, SyntaxError, ZeroDivisionError, OverflowError):
        return {"status": "error", "message": "숫자와 + - * / 괄호만 쓸 수 있습니다."}


def _tool(name, description, **props):
    return {"name": name, "description": description, "input_schema": {
        "type": "object", "properties": {k: {"type": "string", "description": v} for k, v in props.items()}, "required": list(props)}}


FIND = _tool("find_number", "문장에 적힌 숫자와 같은 값이 있는 표의 행과 재무제표 계정을 보고서 전체에서 찾는다. 단위가 달라도 맞춰서 찾는다. "
             "우연히 같은 숫자일 수 있으니 행의 이름, 기간, 연결/별도를 확인해야 한다.",
             number="문장에 적힌 그대로의 숫자 하나. 예: 2조 1,630억원, 120,000백만원, 23.9%")
FINANCIALS = {"name": "get_financials", "description": "이 보고서의 재무제표 하나를 조회한다. 계정마다 2024년(당기), 2023년(전기), 2022년(전전기) 금액이 원 단위로 있다.",
              "input_schema": {"type": "object", "properties": {
                  "fs_div": {"type": "string", "enum": list(FS), "description": "CFS=연결, OFS=별도"},
                  "statement": {"type": "string", "enum": list(STATEMENTS), "description": "BS=재무상태표, IS=손익계산서, CF=현금흐름표"},
              }, "required": ["fs_div", "statement"]}}
SEARCH = _tool("search_report", "검토 중인 사업보고서에서 관련 부분(주석, 부문별 실적, 상세표 등)을 찾아 조각으로 돌려준다. "
               "항목 이름처럼 짧은 검색어가 잘 맞는다. 여러 번 불러도 된다.", query="검색어")
CALC = _tool("calculate", "사칙연산을 계산한다.", expression="계산식. 예: (300870903-258935494)/258935494*100")
VERDICTS = ["일치", "불일치", "표기오류", "확인불가"]  # 모델이 고를 수 있는 판정
VERDICT = {"name": "submit_verdict", "description": "판정을 제출한다. 확인을 마친 뒤 마지막에 호출한다.", "input_schema": {
    "type": "object",
    "properties": {
        "basis": {"type": "array", "items": {"type": "string"},
                  "description": "비교에 쓴 근거 숫자를 도구 결과에 적힌 그대로 옮긴 목록. 예: [\"2,163,056\", \"-1.5\"]. 찾지 못했으면 빈 목록"},
        "evidence": {"type": "string", "description": "어느 재무제표, 주석, 표의 무엇과 비교했고 결과가 어땠는지 한두 문장"},
        "unchecked": {"type": "string", "description": "문장에서 근거를 찾지 못한 숫자. 없으면 빈 문자열"},
        "verdict": {"type": "string", "enum": VERDICTS},
        "wrong_text": {"type": "string", "description": "불일치나 표기오류일 때, 문장에서 틀린 부분을 그대로 옮김. 아니면 빈 문자열"},
        "should_be": {"type": "string", "description": "불일치나 표기오류일 때, 근거에 따른 올바른 내용. 아니면 빈 문자열"},
    },
    "required": ["basis", "evidence", "unchecked", "verdict", "wrong_text", "should_be"]}}

TOOLS = [FIND, FINANCIALS, SEARCH, CALC, VERDICT]
MASK = "[검토할 문장]"


def hide(out, sentence):
    """조회 결과에서 검토할 문장을 가려, 자기 자신의 근거가 되지 않게 한다. 그 문장이 든 표의 행은 뺀다. 조회 결과에는 금액 뒤에 조·억 표기가 붙어 있어, 있어도 없어도 맞게 찾는다."""
    here = re.compile("".join(re.escape(c) + (r"(?:\(=[^()]*원\))?" if c in "0123456789)원" else "") for c in sentence))
    if "chunks" in out:
        return {**out, "chunks": [{**c, "text": here.sub(MASK, c["text"])} for c in out["chunks"]]}
    if "rows" not in out:
        return out

    def shown(row):
        text = unmark(row)[0]  # 긴 행은 잘려 있어 문장의 앞부분만 보일 수 있다
        return sentence in text or len(text) >= CUT and any(text.endswith(sentence[:n]) for n in range(10, len(sentence)))
    rows = [r for r in out["rows"] if not shown(r["row"])]
    return {**out, "rows": rows, **({} if rows or out["accounts"] else {"message": NOWHERE})}


RUN = {  # look은 도구 이름과 입력을 받아 조회 결과를 돌려주는 함수. 에이전트는 MCP 서버(tieout.lookup)를, 결과 화면은 보고서를 바로 부른다
    "find_number": lambda look, item, number: hide(look("find_number", number=str(number)), item["sentence"]),
    "get_financials": lambda look, item, fs_div, statement: look("get_financials", fs_div=str(fs_div), statement=str(statement)),
    "search_report": lambda look, item, query: hide(look("search_report", query=str(query)), item["sentence"]),
    "calculate": lambda look, item, expression: calculate(expression),
}
LOOKUPS = ("find_number", "get_financials", "search_report")  # 조회 한도를 두는 도구

NUMBER = re.compile(r"(\d[\d,]*)\s*조\s*(\d[\d,]*)\s*억|\d[\d,]*(?:\.\d+)?")


def numbers(text, parts=False):
    """글 속 숫자들. 쉼표를 뗀다. '2조 1,630억' → '21630'. parts=True이면 '조'와 '억' 앞의 숫자도 따로 넣는다."""
    out = set()
    for m in NUMBER.finditer(text):
        if m[1]:
            jo, eok = m[1].replace(",", ""), m[2].replace(",", "")
            out |= {jo + eok.zfill(4), *((jo, eok) if parts else ())}
        else:
            out.add(m[0].replace(",", ""))
    return out


def bare(n):
    """유효숫자. 단위가 달라도 비교할 수 있게 소수점과 앞뒤의 0을 뗀다. '120000' → '12'"""
    return n.replace(".", "").strip("0")


def minor(n):
    """우연히 맞기 쉬워 근거로 치지 않는 숫자: 두 자리 이하의 정수와 연도."""
    return bool(re.fullmatch(r"\d{1,2}|(?:19|20)\d\d", n))


def near(n, seen):
    """단위를 무시하고 같은 숫자가 있는가. 세 자리 이상이면 반올림해 옮긴 것도 인정한다."""
    d, rest = bare(n), {bare(s) for s in seen}
    return d in rest or len(d) >= 3 and any(abs(float("0." + d) - float("0." + s)) < 10 ** -len(d) for s in rest if s)


def sources(result):
    """조회 결과 속 숫자를 (근거로 인정하는 것, 서술에서 나온 것)으로 나눈다. 인정하는 것: 재무제표, 표의 행, 재무제표 주석의 글.
    세 번째는 인정하는 것 가운데 단위를 아는 금액 {(숫자, 원 단위 값)}이다. 코드가 붙인 조·억 표기는 근거 숫자로 치지 않는다."""
    solid, told, won = set(), set(), set()

    def walk(x):
        if isinstance(x, str):
            for line in x.split("\n"):
                plain, seen = unmark(line)
                (told if line.startswith(TOLD) else solid).update(numbers(plain, parts=True))
                won.update(() if line.startswith(TOLD) else seen)
        else:
            for v in x.values() if isinstance(x, dict) else x if isinstance(x, list) else ():
                walk(v)

    walk(result)
    return solid, told, won


def trusted(n, solid, told):
    """인정하는 출처에서 나온 숫자인가. 서술에 똑같이 있고 표에는 비슷한 숫자만 있으면, 우연히 비슷한 것으로 보고 인정하지 않는다.
    '120,000'처럼 유효숫자가 두 자리 이하인 것은 적힌 그대로 비교한다."""
    def same(seen):
        return n in seen if len(bare(n)) < 3 else bare(n) in {bare(s) for s in seen}
    return same(solid) or not same(told) and near(n, solid)


def calculated(expression, result, solid, told):
    """계산에 쓴 숫자가 모두 인정하는 근거이면 결과도, 결과를 반올림한 값도 인정한다. 100 같은 상수일 수 있는 숫자는 보지 않는다."""
    r = result.get("result")
    out = set() if r is None else set().union(*(numbers(x) for x in (str(r), f"{r:.0f}", f"{r:.1f}", f"{r:.2f}")))
    return (out, set()) if all(trusted(n, solid, told) for n in numbers(str(expression)) if len(bare(n)) >= 3) else (set(), out)


def unit_of_result(expression, won):
    """계산 결과의 단위(원으로 몇인지). 금액끼리 더하고 빼거나, 금액을 상수로 곱하고 나눈 것만 안다. 비율이거나 알 수 없으면 None."""
    units = {}
    for n, w in won:
        units.setdefault(float(n), set()).add(round(w / float(n)) if float(n) else 0)

    def ev(n):  # 금액이면 단위, 상수이면 None
        if isinstance(n, ast.Constant):
            found = units.get(float(n.value), set())
            if len(found) > 1:
                raise ValueError
            return next(iter(found), None)
        if isinstance(n, ast.UnaryOp):
            return ev(n.operand)
        a, b = ev(n.left), ev(n.right)
        if isinstance(n.op, (ast.Add, ast.Sub)):
            if a != b:
                raise ValueError
            return a
        if a and b or isinstance(n.op, ast.Div) and b:
            raise ValueError  # 비율
        c = n.right if a else n.left
        if a and isinstance(n.op, ast.Div) and isinstance(c, ast.Constant) and a * c.value in WON.values():
            return a * c.value  # 백만원 단위를 100으로 나누면 억원 단위가 된다
        if (a or b) and isinstance(c, ast.Constant) and re.fullmatch(r"10+", str(c.value)):
            raise ValueError  # 단위를 바꾼 것인지 알 수 없다
        return a or b
    try:
        return ev(ast.parse(str(expression).replace(",", ""), mode="eval").body)
    except (ValueError, SyntaxError, AttributeError, TypeError):
        return None


def supported(basis, solid, told):
    """근거로 댄 숫자 중 하나라도 인정하는 출처에서 나왔는가."""
    return any(n in solid and n not in told if minor(n) else trusted(n, solid, told) for b in basis for n in numbers(str(b)))


def objection(verdict, solid, told):
    """제출을 되돌려야 하면 그 이유, 아니면 None."""
    basis = [str(b) for b in verdict.get("basis") or []]
    judged = verdict.get("verdict") in ("일치", "불일치")
    if judged and not basis:
        return "일치나 불일치로 판정하려면 비교한 근거 숫자를 basis에 적어야 합니다. 근거를 찾지 못했으면 확인불가로 제출하세요."
    pairs = [(b, n) for b in basis for n in numbers(b) if not minor(n)]
    good = {n for _, n in pairs if trusted(n, solid, told)}
    rest = [(b, n) for b, n in pairs if n not in good and not near(n, good)]  # 표의 숫자와 함께 '19조 3,302억'처럼 다시 적은 것은 넘어간다
    lost = [b for b, n in rest if len(bare(n)) >= 3 and not near(n, told)]
    if lost:
        return f"basis의 {', '.join(dict.fromkeys(lost))}은(는) 도구 결과에 없는 숫자입니다. 도구로 다시 확인한 뒤 제출하세요."
    weak = [b for b, n in rest if near(n, told)] or ([] if supported(basis, solid, told) else basis)
    if judged and weak:
        return (f"basis의 {', '.join(dict.fromkeys(weak))}은(는) 재무제표, 표의 행, 재무제표 주석에서 나온 숫자인지 확인되지 않습니다. "
                "[서술] 줄처럼 같은 내용을 옮겨 적은 글은 근거가 되지 않습니다. 표나 주석에서 찾아 적힌 그대로 옮기고, 계산한 값은 calculate로 확인해 다시 제출하세요. "
                "찾지 못한 숫자는 basis에서 빼고, 남는 근거가 없으면 확인불가로 제출하세요.")
    return None


def slip(verdict, sentence, won, computed, told=frozenset()):
    """근거와 숫자는 같은데 자릿수가 10배나 100배 다른 금액이 있으면 되돌릴 이유, 아니면 None.
    일치라고 한 문장의 금액, 고치라고 제안한 금액, 근거로 옮겨 적은 금액을 본다. won은 도구 결과의 금액, computed는 그중 계산한 것이다.
    서술에서 옮긴 숫자는 출처 확인(objection)이 맡으므로 여기서는 보지 않는다."""
    if verdict.get("verdict") not in ("일치", "불일치", "표기오류"):
        return None
    basis = [str(b) for b in verdict.get("basis") or []]
    cited = {(n, w) for n, w in won if n in set().union(*map(numbers, basis))}
    skipped = {v for _, v, _ in said(verdict.get("unchecked"))}
    parts = {k for k in (10, 100) if re.search(rf"(?<![\d.,]){100 // k}(?:\.0)?\s*%", sentence)}  # '매출액의 10%인'이면 10배 차이가 맞다
    checks = [("문장의", [a for a in said(sentence) if verdict["verdict"] == "일치" and a[1] not in skipped], cited),
              ("should_be의", said(verdict.get("should_be")), cited | computed),
              ("basis의", [a for b in basis for a in said(b) if not numbers(b) & told], won)]
    for where, found, near_by in checks:
        for text, v, tol in found:
            if len(bare(str(round(v)))) < 3 or any(abs(w - v) <= tol for _, w in won):
                continue
            for n, w in sorted(near_by):
                times = next((k for k in (10, 100) if k not in parts and (abs(w / k - v) <= tol or abs(w * k - v) <= tol)), None)
                if times:
                    return (f"자릿수가 맞지 않습니다. {where} '{text}'과 근거 {n}(={say(w)})은 숫자는 같지만 {times}배 차이가 납니다. "
                            "도구 결과의 괄호 안에 적힌 조·억 표기와 비교해 다시 제출하세요.")
    return None


def tidy(s):
    """모델이 unchecked 칸을 따로 내지 않고 evidence 끝에 이어 적는 일이 있어 제자리로 옮긴다."""
    evidence, tag, rest = str(s.get("evidence") or "").partition('</evidence>\n<parameter name="unchecked">')
    return {**s, "evidence": evidence, "unchecked": rest.strip()} if tag and not s.get("unchecked") else s


def unverified(verdict):
    """일치라고 했지만 확인하지 못했다고 적은 숫자. 없으면 빈 문자열."""
    text = str(verdict.get("unchecked") or "").strip()
    return text if verdict.get("verdict") == "일치" and re.search(r"\d", text) else ""
