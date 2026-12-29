"""사업보고서 하나를 검토해 reports/회사명.html을 만든다.

python -m tieout 삼성SDI               # 보고서 전체
python -m tieout 삼성SDI --limit 10    # 앞의 10문장만

끝난 문장은 reports/회사명/에 저장된다. 끊겨도 같은 명령을 다시 실행하면 이어서 돌고, 처음부터 다시 하려면 그 폴더를 지운다.
"""
import argparse
import signal
import sys

import anthropic
from dotenv import load_dotenv

from tieout.dart import ROOT, companies, fetched
from tieout.lookup import Lookup
from tieout.parse import Unread
from tieout.pipeline import Job, run
from tieout.report import Report


def main():
    ap = argparse.ArgumentParser(prog="python -m tieout")
    ap.add_argument("company", help="companies.csv에 있는 회사명")
    ap.add_argument("--limit", type=int, help="앞에서부터 이만큼만 검토")
    ap.add_argument("--workers", type=int, default=4, help="동시에 검토할 문장 수")
    ap.add_argument("--max-usd", type=float, default=1.0, help="이번 실행 비용이 이 값을 넘으면 멈춤")
    a = ap.parse_args()
    if a.company not in companies():
        sys.exit(f"companies.csv에 없는 회사입니다. 쓸 수 있는 회사: {', '.join(companies())}")
    if not fetched(a.company):
        sys.exit(f"받아 둔 보고서가 없습니다. 먼저 실행하세요: python -m tieout.fetch {a.company}")
    try:
        report = Report(a.company)
    except Unread as e:
        sys.exit(f"{a.company}: {e} 검토를 시작하지 않았습니다.")
    load_dotenv()
    out = ROOT / "reports"
    look = Lookup()
    job = Job(anthropic.Anthropic(max_retries=6), report, look, out / a.company, out / f"{a.company}.html", a.limit, a.max_usd)

    def finish_soon(*_):  # 예외로 끊으면 기다리던 문장까지 모두 돌고 나서야 멈춘다
        job.stop = "Ctrl+C로 멈췄습니다."
        print("\n하고 있던 문장까지만 끝내고 멈춥니다.", flush=True)

    signal.signal(signal.SIGINT, finish_soon)
    with look:
        run(job, a.workers)
    print(f"이번 비용 ${job.spent:.3f}\n결과 화면: {job.page}")
    if job.stop:
        sys.exit(f"{job.stop}\n끝난 문장은 저장돼 있습니다. 같은 명령을 다시 실행하면 이어서 돕니다.")


if __name__ == "__main__":
    main()
