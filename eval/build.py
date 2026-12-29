"""원문 문장 절반에 오류를 하나씩 넣어 평가 문항(eval/items.jsonl)을 만든다.

items.jsonl은 이 코드로 만든 뒤 사람이 읽고 확인하고 받은 원문의 표기에 맞춘 것이다.
다시 실행하면 덮어쓰므로 실행하지 않는다.
문장의 앞뒤 글은 저장하지 않는다. 평가할 때 받아 둔 원문에서 가져온다(eval/draft.py).
"""
import bisect
import json
import random
import re
from functools import lru_cache
from pathlib import Path

from tieout.dart import FS, REPORT, YEAR, load, num
from tieout.sentences import amounts, blocks, rcept_no, sentences

FILE = Path(__file__).with_name("items.jsonl")
COMPANIES = ["삼성전자", "LG전자", "삼성SDI", "현대모비스", "이마트"]
WAYS = {"증가": "감소", "감소": "증가", "신장": "감소", "성장": "감소", "유입": "유출", "유출": "유입"}
# 원문 자체에 오기가 있는 문장. 일부러 넣은 오류가 아니라 실제 공시의 실수라 따로 센다.
REAL = {
    "1조 1,247원(83.8%) 감소": "1조 1,247원",  # '억'이 빠짐
    "DX 부문의 제57기 매출은": "제57기",  # 2024년은 제56기
    "2조 1,169억원 증가한 것에 기인": "2조 1,169억원 증가",  # 재무제표에서는 7조 515억 → 4조 9,346억으로 감소
}
PER_COMPANY = 10
# 전년 값이나 별도 값으로 바꿀 때는 뜻이 분명한 주요 계정만 쓴다 (금액이 우연히 같은 계정과 섞이지 않게)
CORE = {"ifrs-full_" + x for x in (
    "Revenue ProfitLoss Assets Liabilities Equity CurrentAssets NoncurrentAssets CurrentLiabilities NoncurrentLiabilities Inventories "
    "CashAndCashEquivalents CashFlowsFromUsedInOperatingActivities CashFlowsFromUsedInInvestingActivities "
    "CashFlowsFromUsedInFinancingActivities PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities").split()} | {"dart_OperatingIncomeLoss"}
QUOTA = {"숫자": 12, "자릿수·단위": 9, "전년 값": 8, "연결/별도": 5, "증감 방향": 8, "비율": 8}


@lru_cache
def api_values(company):
    """이 보고서의 재무제표에 있는 모든 금액 → [(연결/별도, 계정, 열)]"""
    out = {}
    for fs in FS:
        for r in load(company, YEAR, REPORT, fs)["list"]:
            if r["sj_div"] != "SCE":
                for col in ("thstrm_amount", "frmtrm_amount", "bfefrmtrm_amount"):
                    v = num(r.get(col))
                    if v:
                        out.setdefault(abs(v), []).append((fs, r["account_id"], r["sj_div"], col))
    return out


@lru_cache
def table_values(company):
    nums = {int(x.replace(",", "")) for kind, t in blocks(company) if kind == "row" for x in re.findall(r"\d{1,3}(?:,\d{3})+", t)}
    return sorted({n * k for n in nums for k in (1, 10 ** 3, 10 ** 6, 10 ** 8)})


def match(values, v, tol):
    i = bisect.bisect_left(values, v - tol)
    return values[i] if i < len(values) and values[i] <= v + tol else None


def evidence(company, v, tol):
    if match(sorted(api_values(company)), v, tol) is not None:
        return "api"
    # 유효숫자가 적으면 표의 아무 숫자와 우연히 맞을 수 있어 근거로 치지 않는다
    if v / tol >= 1000 and match(table_values(company), v, tol) is not None:
        return "table"
    return "none"


def style(v, how):
    """금액을 원문과 같은 표기로 적는다."""
    eok = round(v / 10 ** 8)
    if how == "조억":
        return f"{eok // 10000}조 {eok % 10000:,}억" if eok >= 10000 else f"{eok:,}억"
    return f"{round(v / {'억': 10 ** 8, '백만': 10 ** 6}[how]):,}{how}"


def swap(sentence, start, end, new):
    tail = "원" if sentence[start:end].rstrip().endswith("원") else ""
    gap = " " if re.search(r"\s원$", sentence[start:end]) else ""
    return sentence[:start] + new + gap + tail + sentence[end:], new


def same_account(company, v, tol, fs_from, col_from, fs_to, col_to):
    """같은 계정의 다른 기준 값 (전년 값, 별도 값)."""
    out = set()
    for value, where in api_values(company).items():
        if abs(value - v) <= tol:
            for fs, account, sj, col in where:
                if account in CORE and col == col_from and (fs_from is None or fs == fs_from):
                    for r in load(company, YEAR, REPORT, fs_to or fs)["list"]:
                        if r["account_id"] == account and r["sj_div"] == sj and num(r.get(col_to)):
                            out.add(num(r[col_to]))
    return out.pop() if len(out) == 1 else None


