"""지적 하나에서 '적힌 값 → AI가 본 값'을 뽑는다. AI가 틀렸다고 옮긴 부분(wrong_text)과 제안한 글(should_be)의 숫자를 견준다. 결과 화면에만 쓴다."""
import re
from difflib import SequenceMatcher

from tieout.evidence import written
from tieout.sentences import ARTICLE

OTHER = re.compile(r"(?P<비율>[△▲-]?\d[\d,]*(?:\.\d+)?\s*%p?)|(?P<연도>(?:19|20)\d\d년)|(?P<기수>제\s*\d+\s*기)|(?P<수>\d[\d,]*(?:\.\d+)?\s*(?:개점|개사|개|명|주|건|배|포인트))")
WAY = re.compile(r"증가|감소|상승|하락|확대|축소|유입|유출|흑자|적자|순증|순감")
NEAR = 14  # '76.5% 증가'처럼 숫자 뒤 이 글자 수 안에 나온 방향만 그 숫자의 것으로 본다


def figures(text):
    """글 속 숫자를 나온 순서대로: {text, kind, value, tol, way, said}. way는 바로 뒤에 나온 증가, 감소 같은 말이고, said는 숫자부터 그 말까지이다."""
    found = [{"text": t, "kind": "금액", "value": v, "tol": tol, "at": text.find(t)} for t, v, tol in written(text)]
    rest = ARTICLE.sub(lambda m: " " * len(m[0]), text)
    for f in found:
        rest = rest.replace(f["text"], "□" * len(f["text"]))
    for m in OTHER.finditer(rest):
        value = float(re.sub(r"[^\d.]", "", m[0]))
        if all((f["kind"], f["value"]) != (m.lastgroup, value) for f in found):
            found.append({"text": m[0], "kind": m.lastgroup, "value": value, "tol": 0, "at": m.start()})
    found.sort(key=lambda f: f["at"])
    for f, after in zip(found, [*(f["at"] for f in found[1:]), len(text)]):
        end = f["at"] + len(f["text"])
        way = WAY.search(text[end:min(after, end + NEAR)])
        f["way"] = way[0] if way else ""
        f["said"] = text[f["at"]:end + way.end()] if way else f["text"]
    return found


def same(a, b):
    return a["kind"] == b["kind"] and abs(a["value"] - b["value"]) <= 0.51 * max(a["tol"], b["tol"])


def changes(submission):
    """[(적힌 값, AI가 본 값)]. 각각 figures의 숫자이고, AI가 본 값을 뽑을 수 없으면 None이다."""
    wrong, right = figures(submission.get("wrong_text") or ""), figures(submission.get("should_be") or "")
    turned = [(w, r) for w in wrong for r in right if same(w, r) and w["way"] and r["way"] and w["way"] != r["way"]]
    lost = [w for w in wrong if not any(same(w, r) for r in right)]
    new = []
    for r in right:
        if not any(same(r, x) for x in wrong + new):  # '126,770백만원(1,268억원)'처럼 같은 값을 다시 적은 것은 한 번만
            new.append(r)
    def pairs(mentioned):
        """종류가 같은 숫자끼리 차례로 짝짓는다. mentioned이면 'A가 아니라 B'처럼 제안에 다시 적힌 값도 적힌 값으로 본다."""
        out = []
        for kind in ("금액", "비율", "수", "기수", "연도"):
            mine = [w for w in (wrong if mentioned else lost) if w["kind"] == kind]
            his = [r for r in new if r["kind"] == kind]
            if his and not (mentioned and len(mine) > 1):
                out += zip(mine, his)
        return [p for p in out if p[0]["kind"] == out[0][0]["kind"] or p[0]["kind"] in ("금액", "비율")]

    first = [w for kind in ("금액", "비율", "수", "기수", "연도") for w in lost + wrong if w["kind"] == kind][:1]
    return pairs(False) or turned or pairs(True) or [(w, None) for w in first]


def wording(submission):
    """숫자는 모두 맞고 표현만 틀린 지적이면 (고쳐야 할 표현들, 제안한 문구를 나눈 [(글, 바뀐 곳인지)]). 숫자가 달라지는 지적이면 None."""
    wrong, right = submission.get("wrong_text") or "", submission.get("should_be") or ""
    mine, his = figures(wrong), figures(right)
    if not mine or not all(any(same(f, x) for x in there) for here, there in ((mine, his), (his, mine)) for f in here) or any(r for _, r in changes(submission)):
        return None
    a, b = ([m.span() for m in re.finditer(r"\S+", t)] for t in (wrong, right))
    diff = [d for d in SequenceMatcher(None, [wrong[i:j] for i, j in a], [right[i:j] for i, j in b], False).get_opcodes() if d[0] != "equal"]
    diff = [d for d in diff if d[0] == "replace"] or [d for d in diff if d[0] == "delete"]  # 말을 줄이느라 뺀 곳은 다른 바뀐 곳이 없을 때만
    fix = [(wrong[a[i][0]:a[j - 1][1]], b[k][0] if n > k else 0, b[n - 1][1] if n > k else 0) for _, i, j, k, n in diff]
    fix = [f for f in fix if re.search(r"\d", f[0])] or fix  # 숫자에 붙은 표현이 있으면 그것만
    parts, last = [], 0
    for _, start, end in fix:
        parts += [(right[last:start], False), (right[start:end], True)] if end else []
        last = max(last, end)
    return [f[0] for f in fix] or [wrong], [p for p in [*parts, (right[last:], False)] if p[0]]
