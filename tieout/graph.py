"""문장 하나를 검토하는 과정(LangGraph): 모델 → 도구 → 근거 확인 → 다시 확인 → 판정."""
import json
from dataclasses import dataclass
from functools import partial
from operator import add, or_
from typing import Annotated, Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command

from tieout.money import say
from tieout.tools import LOOKUPS, RUN, TOOLS, VERDICTS, calculated, cost, numbers, objection, slip, sources, supported, tidy, unit_of_result, unverified

SYSTEM = """당신은 사업보고서를 제출하기 전에 글에 적힌 숫자를 재무제표, 주석, 표와 맞춰 보는 검토자입니다. 보고서는 2024년(당기) 사업보고서입니다.
주어진 문장의 금액, 비율, 증감 방향, 단위, 기간을 하나씩 근거와 맞춰 보고 submit_verdict로 판정을 제출하세요.

판정
- 일치: 근거를 찾은 숫자가 모두 맞음. 반올림 차이나 같은 값을 다른 단위로 적은 것은 일치. 마지막 자리가 1 다른 것은 반올림 차이로 봄.
- 불일치: 금액, 비율, 증감 방향 가운데 하나라도 근거와 다름.
- 표기오류: 단위, 연도, 기수 등을 잘못 적음. 원래 뜻을 짐작할 수 있어도 적힌 그대로 읽었을 때 틀리면 일치가 아님. 띄어쓰기와 문장부호는 보지 않음.
- 확인불가: 비교할 근거를 하나도 찾지 못함.

원칙
- 금액은 먼저 find_number로 숫자를 찾아 그 행의 이름, 기간, 연결/별도가 문장과 맞는지 확인합니다. 없으면 이름으로 search_report를 씁니다. 같은 숫자가 우연히 있을 수 있으니 행의 이름을 꼭 확인합니다.
- 근거로 쓰는 것은 재무제표, 표의 행, 재무제표 주석의 글입니다. [서술]로 시작하는 줄은 같은 내용을 옮겨 적은 글이라 근거가 되지 않습니다.
- 회사나 부문, 연결/별도, 당기/전기, 합산 범위가 같은 숫자끼리만 비교합니다. 범위가 다른 숫자와 다르다는 것은 불일치의 근거가 아닙니다.
- 숫자가 여럿이면 하나가 맞았다고 끝내지 말고 나머지도 확인합니다.
- 증감액과 증감률은 calculate로 직접 계산해 봅니다.
- 검색으로 찾지 못하면 표에 쓰일 법한 이름(회사명, 부문명, 주석 제목)으로 바꿔 다시 찾습니다.
- 검색 결과의 [검토할 문장]은 지금 검토하는 문장을 가린 자리입니다."""
MAX_STEPS = 15  # 모델을 부르는 최대 횟수
RETURNS = 2  # 근거가 없는 제출을 되돌리는 최대 횟수
LIMIT = 55_000  # 입력이 이 토큰을 넘으면 더 조회하지 않는다. 10만을 넘으면 단가가 5배가 된다
FULL = {"status": "limit", "message": "조회 한도에 도달했으니 지금까지 본 것으로 제출하세요."}
RECHECK = """불일치로 받아들이기 전에 한 번 더 확인합니다.
1. 비교한 두 숫자의 회사나 부문, 기간, 연결/별도, 항목 범위가 같습니까?
2. 문장의 숫자가 다른 범위나 다른 계산으로 나올 수 있습니까?
3. 단순한 반올림 차이는 아닙니까?
4. 앞뒤 글이 이 차이를 설명하고 있지는 않습니까?
필요하면 도구로 더 확인하세요. 범위가 같은지 알 수 없으면 확인불가로, 문장이 맞았으면 일치로, 확인해도 어긋나면 그대로 불일치로 다시 제출하세요.
앞뒤 글이 차이를 설명하고 있으면 불일치로 내지 마세요. 문장의 다른 내용을 근거로 확인했으면 일치로 내고 차이 난 숫자를 unchecked에 적으며, 확인한 것이 없으면 확인불가로 내세요."""

BROKEN = f"verdict가 비어 있거나 정해진 값이 아닙니다. 칸마다 값을 따로 넣어 submit_verdict를 다시 제출하세요. verdict에 넣을 수 있는 값: {', '.join(VERDICTS)}"


