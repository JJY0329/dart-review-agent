"""재무제표와 사업보고서 원문을 OpenDART에서 받아 data/에 저장한다.

python -m tieout.fetch 삼성SDI 이마트    # companies.csv에 있는 회사명

중간에 끊겨도 다시 실행하면 이어서 받는다. 응답은 고치지 않고 그대로 저장한다.
요청 주소에 인증키가 들어가므로 예외 내용은 출력하지 않는다.
"""
import gzip
import io
import json
import os
import re
import sys
import time
import zipfile

import requests
from dotenv import load_dotenv

from tieout.dart import DOCS, FS, RAW, REPORTS, YEARS, companies, load, raw_path
from tieout.sentences import rcept_no

STOP = {"010", "011", "012", "020", "901"}  # 인증키 문제나 일일 한도 초과: 계속해도 소용없음


class Failed(Exception):
    """받지 못했다. 글에 인증키가 들어 있지 않아 그대로 보여 줘도 된다."""


def api(path):
    """(주소, 인증키)"""
    load_dotenv()
    key = os.environ.get("DART_API_KEY", "").strip()
    if not key:
        raise Failed(".env에 DART_API_KEY가 없습니다.")
    return os.environ.get("DART_BASE_URL", "https://opendart.fss.or.kr/api") + path, key


def request(session, url, params):
    for wait in (1, 3, 10):
        try:
            r = session.get(url, params=params, timeout=30)
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as e:
            err = type(e).__name__
            time.sleep(wait)
    return {"status": "network", "message": err}


def financials(names):
    """재무제표 API 응답을 연도, 보고서, 연결/별도마다 한 파일로 저장한다. 모두 받았으면 True."""
    url, key = api("/fnlttSinglAcntAll.json")
    RAW.mkdir(parents=True, exist_ok=True)
    jobs = [(c, y, r, f) for c in names for y in YEARS for r in REPORTS for f in FS]
    session, failed, streak = requests.Session(), [], 0
    for c, y, r, f in jobs:
        code = companies()[c]["corp_code"]
        path = raw_path(code, y, r, f)
        if path.exists():
            continue
        d = request(session, url, {"crtfc_key": key, "corp_code": code, "bsns_year": y, "reprt_code": r, "fs_div": f})
        if d.get("status") in STOP:
            raise Failed(f"중단: {d['status']} {d.get('message')} (지금까지 받은 것은 저장돼 있음)")
        if d.get("status") not in ("000", "013"):  # 013 = 조회된 데이터 없음. 이것도 결과로 저장한다.
            failed.append((c, y, REPORTS[r], FS[f], d.get("status")))
            streak += 1
            if streak >= 3:
                raise Failed("연속으로 실패해 멈췄습니다. 인터넷 연결을 확인하고 다시 실행하세요. (받은 것은 저장돼 있음)")
            continue
        streak = 0
        tmp = path.with_suffix(".tmp")
        with gzip.open(tmp, "wt", encoding="utf-8") as g:
            json.dump(d, g, ensure_ascii=False)
        tmp.replace(path)
        load.cache_clear()  # 없다고 기억해 둔 것을 지운다
        time.sleep(0.15)
    print(f"재무제표 {len(jobs) - len(failed)}/{len(jobs)}")
    if failed:
        print("받지 못한 것 (다시 실행하면 재시도):", *failed, sep="\n  ")
    return not failed


def download(numbers):
    """접수번호의 원문 ZIP을 받는다. numbers = {회사: 접수번호}"""
    url, key = api("/document.xml")
    DOCS.mkdir(parents=True, exist_ok=True)
    for c, number in numbers.items():
        path = DOCS / f"{number}.zip"
        if not path.exists():
            try:
                r = requests.get(url, params={"crtfc_key": key, "rcept_no": number}, timeout=120)
            except requests.RequestException as e:
                raise Failed(f"{c}: 연결 실패 ({type(e).__name__}). 다시 실행하세요.") from None
            if not zipfile.is_zipfile(io.BytesIO(r.content)):  # 오류면 ZIP 대신 짧은 XML이 온다
                msg = re.findall(r"<(?:status|message)>(.*?)</", r.content.decode("utf-8", "replace"))
                raise Failed(f"{c}: 원문을 받지 못함 {' '.join(msg) or r.status_code}")
            path.write_bytes(r.content)
        print(f"{c}  {path.name}  {path.stat().st_size / 1e6:.1f}MB")


def main():
    names = sys.argv[1:]
    unknown = [n for n in names if n not in companies()]
    if not names or unknown:
        sys.exit(f"companies.csv에 있는 회사명을 넣으세요. {'없는 이름: ' + ', '.join(unknown) if unknown else '예: python -m tieout.fetch 삼성SDI'}")
    try:
        if financials(names):
            download({c: rcept_no(c) for c in names})
    except Failed as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
