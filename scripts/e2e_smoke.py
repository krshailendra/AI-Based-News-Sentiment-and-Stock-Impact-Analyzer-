"""Browser smoke test: clicks through the dashboard like a user (stock chart ranges, then navigation
between pages) over the Chrome DevTools protocol and fails on a blank page or any uncaught JS error.

    python scripts/e2e_smoke.py [BASE_URL] [--chrome PATH]

BASE_URL defaults to http://localhost:5173 (docker compose or `npm run dev`). Needs Google Chrome and the
`websockets` package (installed with the backend requirements). Exit code 0 = pass."""
# ruff: noqa: ASYNC210, ASYNC220, ASYNC251  (a test driver: blocking start-up calls are intended)
import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

import websockets

ap = argparse.ArgumentParser()
ap.add_argument("base", nargs="?", default="http://localhost:5173")
ap.add_argument("--chrome", default=os.environ.get("CHROME_PATH") or shutil.which("chrome") or shutil.which("google-chrome")
                or r"C:\Program Files\Google\Chrome\Application\chrome.exe")
ARGS = ap.parse_args()
CHROME = ARGS.chrome
PORT = 9612
BASE = ARGS.base.rstrip("/")
PROFILE = tempfile.mkdtemp(prefix="nia-e2e-")


async def main() -> int:
    proc = subprocess.Popen([CHROME, "--headless=new", "--disable-gpu", f"--remote-debugging-port={PORT}",
                             "--window-size=1440,1000", "--user-data-dir=" + PROFILE, "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json"))
                break
            except OSError:
                time.sleep(0.2)
        page = next(t for t in tabs if t["type"] == "page")
        async with websockets.connect(page["webSocketDebuggerUrl"], max_size=50_000_000) as ws:
            msg_id = 0
            errors: list[str] = []

            async def send(method, params=None):
                nonlocal msg_id
                msg_id += 1
                my = msg_id
                await ws.send(json.dumps({"id": my, "method": method, "params": params or {}}))
                while True:
                    m = json.loads(await ws.recv())
                    if m.get("method") == "Runtime.exceptionThrown":
                        d = m["params"]["exceptionDetails"]
                        errors.append((d.get("exception", {}) or {}).get("description", d.get("text", ""))[:200])
                    if m.get("id") == my:
                        return m.get("result", {})

            async def wait(sec):
                end = time.time() + sec
                while time.time() < end:
                    try:
                        m = json.loads(await asyncio.wait_for(ws.recv(), timeout=0.3))
                        if m.get("method") == "Runtime.exceptionThrown":
                            d = m["params"]["exceptionDetails"]
                            errors.append((d.get("exception", {}) or {}).get("description", d.get("text", ""))[:200])
                    except TimeoutError:
                        pass

            async def js(expr):
                r = await send("Runtime.evaluate", {"expression": expr, "returnByValue": True})
                return r.get("result", {}).get("value")

            async def state(step):
                n = await js("document.getElementById('root') ? document.getElementById('root').innerText.length : -1")
                canv = await js("document.querySelectorAll('canvas').length")
                h1 = await js("(document.querySelector('h1')||{}).innerText || ''")
                print(f"{step:38s} root_text={n:6} canvases={canv:2} h1={h1[:40]!r} errors={len(errors)}")
                return n

            async def click_text(tag, text):
                return await js(f"(() => {{ const el=[...document.querySelectorAll('{tag}')].find(e=>e.textContent.trim()==={json.dumps(text)}); if(!el) return false; el.click(); return true; }})()")

            await send("Runtime.enable")
            await send("Page.enable")
            await send("Page.navigate", {"url": f"{BASE}/stocks/ICICIBANK"})
            await wait(7)
            await state("open /stocks/ICICIBANK")
            for label in ["6M", "All", "3Y", "1Y"]:
                ok = await click_text("button", label)
                await wait(4)
                await state(f"click {label} (found={ok})")
            ok = await click_text("a", "News Pulse")
            await wait(6)
            await state(f"nav News Pulse (found={ok})")
            ok = await js("(() => { const a=[...document.querySelectorAll('a[href^=\"/stocks/\"]')][0]; if(!a) return false; a.click(); return a.getAttribute('href'); })()")
            await wait(6)
            await state(f"open stock chip {ok}")
            ok = await click_text("a", "Alerts")
            await wait(5)
            await state(f"nav Alerts (found={ok})")
            await js("history.back()")
            await wait(5)
            await state("browser back")
            ok = await click_text("a", "Event studies")
            await wait(5)
            await state(f"nav Event studies (found={ok})")
            # a dotted-underlined term opens its glossary entry
            ok = await js("(() => { const a=document.querySelector('a[href^=\"/glossary#\"]'); if(!a) return false; a.click(); return a.getAttribute('href'); })()")
            await wait(4)
            await state(f"click term {ok}")
            if not ok or not await js("location.pathname === '/glossary' && !!document.getElementById(location.hash.slice(1))"):
                errors.append(f"term link did not land on its glossary entry ({ok})")
            # search: newest first by default
            await send("Page.navigate", {"url": f"{BASE}/search?q=credit%20rating&mode=keyword"})
            await wait(6)
            await state("search 'credit rating' (keyword)")
            dates = await js("[...document.querySelectorAll('ul li time, li time')].map(t => t.getAttribute('datetime')).filter(Boolean)")
            print("   result dates:", (dates or [])[:5])
            if dates and dates != sorted(dates, reverse=True):
                errors.append("search results are not newest first")
            blank = await js("(document.getElementById('root')||{innerText:''}).innerText.length") or 0
            print("uncaught exceptions:", len(errors), "| final page text length:", blank)
            for e in errors[:5]:
                print("  ", e.replace("\n", " ")[:200])
            print("PASS" if not errors and blank > 200 else "FAIL")
            return 1 if errors or blank <= 200 else 0
    finally:
        proc.terminate()


sys.exit(asyncio.run(main()))