@dataclass
class Context:
    """실행하는 동안 바뀌지 않는 것."""
    client: Any
    model: str
    look: Any  # 조회 도구를 부르는 함수 (tieout.lookup)


class State(TypedDict, total=False):
    item: dict  # 회사, 섹션, 앞 문맥(context), 뒤 문맥(after), 검토할 문장(sentence)
    messages: Annotated[list, add]
    results: list  # 이번에 모델에게 돌려줄 도구 결과
    submit: str  # 판정을 제출한 도구 호출의 id
    submission: dict  # 가장 최근에 제출한 판정
    why: str | None  # 그 판정의 근거를 인정하지 않은 이유
    solid: Annotated[set, or_]  # 재무제표, 표, 주석에서 본 숫자
    told: Annotated[set, or_]  # 서술에서 본 숫자. 뒤 문맥의 숫자도 서술로 친다
    won: Annotated[set, or_]  # 재무제표, 표, 주석에서 본 금액과 계산한 금액 (숫자, 원 단위 값)
    computed: Annotated[set, or_]  # 그중 계산한 금액
    calls: Annotated[list, add]
    returned: Annotated[list, add]
    first: dict  # 다시 확인하기 전의 불일치 판정
    broken: dict  # 형식이 깨져 판정이 비었던 제출
    blocked: dict  # 근거가 없어 확인불가로 바꾼 원래 판정
    tokens: Annotated[list, add]  # 모델을 부를 때마다의 입력 토큰
    usd: Annotated[float, add]
    stop: str


def again(state):
    return "ask" if len(state["tokens"]) < MAX_STEPS else "finish"


def ask(state: State, runtime: Runtime[Context]) -> Command[Literal["look", "finish"]]:
    """모델을 부른다."""
    c = runtime.context
    r = c.client.messages.create(model=c.model, max_tokens=8000, system=SYSTEM, tools=TOOLS, messages=state["messages"])
    return Command(goto="look" if r.stop_reason in ("tool_use", "end_turn") else "finish", update={
        "messages": [{"role": "assistant", "content": r.content}], "stop": r.stop_reason,
        "tokens": [r.usage.input_tokens], "usd": cost(c.model, r.usage)})


def look(state: State, runtime: Runtime[Context]) -> Command[Literal["ask", "verify", "finish"]]:
    """모델이 부른 도구를 실행한다. 조회, 계산, 제출 순서로 처리해 같이 부른 조회 결과가 제출의 근거가 되게 한다."""
    solid, told, won, computed = (set(state[k]) for k in ("solid", "told", "won", "computed"))
    calls, results, submits = [], [], []
    size, find = state["tokens"][-1], partial(runtime.context.look, state["item"]["company"])
    uses = [b for b in state["messages"][-1]["content"] if b.type == "tool_use"]
    for b in sorted(uses, key=lambda b: (b.name == "submit_verdict", b.name == "calculate")):
        if b.name == "submit_verdict":
            submits.append(b)
            if len(submits) == 1:
                continue
            out = {"status": "error", "message": "판정은 한 번에 하나만 제출하세요."}
        elif b.name in LOOKUPS and size > LIMIT:
            out = FULL
            calls.append({"tool": b.name, "input": b.input, "limit": True})
        else:
            try:
                out = RUN[b.name](find, state["item"], **b.input)
                calls.append({"tool": b.name, "input": b.input})
                if b.name == "calculate":
                    good, bad = calculated(b.input["expression"], out, solid, told)
                    unit = unit_of_result(b.input["expression"], won) if out["status"] == "ok" else None
                    if unit and say(out["result"] * unit):
                        out = {**out, "amount": say(out["result"] * unit)}
                        computed.add((f"{abs(out['result'])}", abs(out["result"] * unit)))
                    solid, told, won = solid | good, told | bad, won | computed
                else:
                    good, bad, money = sources(out)
                    solid, told, won = solid | good, told | bad, won | money
            except (KeyError, TypeError):
                out = {"status": "error", "message": "도구 이름이나 입력값이 올바르지 않습니다."}
        results.append(answer(b.id, out))
        size += len(results[-1]["content"])  # 토큰은 글자 수보다 적으므로 넉넉히 센 것이다
    update = {"solid": solid, "told": told, "won": won, "computed": computed, "calls": calls}
    if submits:
        return Command(goto="verify", update={**update, "results": results, "submit": submits[0].id, "submission": tidy(submits[0].input)})
    return Command(goto=again(state), update={**update, "messages": [
        {"role": "user", "content": results or "submit_verdict를 호출해 판정을 제출하세요."}]})


