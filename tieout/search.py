"""보고서를 조각으로 나누고 BM25로 검색한다."""
import math
import re
from collections import Counter

from tieout.parse import narrative

MONEY = re.compile(r"\d{1,3}(?:,\d{3})+")
HEAD = re.compile(r"단위|당기|전기|제\s*\d+\s*기|구\s*분")


def split_report(blocks, units, size=1500, overlap=300):
    """줄 단위로 약 1,500자씩, 300자 겹치게 자른다. 표 중간에서 시작하는 조각에는 그 표의 제목과 머리글(단위, 당기/전기)을 이어 붙인다.
    units는 블록마다의 금액 단위이고, 조각은 (서술인지, 줄, 단위)의 목록이다. 잘린 줄은 숫자도 잘렸을 수 있어 단위를 붙이지 않는다."""
    chunks, cur, length, lead = [], [], 0, []
    section, notes, head, numbers, last = "", [], [], False, None

    def flush():
        chunks.append(lead + cur)

    for (kind, text), told, unit in zip(blocks, narrative(blocks), units):
        money = bool(MONEY.search(text))
        if kind == "title":
            section, notes, head, numbers = text, [], [], False
        elif kind == "text":
            notes, head, numbers = (notes + [(told, text[-150:], None)])[-2:], [], False
        else:
            if last != "row" or (numbers and not money and HEAD.search(text)):  # 새 표가 시작됨
                head, numbers = [], False
            if not money and not numbers and len(head) < 5:
                head = head + [(False, text[:300], None)]
            numbers = numbers or money
        last = kind
        for line in (text[i:i + size] for i in range(0, len(text), size)):
            if cur and length + len(line) + 1 > size:
                flush()
                while cur and (length > overlap or length + len(line) + 1 > size):
                    length -= len(cur.pop(0)[1]) + 1
                lead = [(False, f"[{section}]", None)]
                if kind == "row" and money and head and head[-1] not in cur:
                    lead += [n for n in notes if n not in cur] + head
            cur.append((told, line, unit if len(text) <= size else None))
            length += len(line) + 1
    if cur:
        flush()
    return chunks


def tokens(text):
    """한국어는 두 글자씩, 숫자와 영어는 덩어리째 나눈다."""
    out = []
    for w in re.findall(r"[가-힣]+|[A-Za-z]+|\d[\d,.]*", text.lower()):
        out += [w] if not "가" <= w[0] <= "힣" or len(w) < 3 else [w[i:i + 2] for i in range(len(w) - 1)]
    return out


class BM25:
    def __init__(self, docs, k1=1.5, b=0.75):
        self.docs, self.k1, self.b = docs, k1, b
        self.tf = [Counter(tokens(d)) for d in docs]
        self.len = [sum(t.values()) for t in self.tf]
        self.avg = sum(self.len) / max(1, len(docs))
        df = Counter(w for t in self.tf for w in t)
        self.idf = {w: math.log(1 + (len(docs) - n + 0.5) / (n + 0.5)) for w, n in df.items()}

    def search(self, query, k):
        q = [w for w in set(tokens(query)) if w in self.idf]
        score = [sum(self.idf[w] * t[w] * (self.k1 + 1) / (t[w] + self.k1 * (1 - self.b + self.b * n / self.avg)) for w in q if w in t)
                 for t, n in zip(self.tf, self.len)]
        top = sorted(range(len(self.docs)), key=lambda i: -score[i])[:k]
        return [(i, self.docs[i]) for i in top if score[i] > 0]
