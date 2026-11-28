"""Records a captioned walkthrough of the watchlist feature as a real user would use it, in headless
Chrome (DevTools screencast), and assembles it into an MP4 with ffmpeg.

    python scripts/record_watchlist_demo.py [BASE_URL] [--out docs/media/watchlists_demo.mp4]

Steps: open Watchlists -> create "My financials" -> add CRISIL and IFCI (30 days of their alerts are
back-filled) -> Alerts filtered to CRISIL -> open one alert -> delete the test watchlist again.
Needs Google Chrome, ffmpeg on PATH and the `websockets` package.
"""
# ruff: noqa: ASYNC210, ASYNC220, ASYNC221, ASYNC251  (a recording driver: blocking start-up calls are intended)
import argparse
import asyncio
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import websockets

ap = argparse.ArgumentParser()
ap.add_argument("base", nargs="?", default="http://localhost:5173")
ap.add_argument("--out", default=str(Path(__file__).resolve().parents[1] / "docs" / "media" / "watchlists_demo.mp4"))
ap.add_argument("--chrome", default=os.environ.get("CHROME_PATH") or shutil.which("chrome")
                or r"C:\Program Files\Google\Chrome\Application\chrome.exe")
ARGS = ap.parse_args()
BASE = ARGS.base.rstrip("/")
PORT = 9614
SYMBOLS = ("CRISIL", "IFCI")  # not on the demo watchlists, so the 30-day back-fill visibly adds alerts
W, H = 1440, 900

CAPTION_JS = """(text => {
  let el = document.getElementById('demo-caption');
  if (!el) { el = document.createElement('div'); el.id = 'demo-caption';
    Object.assign(el.style, {position:'fixed', left:'50%', bottom:'28px', transform:'translateX(-50%)', zIndex:99999,
      background:'rgba(27,94,43,0.94)', color:'#fff', padding:'14px 22px', borderRadius:'10px', font:'500 19px Jost, sans-serif',
      boxShadow:'0 6px 24px rgba(0,0,0,.25)', maxWidth:'1100px', textAlign:'center', lineHeight:'1.35'});
    document.body.appendChild(el); }
  el.textContent = text; })"""


