"""보고서 하나를 검토하는 과정(LangGraph): 문장 뽑기 → 문장마다 검토(병렬) → 결과 화면.

문장 하나는 평가와 같은 문장 그래프(tieout.graph)로 검토한다. 끝난 문장은 바로 파일로 저장해, 끊겨도 다시 실행하면 이어서 돈다.
"""
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Any, Literal, TypedDict

import anthropic
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, Send

from tieout.graph import solve
from tieout.lookup import Down
from tieout.page import kind_of, render
from tieout.sentences import to_review

MODEL = "claude-haiku-5-5"  # 평가에 쓴 모델


@dataclass
class Job:
    """실행 하나. stop이 채워지면 아직 시작하지 않은 문장은 모델을 부르지 않고 지나간다."""
    client: Any
    report: Any
    look: Any  # 에이전트가 조회 도구를 부르는 함수 (tieout.lookup)
    folder: Path  # 문장별 결과를 저장하는 폴더
    page: Path  # 결과 화면
    limit: int | None = None  # 앞에서부터 이만큼만 검토
    max_usd: float = 1.0
    model: str = MODEL
    stop: str = ""
    spent: float = 0.0
    done: int = 0
    todo: int = 0  # 이번에 돌릴 문장 수
    lock: Any = field(default_factory=Lock)

    def path(self, item):
        """문장이나 앞뒤 문맥, 모델이 바뀌면 이름도 바뀌어 옛 결과를 잘못 쓰지 않는다."""
        key = json.dumps([self.model, item["section"], item["context"], item["after"], item["sentence"]], ensure_ascii=False)
        return self.folder / f"{hashlib.sha1(key.encode()).hexdigest()[:12]}.json"


class State(TypedDict, total=False):
    items: list  # 검토할 문장 전체
    skipped: dict  # 검토하지 않는 문장의 개수 {이유: 개수}


class One(TypedDict):
    item: dict


def pick(state: State, runtime: Runtime[Job]) -> Command[Literal["review", "show"]]:
    """검토할 문장을 뽑고, 저장된 결과가 없는 문장만 나눠 보낸다."""
    job = runtime.context
    items, skipped = to_review(job.report.company, job.report.blocks)
    job.folder.mkdir(parents=True, exist_ok=True)
    todo = [x for x in items[:job.limit] if not job.path(x).exists()]
    job.todo = len(todo)
    print(f"검토할 문장 {len(items)}개 중 {len(items[:job.limit])}개, 이미 끝난 것을 빼고 {len(todo)}개를 돌립니다.", flush=True)
    return Command(goto=[Send("review", {"item": x}) for x in todo] or "show",
                   update={"items": items, "skipped": dict(skipped)})


def review(one: One, runtime: Runtime[Job]):
    """문장 하나를 검토하고 저장한다. API 오류나 비용 초과이면 남은 문장을 시작하지 않는다."""
    job, item = runtime.context, one["item"]
    if job.stop:
        return {}
    try:
        rec = solve(job.client, job.model, job.look, item)
    except anthropic.APIStatusError as e:
        job.stop = f"API 오류 {e.status_code}로 멈췄습니다: {e.message}"
        return {}
    except anthropic.APIConnectionError:
        job.stop = "연결이 끊겨 멈췄습니다."
        return {}
    except Down as e:
        job.stop = str(e)
        return {}
    path = job.path(item)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"item": item, **rec}, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)  # 쓰다가 끊겨도 반쯤 쓴 파일이 남지 않는다
    with job.lock:
        job.spent += rec["usd"]
        job.done += 1
        print(f"{job.done:>3}/{job.todo}  {kind_of(rec)}  ${rec['usd']:.4f}  {item['sentence'][:50]}", flush=True)
        if job.spent > job.max_usd and job.done < job.todo:
            job.stop = f"비용이 ${job.max_usd:.2f}를 넘어 멈췄습니다."
    return {}


def show(state: State, runtime: Runtime[Job]):
    """저장된 결과를 모두 모아 결과 화면을 만든다. 중간에 멈췄어도 끝난 문장까지 보여 준다."""
    job = runtime.context
    paths = [job.path(x) for x in state["items"]]
    records = [json.loads(p.read_text(encoding="utf-8")) for p in paths if p.exists()]
    job.page.write_text(render(job.report, records, state["skipped"], len(paths) - len(records)), encoding="utf-8")
    return {}


def build():
    g = StateGraph(State, context_schema=Job)
    for node in (pick, review, show):
        g.add_node(node.__name__, node)
    g.add_edge(START, "pick")
    g.add_edge("review", "show")
    g.add_edge("show", END)
    return g.compile()


REPORT = build()


def run(job, workers=4):
    return REPORT.invoke({}, context=job, config={"max_concurrency": workers})
