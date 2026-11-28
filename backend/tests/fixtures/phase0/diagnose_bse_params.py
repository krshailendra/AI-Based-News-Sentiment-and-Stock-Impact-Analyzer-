"""Find the announcement query BSE's own page sends (empty `{}` means the
request was accepted but the parameters matched nothing). Plain headers,
2.5 s between requests."""
import datetime as dt
import json
import time

import httpx

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
H = {"User-Agent": UA, "Accept": "application/json, text/plain, */*", "Accept-Language": "en-US,en;q=0.9",
     "Accept-Encoding": "gzip, deflate", "Origin": "https://www.bseindia.com",
     "Referer": "https://www.bseindia.com/corporates/ann.html"}
day = dt.date(2026, 11, 26)
base = "https://api.bseindia.com/BseIndiaAPI/api"
variants = {
    "subcat_ann_referer": f"{base}/AnnSubCategoryGetData/w?pageno=1&strCat=-1&strPrevDate={day:%Y%m%d}&strScrip="
                          f"&strSearch=P&strToDate={day:%Y%m%d}&strType=C&subcategory=-1",
    "subcat_no_subcategory": f"{base}/AnnSubCategoryGetData/w?pageno=1&strCat=-1&strPrevDate={day:%Y%m%d}&strScrip="
                             f"&strSearch=P&strToDate={day:%Y%m%d}&strType=C",
    "anngetdata": f"{base}/AnnGetData/w?pageno=1&strCat=-1&strPrevDate={day:%Y%m%d}&strScrip=&strSearch=P"
                  f"&strToDate={day:%Y%m%d}&strType=C",
}
with httpx.Client(headers=H, timeout=30, follow_redirects=True) as c:
    # cookie warm-up exactly as a browser session would do it
    for page in ("https://www.bseindia.com/", "https://www.bseindia.com/corporates/ann.html"):
        r = c.get(page, headers={"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"})
        print(f"warm {page}: HTTP {r.status_code} cookies={sorted(c.cookies.keys())}")
        time.sleep(2.5)
    for name, url in variants.items():
        r = c.get(url)
        body = r.content
        info = ""
        try:
            j = r.json()
            if isinstance(j, dict):
                info = f"keys={list(j)[:6]}"
                table = j.get("Table") or []
                if table:
                    info += f" rows={len(table)} row_keys={list(table[0])[:14]}"
                    info += f" total={(j.get('Table1') or [{}])[0]}"
        except json.JSONDecodeError:
            info = repr(body[:120])
        print(f"{name}: HTTP {r.status_code} {len(body)}B {info}")
        time.sleep(2.5)