async def main() -> int:
    frames_dir = Path(tempfile.mkdtemp(prefix="wl-frames-"))
    profile = tempfile.mkdtemp(prefix="wl-chrome-")
    proc = subprocess.Popen([ARGS.chrome, "--headless=new", "--disable-gpu", f"--remote-debugging-port={PORT}",
                             f"--window-size={W},{H}", f"--user-data-dir={profile}", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    frames: list[tuple[float, Path]] = []
    try:
        for _ in range(50):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json"))
                break
            except OSError:
                time.sleep(0.2)
        page = next(t for t in tabs if t["type"] == "page")
        async with websockets.connect(page["webSocketDebuggerUrl"], max_size=100_000_000) as ws:
            st = {"id": 0}

            async def handle(m):
                if m.get("method") == "Page.screencastFrame":
                    p = m["params"]
                    f = frames_dir / f"{len(frames):05d}.jpg"
                    f.write_bytes(base64.b64decode(p["data"]))
                    frames.append((time.time(), f))
                    await ws.send(json.dumps({"id": 0, "method": "Page.screencastFrameAck",
                                              "params": {"sessionId": p["sessionId"]}}))

            async def send(method, params=None):
                st["id"] += 1
                my = st["id"]
                await ws.send(json.dumps({"id": my, "method": method, "params": params or {}}))
                while True:
                    m = json.loads(await ws.recv())
                    await handle(m)
                    if m.get("id") == my:
                        return m.get("result", {})

            async def pump(sec):
                end = time.time() + sec
                while time.time() < end:
                    try:
                        await handle(json.loads(await asyncio.wait_for(ws.recv(), timeout=0.2)))
                    except TimeoutError:
                        pass

            async def js(expr):
                return (await send("Runtime.evaluate", {"expression": expr, "returnByValue": True,
                                                        "awaitPromise": True})).get("result", {}).get("value")

            async def caption(text, hold=3.0):
                await js(f"({CAPTION_JS})({json.dumps(text)})")
                await pump(hold)

            async def type_into(selector, text, within=None):
                root = within or "document"
                await js(f"({root}).querySelector({json.dumps(selector)}).focus()")
                for ch in text:
                    await send("Input.dispatchKeyEvent", {"type": "char", "text": ch})
                    await pump(0.08)

            async def wait_for(expr, timeout=20.0):
                end = time.time() + timeout
                while time.time() < end:
                    if await js(expr):
                        return True
                    await pump(0.3)
                raise RuntimeError(f"timed out waiting for: {expr[:80]}")

            async def goto(path, wait=4.0):
                await send("Page.navigate", {"url": BASE + path})
                await pump(wait)

            await send("Page.enable")
            await send("Runtime.enable")
            await send("Emulation.setDeviceMetricsOverride", {"width": W, "height": H, "deviceScaleFactor": 1,
                                                              "mobile": False})
            await send("Page.startScreencast", {"format": "jpeg", "quality": 80, "maxWidth": W, "maxHeight": H})

            await goto("/watchlists", 5)
            await caption("Watchlists decide which alerts you get: follow stocks or whole sectors, "
                          "and set how central and how well-evidenced a story must be.", 5)
            await caption("Step 1 - create a watchlist called “My financials”.", 2)
            await type_into("input[placeholder='Banks I hold']", "My financials")
            await pump(0.8)
            await js("[...document.querySelectorAll('button')].find(b=>b.textContent.trim()==='Create watchlist').click()")
            card = ("[...document.querySelectorAll('section.panel')].find(s=>s.querySelector('h2')"
                    "&&s.querySelector('h2').textContent.trim()==='My financials')")
            await wait_for(f"!!({card})")
            await js(f"({card}).scrollIntoView({{block:'center', behavior:'smooth'}})")
            await caption("It appears with its thresholds: min relevance 0.50, min confidence 0.30, "
                          "sector-exposure alerts off.", 3.5)
            for sym in SYMBOLS:
                await caption(f"Step 2 - add {sym}. Its alerts from the last 30 days are back-filled at once.", 1.8)
                await type_into("input[placeholder='RELIANCE']", sym, within=card)
                await pump(0.6)
                await js(f"[...({card}).querySelectorAll('button')].find(b=>b.textContent.trim()==='Add').click()")
                await wait_for(f"({card}).textContent.includes({json.dumps(sym)})")
                await pump(1.5)
            await caption("Both stocks are on the list. The alert engine is back-filling their recent stories…", 8)

            await goto("/alerts", 4)
            await caption("Step 3 - the Alerts page shows only what your watchlists asked for.", 3.5)
            await type_into("input[placeholder='HDFCBANK']", SYMBOLS[0])
            await wait_for('document.querySelectorAll(\'table a[href^="/alerts/"]\').length > 0', 60)
            await caption(f"Filtered to {SYMBOLS[0]}: alerts that did not exist a minute ago, each with relevance, "
                          "confidence, news tone and a direction signal (or “no edge”).", 6)
            opened = await js("(() => { const a=[...document.querySelectorAll('table a[href^=\"/alerts/\"]')][0]; "
                              "if(!a) return false; a.click(); return true; })()")
            await pump(4)
            if opened:
                await caption("Step 4 - an alert explains why: similar past stories, the confidence parts, "
                              "and the documents of the story.", 6)
                await js("window.scrollTo({top: 700, behavior: 'smooth'})")
                await pump(3)
            await goto("/watchlists", 4)
            await wait_for(f"!!({card})")
            await js(f"({card}).scrollIntoView({{block:'center', behavior:'smooth'}})")
            await caption("Step 5 - registered a webhook? The same alerts are POSTed to your system, signed with "
                          "HMAC-SHA256. Cleaning up: delete the demo list.", 4)
            await js(f"[...({card}).querySelectorAll('button')].find(b=>b.textContent.trim()==='Delete watchlist').click()")
            await pump(1.2)
            await js(f"[...({card}).querySelectorAll('button')].find(b=>b.textContent.trim()==='Delete').click()")
            await wait_for(f"!({card})")
            await pump(1.5)
            await caption("Done. Watchlists = your personal filter on the news-impact engine.", 3)
            await send("Page.stopScreencast")
    finally:
        proc.terminate()

    if len(frames) < 2:
        print("no frames captured", file=sys.stderr)
        return 1
    concat = frames_dir / "frames.txt"
    lines = []
    for (t, f), (t2, _) in zip(frames, frames[1:] + [(frames[-1][0] + 1.0, None)], strict=True):
        lines += [f"file '{f.as_posix()}'", f"duration {max(0.04, t2 - t):.3f}"]
    lines.append(f"file '{frames[-1][1].as_posix()}'")
    concat.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = Path(ARGS.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(concat),
                    "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2,fps=25", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart", str(out)], check=True)
    print(f"{len(frames)} frames, {frames[-1][0] - frames[0][0]:.0f} s -> {out} ({out.stat().st_size // 1024} KB)")
    shutil.rmtree(frames_dir, ignore_errors=True)
    return 0


sys.exit(asyncio.run(main()))
