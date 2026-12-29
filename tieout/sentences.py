"""보고서 원문을 열고, 숫자를 말하는 문장을 뽑고, 문장 속 금액을 읽는다."""
import re
import zipfile
from collections import Counter
from functools import lru_cache

from tieout.dart import DOCS, REPORT, YEAR, load
from tieout.parse import in_notes, to_blocks

SECTIONS = ("사업의 개요", "주요 제품", "매출 및 수주", "기타 재무", "경영진단")
UNIT = {"조": 10 ** 12, "십억": 10 ** 9, "억": 10 ** 8, "백만": 10 ** 6, "천": 10 ** 3}
SMALL, BIG = {"": 1, "십": 10, "백": 100, "천": 1000}, {"조": 10 ** 12, "억": 10 ** 8, "만": 10 ** 4}
AMOUNT = re.compile(r"(?P<jo>\d[\d,]*)\s*조\s*(?P<eok>\d[\d,]*)\s*억\s*원?|(?P<n>\d[\d,]*(?:\.\d+)?)\s*(?P<u>조|십억|억|백만|천)\s*원")
TERM = r"(\d[\d,]*(?:\.\d+)?)\s*([십백천]?)(조|억|만|(?<=[십백천]))"  # '7천만', '43억', '6천'
LONG = re.compile(rf"(?:{TERM}\s*)+원")  # '2억 7천만원', '43억 6천 9백만원'처럼 AMOUNT가 읽지 못하거나 끝만 읽는 금액
SENTENCE = re.compile(r"(?<=[다음임됨])\.\s+|(?<=니다)\.\s*|\s(?=[-•▶·○]\s)")


def rcept_no(company):
    return load(company, YEAR, REPORT, "CFS")["list"][0]["rcept_no"]


@lru_cache
def blocks(company):
    r = rcept_no(company)
    with zipfile.ZipFile(DOCS / f"{r}.zip") as z:
        names = z.namelist()
        name = f"{r}.xml" if f"{r}.xml" in names else max(names, key=lambda n: z.getinfo(n).file_size)
        return to_blocks(z.read(name))


def amounts(text):
    """문장 속 금액: (시작, 끝, 원 단위 값, 반올림 오차, 표기 방식)"""
    out = []
    for m in LONG.finditer(text):
        if AMOUNT.fullmatch(m[0]):
            continue
        total = group = 0
        for n, small, big in re.findall(TERM, m[0]):  # '6천 9백만'은 (6천 + 9백) × 만
            size = SMALL[small]
            group += float(n.replace(",", "")) * size
            if big:
                total, group, size = total + group * BIG[big], 0, size * BIG[big]
        out.append((m.start(), m.end(), total + group, size / 10 ** len(n.partition(".")[2]), "긴"))
    for m in AMOUNT.finditer(text):
        if any(a < m.end() and m.start() < b for a, b, *_ in out if _[-1] == "긴"):
            continue
        if m["jo"]:
            v, tol, style = int(m["jo"].replace(",", "")) * 10 ** 12 + int(m["eok"].replace(",", "")) * 10 ** 8, 10 ** 8, "조억"
        else:
            dec = len(m["n"].split(".")[1]) if "." in m["n"] else 0
            v, tol, style = float(m["n"].replace(",", "")) * UNIT[m["u"]], UNIT[m["u"]] / 10 ** dec, m["u"] if not dec else "소수"
        out.append((m.start(), m.end(), v, tol, style))
    return sorted(out)


def sentences(company):
    """서술 섹션에서 금액이 든 문장. 앞 문맥도 함께 돌려준다. 평가 문항을 만들 때 쓴 것이라 바꾸지 않는다."""
    out, section, before, seen = [], "", "", set()
    for kind, text in blocks(company):
        if kind == "title":
            if any(s in text for s in SECTIONS):
                section, before = text, ""
            elif re.match(r"^(\d+\.|[IVX]+\.)", text):
                section = ""
            else:
                before = text
        elif kind == "text" and section:
            for part in (p.strip() for p in SENTENCE.split(text)):
                if 15 <= len(part) <= 350 and AMOUNT.search(part) and part not in seen:
                    seen.add(part)
                    out.append({"company": company, "section": section, "context": before[-300:], "sentence": part})
                before = f"{before} {part}".strip()
    return out


def after(blocks, b, rest, size):
    """문장 바로 뒤의 글을 size자까지. rest는 b번째 블록에서 문장 뒤에 남은 글이고, 표의 행은 뺀다."""
    for kind, text in blocks[b + 1:]:
        if len(rest) >= size:
            break
        if kind != "row":
            rest = f"{rest} {text}"
    return rest.lstrip(". ")[:size]


RATIO = re.compile(r"\d\s*%|\d{1,3}(?:,\d{3})+|\d\s*(?:조|억|백만)")  # 금액 표기가 아닌 비율과 숫자. '6,137억'처럼 '원'이 빠진 금액도 있다
ARTICLE = re.compile(r"제\s*\d+\s*조(?:의\s*\d+)?(?!\s*[\d원])")  # 법 조항 번호. '제16조의 2'
NUMBERED = re.compile(r"(\d+(-\d+)?|[IVX]+)\.")


def to_review(company, blocks, size=800):
    """보고서에서 검토할 문장과, 숫자가 있지만 검토하지 않는 문장의 개수 {이유: 개수}.

    금액이 든 문장은 주석만 빼고 모두, 비율이나 숫자만 있는 문장은 사업 실적을 말하는 섹션(SECTIONS)의 것만 검토한다."""
    items, skipped = {}, {}
    section, main, before = "", False, ""
    for b, ((kind, text), noted) in enumerate(zip(blocks, in_notes(blocks))):
        if kind == "row":
            continue
        if kind == "title" and any(s in text for s in SECTIONS):
            section, main = text, True
        elif kind == "title" and NUMBERED.match(text):
            section, main = text, False
        for part in (p.strip() for p in SENTENCE.split(text)) if kind == "text" else ():
            money = bool(amounts(part))
            if not money and not RATIO.search(ARTICLE.sub(" ", part)):  # 숫자가 없거나 법 조항 번호뿐이면 검토할 것이 없다
                continue
            if noted:
                skipped.setdefault(part, "재무제표 주석")
            elif not money and not main:
                skipped.setdefault(part, "다른 섹션의 비율·숫자")
            elif part not in items:
                at = text.find(part)
                items[part] = {"company": company, "section": section, "context": f"{before} {text[:at]}".strip()[-size:],
                               "after": after(blocks, b, text[at + len(part):], size), "sentence": part}
        before = f"{before} {text}"[-size:]
    return list(items.values()), Counter(why for part, why in skipped.items() if part not in items)
