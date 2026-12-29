"""평가할 때 검토하게 할 보고서. 문항의 오류를 넣은 문장으로 바꿔 둔다."""
from functools import lru_cache

from eval.build import read
from tieout import sentences
from tieout.sentences import blocks


@lru_cache
def draft(company):
    """검토 대상 보고서 [(종류, 글)]. 오류를 넣은 문장으로 바꿔 둔다. 원문이 남아 있으면 검색만 해도 답이 새기 때문이다."""
    edits = [(x["original"], x["sentence"]) for x in read() if x["company"] == company and x["label"] == "error"]
    out = []
    for kind, text in blocks(company):
        for old, new in edits:
            text = text.replace(old, new)
        out.append((kind, text))
    return out


def context(item, size=300):
    """문장 바로 앞의 글. 검토 대상 보고서에서 가져오므로 다른 문항의 원문이 섞이지 않는다."""
    before = ""
    for kind, text in draft(item["company"]):
        if kind == "row":
            continue
        at = text.find(item["sentence"])
        if at >= 0:
            return f"{before} {text[:at]}".strip()[-size:]
        before = f"{before} {text}"[-size:]
    return ""


def after(item, size=800):
    """문장 바로 뒤의 글. 앞의 글과 마찬가지로 검토 대상 보고서에서 가져온다."""
    report = draft(item["company"])
    b, text = next((b, text) for b, (kind, text) in enumerate(report) if kind != "row" and item["sentence"] in text)
    return sentences.after(report, b, text[text.find(item["sentence"]) + len(item["sentence"]):], size)
