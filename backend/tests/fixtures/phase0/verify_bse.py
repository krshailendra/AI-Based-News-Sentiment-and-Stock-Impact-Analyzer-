"""Phase 0 BSE verification via a real browser (Playwright + Chromium).

BSE's api.bseindia.com sits behind Akamai Bot Manager, which only grants the
`_abck` sensor cookie after a real browser runs its JavaScript. This drives a
genuine headless Chromium so the cookie is earned the normal way (no forging),
confirming that a Phase-6 Playwright fetcher is viable. Polite: one page load,
one API call.

Run:  python -I backend/tests/fixtures/phase0/verify_bse.py
"""
import datetime as dt
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

FIX = Path(__file__).resolve().parent
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")


def main() -> int:
    today = dt.date.today()
    frm = today - dt.timedelta(days=2)
    api = ("https://api.bseindia.com/BseIndiaAPI/api/AnnGetData/w?"
           f"pageno=1&strCat=-1&strPrevDate={frm:%Y%m%d}&strScrip=&strSearch=P"
           f"&strToDate={today:%Y%m%d}&strType=C")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(user_agent=UA, locale="en-IN")
        page = ctx.new_page()
        page.goto("https://www.bseindia.com/corporates/ann.html",
                  wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(4000)  # let the Akamai sensor run
        cookies = {c["name"] for c in ctx.cookies()}
        print("cookies after JS:", sorted(cookies))
        print("has _abck:", "_abck" in cookies)

        res = page.evaluate(
            """async (url) => {
                const r = await fetch(url, {headers: {'Accept': 'application/json'}});
                const t = await r.text();
                return {status: r.status, len: t.length, body: t.slice(0, 600)};
            }""",
            api,
        )
        browser.close()

    print("BSE API via browser:", res["status"], "len", res["len"])
    if res["status"] == 200 and res["len"] > 2:
        try:
            parsed = json.loads(res["body"]) if res["body"].strip().startswith("{") else None
        except Exception:
            parsed = None
        (FIX / "bse_announcements.json").write_text(res["body"], encoding="utf-8")
        head = res["body"][:300].replace("\n", " ")
        print("OK saved sample. head:", head)
        if parsed and isinstance(parsed, dict):
            print("top keys:", list(parsed.keys())[:15])
        return 0
    print("FAILED. body head:", res["body"][:300])
    return 1


if __name__ == "__main__":
    sys.exit(main())
