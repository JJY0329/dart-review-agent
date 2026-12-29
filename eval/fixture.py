"""테스트에 쓰는 작은 mock 재무제표와 원문. 보고서를 받아 두지 않아도 테스트가 돌고, 받아 둔 것이 있어도 쓰지 않는다.

python -m eval.fixture    # 이 자료를 물린 조회 서버. 테스트가 따로 띄워 본다
"""
import gzip
import json
import tempfile
import zipfile
from pathlib import Path

import tieout.dart as dart
import tieout.sentences as sentences

RCEPT = "20250101000001"
ACCOUNTS = [("BS", "자산총계", 40597344536357, 34038860192967), ("BS", "매입채무및기타채무", 3402471287258, 4538845024180),
            ("IS", "매출액", 16592249000000, 21436800000000), ("CF", "영업활동현금흐름", -137600000000, 2103500000000)]
XML = """<?xml version="1.0" encoding="utf-8"?><DOCUMENT><BODY>
<TITLE>IV. 이사의 경영진단 및 분석의견</TITLE>
<P>매입채무 감소의 영향으로 유동부채가 줄었습니다. 영업이익은 2,177억원입니다.</P>
<P>(단위 : 백만원)</P>
<TABLE><TBODY><TR><TD>구분</TD><TD>당기</TD><TD>전기</TD></TR><TR><TD>영업이익</TD><TD>217,676</TD><TD>1,342,418</TD></TR>
<TR><TD>매입채무 감소</TD><TD>1,136,374</TD><TD>253,091</TD></TR></TBODY></TABLE>
</BODY></DOCUMENT>"""
FOLDER = tempfile.TemporaryDirectory(prefix="tieout-")  # 프로그램이 끝나면 지워진다


def use():
    """이 프로그램이 읽는 자료를 mock 데이터로 바꾼다."""
    raw, docs = Path(FOLDER.name) / "raw", Path(FOLDER.name) / "docs"
    raw.mkdir(), docs.mkdir()
    rows = [{"rcept_no": RCEPT, "sj_div": sj, "account_id": name, "account_nm": name, "thstrm_amount": str(now), "frmtrm_amount": str(before), "bfefrmtrm_amount": ""}
            for sj, name, now, before in ACCOUNTS]
    dart.RAW, dart.DOCS, sentences.DOCS = raw, docs, docs
    dart.load.cache_clear()
    for company in ("삼성SDI", "이마트"):
        for fs in dart.FS:
            with gzip.open(dart.raw_path(dart.companies()[company]["corp_code"], dart.YEAR, dart.REPORT, fs), "wt", encoding="utf-8") as f:
                json.dump({"status": "000", "list": rows}, f, ensure_ascii=False)
    with zipfile.ZipFile(docs / f"{RCEPT}.zip", "w") as z:
        z.writestr(f"{RCEPT}.xml", XML)


if __name__ == "__main__":
    from tieout.server import serve
    use()
    serve().run()
