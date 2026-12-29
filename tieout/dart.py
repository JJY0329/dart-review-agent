"""저장해 둔 OpenDART 응답을 읽는 공통 함수. 네트워크를 쓰지 않는다."""
import csv
import gzip
import json
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"  # 재무제표 API 응답
DOCS = ROOT / "data" / "docs"  # 보고서 원문 ZIP
YEAR, REPORT = "2024", "11011"  # 검토하는 보고서: 2024년 사업보고서
YEARS = ["2023", "2024", "2025"]
REPORTS = {"11013": "1분기보고서", "11012": "반기보고서", "11014": "3분기보고서", "11011": "사업보고서"}
FS = {"CFS": "연결", "OFS": "별도"}
STATEMENTS = {"BS": ("BS",), "IS": ("IS", "CIS"), "CF": ("CF",)}


@lru_cache
def companies():
    with open(ROOT / "companies.csv", encoding="utf-8") as f:
        return {r["name"]: r for r in csv.DictReader(f)}


def raw_path(corp_code, year, report, fs):
    return RAW / f"{corp_code}_{year}_{report}_{fs}.json.gz"


@lru_cache(maxsize=256)
def load(company, year, report, fs):
    """저장된 API 응답을 그대로 돌려준다. 수집하지 않은 조합이면 None."""
    p = raw_path(companies()[company]["corp_code"], year, report, fs)
    if not p.exists():
        return None
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return json.load(f)


def fetched(company):
    """재무제표와 보고서 원문을 받아 두었는가."""
    d = load(company, YEAR, REPORT, "CFS") or {}
    return bool(d.get("list")) and (DOCS / f"{d['list'][0]['rcept_no']}.zip").exists()


def num(s):
    s = str(s or "").replace(",", "").strip()
    if s in ("", "-"):
        return None
    try:
        return int(s)
    except ValueError:
        return float(s)
