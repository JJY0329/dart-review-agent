"""평가용 MCP 서버. 제품과 같은 서버에 오류를 넣은 보고서를 물린다. 검토 에이전트가 띄운다."""
from eval.draft import draft
from tieout.report import Report
from tieout.server import serve

if __name__ == "__main__":
    serve(lambda company: Report(company, draft(company))).run()
