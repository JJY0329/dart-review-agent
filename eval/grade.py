"""검토 결과 채점: 넣은 오류를 잡았는지, 멀쩡한 문장을 틀렸다고 했는지.

python -m eval.grade 실행이름    # runs/실행이름/의 결과
"""
import argparse
import json
import re
import sys
from collections import Counter

from eval.build import QUOTA, read
from tieout.dart import ROOT
from tieout.tools import tidy, unverified

RUNS = ROOT / "runs"


def norm(s):
    return re.sub(r"[\s,]", "", s or "")


def located(target, wrong_text):
    """틀린 자리를 제대로 짚었는가. 표기가 조금 달라도 핵심 숫자가 들어 있으면 인정한다."""
    t, w = norm(target), norm(wrong_text)
    key = max(re.findall(r"\d+(?:\.\d+)?", t), key=len)
    return bool(w) and (key in w or w in t)


def grade(item, rec):
    s = tidy(rec.get("submission") or {})
    v = "일부 확인" if unverified(s) else s.get("verdict")  # 이 판정이 없던 때의 결과도 같은 기준으로 센다
    if v not in ("일치", "일부 확인", "불일치", "표기오류", "확인불가"):
        return "미제출"
    v = "불일치" if v == "표기오류" else v  # 둘 다 사람에게 지적하는 것이므로 똑같이 센다
    if item["label"] == "clean":
        return "오탐" if v == "불일치" else v
    if v == "일부 확인":  # 틀린 숫자를 확인하지 못했다고 밝혔으면 놓친 것과 구별한다
        return v if located(item["target"], s.get("unchecked")) else "놓침"
    if v == "불일치":
        return "잡음" if located(item["target"], s.get("wrong_text")) else "다른 곳을 지목"
    return {"일치": "놓침", "확인불가": "확인불가"}[v]


def rows_of(run):
    recs = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in (RUNS / run).glob("T*.json")}
    return [(x, recs[x["id"]], grade(x, recs[x["id"]])) for x in read() if x["id"] in recs]


def before_recheck(rows):
    """불일치를 다시 확인하기 전의 판정으로 채점한 결과."""
    return [(x, r, grade(x, {"submission": r.get("first") or r["submission"]})) for x, r, _ in rows]


def count(rows, label, kind=None):
    return Counter(g for x, _, g in rows if x["label"] == label and kind in (None, x["kind"]))


def show(c):
    return ", ".join(f"{k} {n}" for k, n in c.most_common()) or "-"