def mutate(kind, item, rng):
    """(오류를 넣은 문장, 바뀐 부분, 원래 부분) 또는 None"""
    c, s = item["company"], item["sentence"]
    sure = [a for a in amounts(s) if a[4] in ("조억", "억", "백만") and evidence(c, a[2], a[3]) != "none"]
    rng.shuffle(sure)
    for st, en, v, tol, how in sure:
        old = s[st:en]
        if kind == "숫자":
            digits = [i for i in range(st, en) if s[i].isdigit()][1:]
            options = []
            for i in digits:
                for d in "0123456789":
                    new = s[st:i] + d + s[i + 1:en]
                    nv = amounts(new)[0][2] if amounts(new) else 0
                    lead = d == "0" and not s[i - 1].isdigit() and s[i - 1] != ","  # '40조 0,973억' 같은 표기는 만들지 않는다
                    if d != s[i] and not lead and 0.01 <= abs(nv - v) / v <= 0.3 and evidence(c, nv, tol) == "none":
                        options.append((s[:i] + d + s[i + 1:], new.rstrip("원 "), old))
            if options:
                return rng.choice(options)
        elif kind == "자릿수·단위" and v >= 10 ** 10:
            if how == "조억":
                return *swap(s, st, en, style(v / 10, how)), old
            other = "백만" if how == "억" else "억"
            new = old.replace(how, other)
            return s[:st] + new + s[en:], new.rstrip("원 "), old
        elif kind == "전년 값" and not re.search("전기말|전기 말", s):
            p = same_account(c, v, tol, None, "thstrm_amount", None, "frmtrm_amount")
            if p and 0.2 < p / v < 5 and abs(p - v) / v > 0.03 and style(p, how) not in s:
                return *swap(s, st, en, style(p, how)), old
        elif kind == "연결/별도" and "연결" in s:
            p = same_account(c, v, tol, "CFS", "thstrm_amount", "OFS", "thstrm_amount")
            if p and p > 0.05 * v and abs(p - v) / v > 0.03:
                return *swap(s, st, en, style(p, how)), old
    if kind == "증감 방향" and sure and "△" not in s:
        hits = list(re.finditer(r"(?:(?:\d[\d,]*\s*조\s*)?\d[\d,.]*\s*(?:조|억|백만)\s*원?|\d[\d.]*\s*%)\s*(?:\([^)]*\)|\))?\s*(?:이|을|만큼)?\s*(증가|감소|신장|성장|유입|유출)", s))
        if hits:
            m = rng.choice(hits)
            new = WAYS[m[1]]
            return s[:m.start(1)] + new + s[m.end(1):], s[m.start():m.start(1)] + new, m[0]
    if kind == "비율" and sure:
        hits = list(re.finditer(r"\d+\.\d(?=%)", s))
        if hits:
            m = rng.choice(hits)
            old = float(m[0])
            new = round(old + rng.choice([-1, 1]) * max(2.0, old * rng.uniform(0.15, 0.4)), 1)
            new = new if new > 0.5 else round(old * 1.5 + 2, 1)
            return s[:m.start()] + f"{new}" + s[m.end():], f"{new}%", f"{m[0]}%"
    return None


def build(seed=7):
    rng = random.Random(seed)
    out, left = [], dict(QUOTA)
    pool = {c: sentences(c) for c in COMPANIES}
    for c in COMPANIES:
        rng.shuffle(pool[c])
        for it in list(pool[c]):
            for mark, target in REAL.items():
                if mark in it["sentence"]:
                    out.append({**it, "original": it["sentence"], "label": "real", "kind": "실제 오기", "target": target})
                    pool[c].remove(it)
    # 만들기 어려운 오류부터 채운다
    for kind in sorted(QUOTA, key=lambda k: ["연결/별도", "전년 값", "증감 방향", "비율", "자릿수·단위", "숫자"].index(k)):
        turn = 0
        while left[kind] and turn < 200:
            c = COMPANIES[turn % len(COMPANIES)]
            turn += 1
            if sum(x["company"] == c and x["label"] == "error" for x in out) >= PER_COMPANY:
                continue
            used = {(x["kind"], x["was"]) for x in out if x["company"] == c and x["label"] == "error"}
            for it in pool[c]:
                got = mutate(kind, it, rng)
                if got and (kind, got[2]) not in used:
                    out.append({**it, "original": it["sentence"], "sentence": got[0], "label": "error", "kind": kind, "target": got[1], "was": got[2]})
                    pool[c].remove(it)
                    left[kind] -= 1
                    break
    for c in COMPANIES:
        for it in pool[c][:PER_COMPANY]:
            sure = all(evidence(c, a[2], a[3]) != "none" for a in amounts(it["sentence"]))
            out.append({**it, "original": it["sentence"], "label": "clean", "kind": "근거 뚜렷" if sure else "근거 불분명"})
    rng.shuffle(out)
    return [{"id": f"T{i:03d}", "source": f"{YEAR}년 사업보고서, DART 접수번호 {rcept_no(x['company'])}", **{k: v for k, v in x.items() if k != "context"}} for i, x in enumerate(out, 1)]


DROP = {"T012", "T067"}  # 오류를 넣을 때 비교할 근거까지 같이 바뀌어 답할 수 없는 문항
# 원문은 '사채 및 장기차입금'이 5,198억원 늘었다고 했지만, 현금흐름표로 계산하면 장기차입금만 5,198억원이고 사채까지 합치면 5,863억원이다.
# T004는 유형자산 손상차손 27,703백만원을 '유형자산'이라는 말 없이 적어 영업권 등의 손상처럼 읽힌다.
MOVE = {"T025": {"label": "real", "kind": "실제 오기", "target": "5,198억원"},
        "T004": {"label": "real", "kind": "실제 오기", "target": "27,703백만원"}}


def read():
    items = [json.loads(x) for x in FILE.read_text(encoding="utf-8").splitlines() if x.strip()]
    return [{**x, **MOVE.get(x["id"], {})} for x in items if x["id"] not in DROP]


if __name__ == "__main__":
    items = build()
    FILE.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items), encoding="utf-8")
    print(f"{FILE.name}: {len(items)}문항")
