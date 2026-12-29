"""평가 문항 100개를 에이전트로 돌리고 채점한다. 끊겨도 같은 명령을 다시 실행하면 이어서 돈다.

python -m eval.run --run 새이름 --limit 3    # 세 문장만 테스트
python -m eval.run --run 새이름              # 전체
python -m eval.run --run 새이름 --only T016,T027    # 고른 문장만
"""
import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

import anthropic
from dotenv import load_dotenv

from eval.build import read
from eval.draft import after, context
from eval.grade import RUNS, report
from tieout.graph import solve
from tieout.lookup import Down, Lookup


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="claude-haiku-5-5")
    ap.add_argument("--run", required=True, help="runs 아래 결과 폴더 이름")
    ap.add_argument("--limit", type=int, help="앞에서부터 이만큼만 실행")
    ap.add_argument("--only", help="쉼표로 이은 문항 번호만 실행")
    ap.add_argument("--workers", type=int, default=4, help="동시에 검토할 문장 수")
    ap.add_argument("--max-usd", type=float, default=1.0, help="이번 실행 비용이 이 값을 넘으면 멈춤")
    a = ap.parse_args()
    load_dotenv()
    client = anthropic.Anthropic(max_retries=6)
    folder = RUNS / a.run
    folder.mkdir(parents=True, exist_ok=True)
    only = a.only.split(",") if a.only else None
    items, spent = [x for x in read() if not only or x["id"] in only], 0.0
    todo = [x for x in items[:a.limit] if not (folder / f"{x['id']}.json").exists()]

    def work(x, look):
        rec = solve(client, a.model, look, {**x, "context": context(x, 800), "after": after(x, 800)})
        (folder / f"{x['id']}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
        return x, rec

    with Lookup("eval.server") as look, ThreadPoolExecutor(a.workers) as pool:
        jobs = [pool.submit(work, x, look) for x in todo]
        for n, job in enumerate(as_completed(jobs), 1):
            stop = None
            try:
                x, rec = job.result()
                spent += rec["usd"]
                verdict = (f"{rec['first']['verdict']} → " if rec["first"] else "") + (rec["submission"] or {}).get("verdict", "미제출")
                if verdict.endswith("일부 확인"):
                    verdict += f" (확인 못 함: {rec['submission']['unchecked']})"
                print(f"{n:>3}/{len(todo)} {x['id']}  도구 {len(rec['calls'])}회  {verdict}  ${rec['usd']:.4f}", flush=True)
                if spent > a.max_usd:
                    stop = f"비용이 ${a.max_usd}를 넘어 멈췄습니다. 계속하려면 --max-usd를 올려 다시 실행하세요."
            except anthropic.APIStatusError as e:
                stop = f"API 오류 {e.status_code}: {e.message}\n끝난 문장은 저장돼 있으니 해결 후 다시 실행하세요."
            except anthropic.APIConnectionError:
                stop = "연결이 끊겼습니다. 다시 실행하면 이어서 돕니다."
            except Down as e:
                stop = str(e)
            if stop:
                pool.shutdown(wait=False, cancel_futures=True)  # 이미 시작한 문장은 끝까지 돌고 저장된다
                sys.exit(stop)
    report(a.run)


if __name__ == "__main__":
    main()