def report(run):
    rows = rows_of(run)
    if not rows:
        sys.exit(f"결과가 없습니다: runs/{run}")
    print(f"\n[{run}] {len(rows)}/{len(read())}문장")
    err, clean, real = (count(rows, x) for x in ("error", "clean", "real"))
    print(f"\n오류를 넣은 문장 {sum(err.values())}개: {show(err)}")
    for k in QUOTA:
        c = count(rows, "error", k)
        if c:
            print(f"  {k}: 잡음 {c['잡음']}/{sum(c.values())}")
    print(f"\n원문 그대로인 문장 {sum(clean.values())}개: {show(clean)}")
    for k in ("근거 뚜렷", "근거 불분명"):
        c = count(rows, "clean", k)
        if c:
            print(f"  {k}: {show(c)}")
    print(f"\n실제 공시의 오기 {sum(real.values())}개: {show(real)}")
    tools = Counter(t for _, r, _ in rows for t in {c["tool"] for c in r["calls"]})
    print("\n쓴 도구(문장 수): " + (", ".join(f"{k} {n}" for k, n in tools.most_common()) or "없음"))
    loose = [x["id"] for x, r, _ in rows if r.get("ungrounded")]
    if any("ungrounded" in r for _, r, _ in rows):
        print(f"근거로 댄 숫자를 조회 결과에서 찾지 못한 판정: {len(loose)}개 {', '.join(loose)}")
    partly = [(x, unverified(tidy(r["submission"])) or r["submission"]["unchecked"]) for x, r, g in rows if g == "일부 확인" or (r.get("submission") or {}).get("verdict") == "일부 확인"]
    print(f"일부 확인: {len(partly)}개" + "".join(f"\n  {x['id']} 확인 못 함: {left}" for x, left in partly))
    if any("first" in r for _, r, _ in rows):
        blocked = [f"{x['id']}({r['blocked']['verdict']})" for x, r, _ in rows if r.get("blocked")]
        print(f"인정하는 근거가 없거나 자릿수가 달라 확인불가로 바꾼 판정: {len(blocked)}개 {', '.join(blocked)}")
        again = [(x, r, was, now) for (x, r, was), (_, _, now) in zip(before_recheck(rows), rows) if r.get("first")]
        print(f"\n불일치를 다시 확인한 문장 {len(again)}개 (처음 채점 → 최종 채점)")
        for x, r, was, now in again:
            print(f"  {x['id']} {x['kind']}: {was} → {now}" + (f" ({r['submission']['verdict']})" if was != now else ""))
        print(f"조회 한도에 걸린 문장: {sum(any(c.get('limit') for c in r['calls']) for _, r, _ in rows)}개, "
              f"한 번에 넣은 최대 입력: {max(max(r['tokens']) for _, r, _ in rows):,}토큰")
    print(f"비용(추정): ${sum(r['usd'] for _, r, _ in rows):.3f}")

    lines = [f"# 다시 볼 문장 ({run})\n", "오탐으로 분류된 것 중에는 실제 공시의 오류가 있을 수 있으니 직접 확인할 것.\n"]
    order = {"오탐": 0, "놓침": 1, "다른 곳을 지목": 2, "일부 확인": 3, "확인불가": 4, "미제출": 5}
    for x, r, g in sorted((t for t in rows if t[2] in order and not (t[0]["label"] == "clean" and t[2] == "확인불가")), key=lambda t: order[t[2]]):
        s = r.get("submission") or {}
        lines.append(f"## {x['id']} {g} ({x['company']}, {x['kind']})\n\n- 문장: {x['sentence']}\n"
                     + (f"- 넣은 오류: {x.get('was') or '(원문의 오기)'} → {x['target']}\n" if x["label"] != "clean" else "")
                     + (f"- 다시 확인하기 전: {r['first']['verdict']}, {r['first'].get('wrong_text') or '-'} → {r['first'].get('should_be') or '-'}\n" if r.get("first") else "")
                     + (f"- 근거가 없거나 자릿수가 달라 확인불가로 바꿈. 원래 판정: {r['blocked']['verdict']}\n" if r.get("blocked") else "")
                     + f"- 모델이 지목: {s.get('wrong_text') or '-'} → {s.get('should_be') or '-'}\n- 근거: {s.get('evidence')}\n"
                     + (f"- 확인하지 못한 숫자: {s['unchecked']}\n" if s.get("unchecked") else "")
                     + "- 조회: " + (" / ".join(f"{c['tool']}({', '.join(map(str, c['input'].values()))})" for c in r["calls"]) or "없음") + "\n")
    (RUNS / run / "review.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"다시 볼 문장: runs/{run}/review.md")

    runs = sorted(p.name for p in RUNS.iterdir() if p.is_dir() and rows_of(p.name))
    if len(runs) > 1:
        print("\n비교 (넣은 오류 잡음 / 원문 일치 / 원문 일부 확인 / 오탐 / 실제 오기 잡음 / 비용)")
        for n in runs:
            rs = rows_of(n)
            kinds = [(n, rs)] + ([(f"{n} 다시 확인 전", before_recheck(rs))] if any(r.get("first") for _, r, _ in rs) else [])
            for name, rs in kinds:
                e, c, r = (count(rs, x) for x in ("error", "clean", "real"))
                print(f"  {name}: {e['잡음']}/{sum(e.values())} / {c['일치']}/{sum(c.values())} / {c['일부 확인']} / {c['오탐']}/{sum(c.values())}"
                      f" / {r['잡음']}/{sum(r.values())} / ${sum(x['usd'] for _, x, _ in rs):.3f}"
                      + (f"  ({len(rs)}문장만 실행)" if len(rs) < len(read()) else ""))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(prog="python -m eval.grade")
    ap.add_argument("run", help="runs 아래 결과 폴더 이름")
    report(ap.parse_args().run)
