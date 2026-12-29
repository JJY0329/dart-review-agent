"""검토 에이전트가 조회 도구를 쓰는 길. MCP 서버를 띄우고 붙어서 부른다."""
import sys
from contextlib import ExitStack
from functools import partial

from anyio.from_thread import start_blocking_portal
from mcp import Client, MCPError, StdioServerParameters

from tieout.dart import ROOT


class Down(Exception):
    """조회 서버가 답하지 못했다. 그대로 이어 가면 근거가 없는 문장처럼 보이므로 검토를 멈춘다."""


class Lookup:
    """with 안에서 쓴다. 서버와의 통신은 비동기라 따로 둔 스레드 하나가 맡고, 여러 문장이 동시에 불러도 된다."""

    def __init__(self, server="tieout.server", timeout=120):
        """server는 띄울 모듈 이름. 테스트할 때는 서버 객체를 바로 준다."""
        params = StdioServerParameters(command=sys.executable, args=["-m", server], cwd=ROOT) if isinstance(server, str) else server
        self.client = Client(params, read_timeout_seconds=timeout)

    def __enter__(self):
        with ExitStack() as stack:
            self.portal = stack.enter_context(start_blocking_portal())
            stack.enter_context(self.portal.wrap_async_context_manager(self.client))
            self.stack = stack.pop_all()
        return self

    def __exit__(self, *_):
        self.stack.close()

    def __call__(self, company, name, **args):
        try:
            r = self.portal.call(partial(self.client.call_tool, name, {"company": company, **args}))
        except MCPError as e:
            raise Down(f"조회 서버가 답하지 않아 멈췄습니다: {e}")
        if r.is_error:
            raise Down(f"조회 서버가 오류를 돌려줘 멈췄습니다: {r.content[0].text}")
        return r.structured_content
