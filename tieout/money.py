"""금액의 단위. 도구 결과의 금액 옆에 조·억 표기를 붙이고, 글 속 금액을 원 단위로 읽는다. 모델이 단위를 직접 바꾸다 틀리는 것을 막는다."""
import re

from tieout.sentences import amounts

WON = {"조원": 10 ** 12, "억원": 10 ** 8, "백만원": 10 ** 6, "천원": 10 ** 3, "원": 1}
MOST = 10 ** 15  # 1,000조원이 넘으면 주식 수이거나 단위를 잘못 읽은 것이다
CELL = re.compile(r"\(?[-△▲]?\s*(\d{1,3}(?:,\d{3})+)\)?")  # 숫자 하나만 든 표의 칸. 쉼표가 없으면 비율이나 연도, 소수이면 환율이나 수량일 수 있어 뺀다
WRITTEN = re.compile(r"(?<![\d,.])(\d[\d,]*(?:\.\d+)?)\s*(백만|천)?\s*원(?!/)")  # 글에 '160,505백만원'처럼 단위까지 적힌 금액
MARKED = re.compile(r"(\d[\d,]*(?:\.\d+)?)(\)?(?:\s*(?:백만|천)?\s*원)?)\(=-?(?:([\d,]+)조 ?)?(?:([\d,.]+)억)?원\)")
DECLARED = re.compile(r"단위\s*[:：]\s*([^)\]|]{1,40})")
NOT_MONEY = re.compile(r"주식\s*수|주식.{0,6}총수|주식\(주\)|주당|수량|인원|면적|단가|\((?:원|천원|천주|명|대|톤)\)")  # 줄에 따로 적힌 단위도 표의 단위와 다르다


def say(won):
    """조·억 표기. 47098144142 → '471억원'. 1억원이 안 되면 None."""
    eok = abs(won) / 10 ** 8
    if not 1 <= eok < MOST / 10 ** 8:
        return None
    sign, n = "-" if won < 0 else "", round(eok)
    if n >= 10 ** 4:
        return f"{sign}{n // 10 ** 4:,}조" + (f" {n % 10 ** 4:,}억원" if n % 10 ** 4 else "원")
    return f"{sign}{n:,}억원" if n >= 100 else f"{sign}{eok:.1f}억원"


def unit_of(row, head, notes, found):
    """이 행의 금액 단위(원으로 몇인지). 단위가 하나로 정해지지 않거나 주식 수, 외화 등이 섞인 표이면 None."""
    around = " ".join([*notes, *head, row])
    others = {u.strip() for d in DECLARED.findall(around) for u in re.split(r"[,/]", d)} - {*WON, "%", ""}
    if len(found) != 1 or others or NOT_MONEY.search(" ".join([*head, row])):
        return None
    return WON[next(iter(found))]


def mark(text, unit=None, cut=False):
    """금액 뒤에 '(=112조 6,518억원)'을 붙인다. unit은 표의 단위이고, cut이면 중간에서 잘린 줄이라 양 끝의 칸은 건드리지 않는다."""
    def tail(number, u, negative=False):
        s = say(float(number.replace(",", "")) * u * (-1 if negative else 1))
        return f"(={s})" if s else ""

    text = WRITTEN.sub(lambda m: m[0] + (tail(m[1], WON[(m[2] or "") + "원"]) if m.start() else ""), text)  # 맨 앞의 숫자는 잘린 것일 수 있다
    if unit:
        cells = text.split(" | ")
        for i, c in enumerate(cells):
            m = CELL.fullmatch(c.strip())
            if m and not (cut and i in (0, len(cells) - 1)):
                cells[i] = c + tail(m[1], unit, c.strip()[0] in "(-△▲")
        text = " | ".join(cells)
    return text


def unmark(text):
    """mark가 붙인 표기를 떼어 낸 글과, 표기가 붙어 있던 금액 {(쉼표를 뗀 숫자, 원 단위 값)}."""
    seen = set()

    def off(m):
        n = m[1].replace(",", "")
        about = float((m[3] or "0").replace(",", "")) * 10 ** 12 + float((m[4] or "0").replace(",", "")) * 10 ** 8
        seen.add((n, float(n) * min(WON.values(), key=lambda u: abs(float(n) * u - about))))
        return m[1] + m[2]

    return MARKED.sub(off, text), seen


NO_WON = re.compile(r"(\d\s*(?:조|십억|억|백만))(?!\s*원|\s*\d|\s*(?:달러|불|유로|엔|위안|US|EUR|대|명|개|주|톤))")


def said(text):
    """글이 말하는 금액: (표기, 원 단위 값, 반올림 오차). '471억'처럼 '원'을 빼고 적은 것도 읽는다."""
    text = NO_WON.sub(r"\1원", text or "")
    return [(text[a:b].strip(), v, tol) for a, b, v, tol, _ in amounts(text)]
