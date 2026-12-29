"""보고서를 조회하는 MCP 서버. 도구는 숫자로 찾기, 본문 검색, 재무제표 조회 세 개다. 받아 둔 파일만 읽고, 모델과 API 키는 쓰지 않는다.

python -m tieout.server    # 표준 입출력으로 통신한다. 보통은 Claude Code나 검토 에이전트가 띄운다
"""
from functools import lru_cache
from threading import Lock
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from tieout.dart import FS, STATEMENTS, companies, fetched
from tieout.parse import Unread
from tieout.report import Report
from tieout.tools import FIND, FINANCIALS, SEARCH

GUIDE = """2024년 사업보고서의 숫자를 재무제표, 주석, 표에서 찾는다.
금액 뒤의 '(=112조 6,518억원)'은 서버가 붙인 표기이고 원문에는 없다. '[서술]'로 시작하는 줄은 회사가 글로 옮겨 적은 것이라 숫자의 근거로 쓰기 어렵다."""


def original(company):
    """받아 둔 원문 그대로의 보고서."""
    if company not in companies() or not fetched(company):
        raise ToolError(f"'{company}'의 보고서가 없습니다. 받아 둔 회사: {', '.join(c for c in companies() if fetched(c))}")
    try:
        return Report(company)
    except Unread as e:
        raise ToolError(f"{company}: {e}")


def told(tool, name, **more):
    """모델에게 주는 도구 설명을 그대로 쓴다."""
    return Field(description=tool["input_schema"]["properties"][name]["description"], **more)


def serve(report_of=original):
    """report_of는 회사명을 받아 Report를 돌려주는 함수. 평가할 때는 오류를 넣은 보고서를 준다."""
    mcp, lock, keep = MCPServer("tieout", instructions=GUIDE), Lock(), lru_cache(maxsize=8)(report_of)
    Company = Annotated[str, Field(description="회사명. 예: 삼성SDI")]

    def report(company):
        with lock:  # 여러 문장이 한꺼번에 물어도 보고서는 한 번만 읽는다
            return keep(company)

    def tool(t):
        return mcp.tool(description=t["description"], annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))

    @tool(FIND)
    def find_number(company: Company, number: Annotated[str, told(FIND, "number")]) -> dict[str, Any]:
        return report(company).find_number(number)

    @tool(SEARCH)
    def search_report(company: Company, query: Annotated[str, told(SEARCH, "query")]) -> dict[str, Any]:
        return report(company).search(query)

    @tool(FINANCIALS)
    def get_financials(company: Company, fs_div: Annotated[str, told(FINANCIALS, "fs_div", json_schema_extra={"enum": list(FS)})],
                       statement: Annotated[str, told(FINANCIALS, "statement", json_schema_extra={"enum": list(STATEMENTS)})]) -> dict[str, Any]:
        return report(company).financials(fs_div, statement)

    return mcp


if __name__ == "__main__":
    serve().run()
