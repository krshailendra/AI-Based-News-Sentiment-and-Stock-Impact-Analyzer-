"""BSE access diagnosis: which BSE resources answer a polite client, and which
refuse it? Plain browser-like headers only: no fingerprint spoofing, no cookie
forging, no bot-detection evasion (guideline 16). One request per resource.

Run from the repo root: .venv/Scripts/python backend/tests/fixtures/phase0/diagnose_bse.py
"""
import datetime as dt
import re
import time
from pathlib import Path

import httpx

OUT = Path(__file__).resolve().parent
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
H = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9", "Accept-Encoding": "gzip, deflate"}


def last_weekday(d: dt.date) -> dt.date:
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d


day = last_weekday(dt.date.today() - dt.timedelta(days=1))
frm = day - dt.timedelta(days=2)
CHECKS = {
    "site_home": "https://www.bseindia.com/",
    "static_bhavcopy_udiff": f"https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_{day:%Y%m%d}_F_0000.CSV",
    "api_announcements": ("https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w?pageno=1&strCat=-1"
                          f"&strPrevDate={frm:%Y%m%d}&strScrip=&strSearch=P&strToDate={day:%Y%m%d}&strType=C&subcategory=-1"),
}

with httpx.Client(headers=H, timeout=30, follow_redirects=True) as c:
    for name, url in CHECKS.items():
        extra = {"Referer": "https://www.bseindia.com/", "Origin": "https://www.bseindia.com"} if "api." in url else {
            "Referer": "https://www.bseindia.com/"}
        try:
            r = c.get(url, headers=extra)
            head = re.sub(r"\s+", " ", r.content[:140].decode("utf-8", "replace"))
            server = r.headers.get("server", "")
            print(f"{name}: HTTP {r.status_code}, {len(r.content)} bytes, server={server!r}")
            print(f"    head: {head}")
            if name == "static_bhavcopy_udiff" and r.status_code == 200 and b"," in r.content[:300]:
                (OUT / f"bse_bhavcopy_{day:%Y%m%d}.csv").write_bytes(r.content)
                print(f"    saved sample bse_bhavcopy_{day:%Y%m%d}.csv")
        except httpx.HTTPError as exc:
            print(f"{name}: {type(exc).__name__}: {exc}")
        time.sleep(2)
