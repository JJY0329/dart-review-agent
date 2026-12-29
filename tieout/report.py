"""보고서 한 건. 본문 검색, 숫자로 찾기, 재무제표 조회를 제공한다. 모델을 쓰지 않는다."""
import re

from tieout.dart import FS, REPORT, STATEMENTS, YEAR, load, num
from tieout.money import WON, mark, say, unit_of
from tieout.parse import narrative
from tieout.search import BM25, HEAD, MONEY, split_report
from tieout.sentences import amounts, blocks as original, rcept_no

TOLD = "[서술] "  # 근거로 인정하지 않는 줄 앞에 붙인다. 모델도 보고, tools.sources도 이것으로 출처를 가른다
TOP = 8  # 검색 한 번에 돌려주는 조각 수
MAX_ROWS = 12  # 숫자로 찾기가 돌려주는 최대 행 수
CUT = 600  # 표의 행은 이 길이까지만 보여 준다
NOWHERE = "같은 값이 표와 재무제표에 없습니다. 항목 이름으로 search_report를 써 보세요."
UNITS = re.compile(r"단위\s*[:：]?[^)\]|]{0,20}?(조원|억원|백만원|천원|원)")
COLUMNS = {"thstrm_amount": 0, "frmtrm_amount": 1, "bfefrmtrm_amount": 2}  # 당기, 전기, 전전기


class Report:
    """blocks를 주면 그 글을 검토한다(평가할 때 오류를 넣은 보고서). 안 주면 받아 둔 원문을 쓴다."""

    def __init__(self, company, blocks=None):
        self.company, self.year = company, int(YEAR)
        self.blocks = blocks or original(company)
        self.rcept_no = rcept_no(company)
        self.rows = self._rows()
        units = {r["block"]: r["unit"] for r in self.rows}
        self.chunks = split_report(self.blocks, [units.get(i) for i in range(len(self.blocks))])
        self.index = BM25(["\n".join(line for _, line, _ in c) for c in self.chunks])

    def _rows(self):
        """표의 각 행에 섹션, 표 앞의 설명, 머리글을 붙인다."""
        out, section, notes, head, numbers, last = [], "", [], [], False, None
        for i, ((kind, text), told) in enumerate(zip(self.blocks, narrative(self.blocks))):
            money = bool(MONEY.search(text))
            if kind == "title":
                section, notes = text, []
            elif kind == "text":
                notes = (notes + [(told, text[-150:])])[-2:]
            else:
                if last != "row" or (numbers and not money and HEAD.search(text)):
                    head, numbers = [], False
                if not money and not numbers and len(head) < 5:
                    head = head + [text[:300]]
                numbers = numbers or money
                if money:
                    found = set(UNITS.findall(" ".join([*(n for _, n in notes), *head, text])))
                    out.append({"section": section, "notes": notes, "head": head, "text": text,
                                "values": [int(x.replace(",", "")) for x in MONEY.findall(text)],
                                "units": [WON[u] for u in found] or [1, 10 ** 3, 10 ** 6],
                                "block": i, "unit": unit_of(text, head, [n for _, n in notes], found)})
            last = kind
        return out

    def look(self, name, **args):
        """도구 이름으로 부르기. 결과 화면은 서버를 거치지 않고 이것으로 다시 조회한다."""
        return {"find_number": self.find_number, "search_report": self.search, "get_financials": self.financials}[name](**args)

    def search(self, query):
        """이름으로 찾기. 금액 옆에는 조·억 표기를 붙인다."""
        def show(i):
            return "\n".join(TOLD * told + mark(line, unit) for told, line, unit in self.chunks[i])
        return {"status": "ok", "chunks": [{"id": i, "text": show(i)} for i, _ in self.index.search(str(query), TOP)]}

    def find_number(self, number):
        """숫자로 찾기. 문장에 적힌 금액과 같은 값이 있는 표의 행과 재무제표 계정을 단위를 맞춰 찾는다."""
        text = str(number).strip()
        got = amounts(text) or amounts(text + "원")  # '1,908억'처럼 '원'을 빼고 적기도 한다
        if got:
            _, _, value, tol, _ = got[0]
            hit = lambda r: any(abs(v * u - value) <= tol for v in r["values"] for u in r["units"])
            accounts = self._accounts(value, tol)
        else:  # 금액이 아니면(점포 수, 비율 등) 적힌 그대로 찾는다
            m = re.search(r"\d[\d,]*(?:\.\d+)?", text)
            if not m:
                return {"status": "error", "message": "숫자를 문장에 적힌 그대로 넣으세요."}
            exact = re.compile(rf"(?<![\d,.]){re.escape(m[0])}(?![\d,]|\.\d)")
            hit, accounts = (lambda r: exact.search(r["text"])), []
        rows, seen = [], set()
        for r in self.rows:
            if r["text"] not in seen and hit(r):
                seen.add(r["text"])
                rows.append({"section": r["section"], "before": [TOLD * told + mark(n[-100:], cut=True) for told, n in r["notes"]],
                             "head": [h[:120] for h in r["head"]], "row": mark(r["text"][:CUT], r["unit"], cut=len(r["text"]) > CUT)})
        out = {"status": "ok", "accounts": accounts, "rows": rows[:MAX_ROWS]}
        if len(rows) > MAX_ROWS:
            out["message"] = "같은 값이 많아 앞쪽 일부만 보여 줍니다. 우연히 같은 숫자일 수 있으니 행의 이름을 꼭 확인하세요."
        elif not rows and not accounts:
            out["message"] = NOWHERE
        return out

    def _accounts(self, value, tol):
        out = []
        for fs, name in FS.items():
            for r in (load(self.company, str(self.year), REPORT, fs) or {}).get("list", []):
                for col, back in COLUMNS.items():
                    v = num(r.get(col))
                    if v and r["sj_div"] != "SCE" and abs(abs(v) - value) <= tol:
                        out.append({"fs": name, "statement": r["sj_nm"], "account": r["account_nm"], "year": self.year - back, "amount": mark(f"{v:,}", 1)})
        return out[:MAX_ROWS]

    @staticmethod
    def _won(amount):
        s = say(num(amount) or 0)
        return f"{amount}(={s})" if s else amount or ""

    def financials(self, fs_div, statement):
        """재무제표 하나를 통째로 돌려준다. 당기, 전기, 전전기가 함께 들어 있다."""
        if fs_div not in FS or statement not in STATEMENTS:
            return {"status": "error", "message": "입력값이 올바르지 않습니다."}
        d = load(self.company, str(self.year), REPORT, fs_div)
        rows = [r for r in (d or {}).get("list", []) if r["sj_div"] in STATEMENTS[statement]]
        if not rows:
            return {"status": "013", "message": "조회된 데이타가 없습니다."}
        return {"status": "ok", "fs": FS[fs_div], "unit": "원", "columns": ["계정", *(str(self.year - b) for b in COLUMNS.values())],
                "rows": [[r["account_nm"], *(self._won(r.get(c)) for c in COLUMNS)] for r in rows]}