def verify(state: State) -> Command[Literal["ask", "recheck", "finish"]]:
    """근거로 댄 숫자가 조회 결과의 인정하는 출처에서 나왔는지, 자릿수가 근거와 맞는지 코드로 확인하고, 아니면 되돌린다."""
    s = state["submission"]
    if s.get("verdict") not in VERDICTS and "broken" not in state:  # 형식이 깨진 답은 한 번만 다시 요청한다
        return Command(goto=again(state), update={"broken": s, "messages": reply(state, {"status": "error", "message": BROKEN})})
    why = objection(s, state["solid"], state["told"]) or slip(s, state["item"]["sentence"], state["won"], state["computed"], state["told"])
    if why and len(state["returned"]) < RETURNS:
        return Command(goto=again(state), update={"why": why, "returned": [{"submission": s, "why": why}],
                                                  "messages": reply(state, {"status": "returned", "message": why})})
    unsupported = why and not supported(s.get("basis") or [], state["solid"], state["told"])
    once = s.get("verdict") == "불일치" and "first" not in state and not unsupported
    return Command(goto="recheck" if once else "finish", update={"why": why})


def recheck(state: State) -> Command[Literal["ask", "finish"]]:
    """불일치는 한 번 되돌려 다시 확인하게 한다. 처음 판정을 남겨 이 단계의 효과를 비교할 수 있게 한다."""
    return Command(goto=again(state), update={"first": state["submission"], "messages": reply(state, {"status": "recheck", "message": RECHECK})})


def finish(state: State):
    """끝까지 인정하는 근거가 없거나 자릿수가 다른데 일치라고 하면 확인불가로, 확인하지 못한 숫자가 남은 일치는 일부 확인으로 바꾼다."""
    s = state.get("submission") or {}
    if state.get("why") and s.get("verdict") in ("일치", "불일치"):
        off = s["verdict"] == "일치" and slip(s, state["item"]["sentence"], state["won"], state["computed"], state["told"])
        if off or not supported(s.get("basis") or [], state["solid"], state["told"]):
            return {"blocked": s, "submission": {**s, "verdict": "확인불가", "wrong_text": "", "should_be": ""}}
    return {"submission": {**s, "verdict": "일부 확인"}} if unverified(s) else {}


def answer(use_id, out):
    return {"type": "tool_result", "tool_use_id": use_id, "content": json.dumps(out, ensure_ascii=False)}


def reply(state, out):
    """같이 부른 도구의 결과와 제출에 대한 답을 한 메시지로 모은다."""
    return [{"role": "user", "content": [*state["results"], answer(state["submit"], out)]}]


def build():
    g = StateGraph(State, context_schema=Context)
    for node in (ask, look, verify, recheck, finish):
        g.add_node(node.__name__, node)
    g.add_edge(START, "ask")
    g.add_edge("finish", END)
    return g.compile()


SENTENCE = build()


def solve(client, model, look, item):
    """문장 하나를 검토한 기록. first는 다시 확인하기 전의 판정, submission은 최종 판정이다."""
    text = (f"회사: {item['company']}\n섹션: {item['section']}\n앞 문맥: {item['context'] or '(없음)'}\n"
            f"뒤 문맥 (뜻을 이해하는 데만 쓰고 근거로 쓰지 않음): {item['after'] or '(없음)'}\n\n"
            f"검토할 문장: {item['sentence']}")
    s = SENTENCE.invoke({"item": item, "messages": [{"role": "user", "content": text}], "solid": set(), "told": numbers(item["after"], parts=True), "won": set(), "computed": set(),
                         "calls": [], "returned": [], "tokens": [], "usd": 0.0},
                        context=Context(client, model, look), config={"recursion_limit": 4 * MAX_STEPS + 5})
    return {"model": model, "submission": s.get("submission"), "first": s.get("first"), "broken": s.get("broken"), "blocked": s.get("blocked"),
            "calls": s["calls"], "returned": s["returned"], "ungrounded": bool(s.get("why")),
            "usd": s["usd"], "tokens": s["tokens"], "stop": s["stop"],
            "messages": [[c.model_dump() for c in m["content"]] for m in s["messages"] if m["role"] == "assistant"]}
