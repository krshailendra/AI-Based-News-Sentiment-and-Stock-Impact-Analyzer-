"""Records the narrated product walkthrough (docs/media/demo.mp4): headless Chrome driven over the DevTools
protocol like a user (a visible cursor moves to each control before clicking), one scene per narration
paragraph in scripts/demo_script.json, each scene as long as its voice-over.

    python scripts/record_demo.py [BASE_URL] --api http://localhost:8000 --voice-dir VOICE_WAVS
        [--piper-python PATH --voice MODEL.onnx]       # generate missing WAVs with Piper (offline TTS)

Needs Google Chrome, ffmpeg on PATH (or --ffmpeg) and the `websockets` package. The narration WAVs are
<scene id>.wav in --voice-dir (mono 16-bit, any rate). Run it against the full version (docker compose).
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
import wave
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parents[1]
ap = argparse.ArgumentParser()
ap.add_argument("base", nargs="?", default="http://localhost:5173")
ap.add_argument("--api", default="http://localhost:8000")
ap.add_argument("--out", default=str(ROOT / "docs" / "media" / "demo.mp4"))
ap.add_argument("--voice-dir", required=True)
ap.add_argument("--piper-python", default=None, help="python with piper-tts installed, to generate missing WAVs")
ap.add_argument("--voice", default=None, help="Piper voice model (.onnx)")
ap.add_argument("--ffmpeg", default=shutil.which("ffmpeg") or "ffmpeg")
ap.add_argument("--chrome", default=os.environ.get("CHROME_PATH") or shutil.which("chrome")
                or r"C:\Program Files\Google\Chrome\Application\chrome.exe")
ap.add_argument("--only", default=None, help="comma-separated scene ids (for testing)")
ARGS = ap.parse_args()
BASE = ARGS.base.rstrip("/")
PORT = 9617
W, H = 1440, 900
SCRIPT = json.loads((ROOT / "scripts" / "demo_script.json").read_text(encoding="utf-8"))
SCENES = {s["id"]: s["say"] for s in SCRIPT["scenes"]}
VOICE = Path(ARGS.voice_dir)

CURSOR_JS = """(() => { if (document.getElementById('demo-cursor')) return;
  const c = document.createElement('div'); c.id = 'demo-cursor';
  Object.assign(c.style, {position:'fixed', left:'720px', top:'450px', width:'22px', height:'22px', zIndex:2147483647,
    pointerEvents:'none', transition:'left .7s ease, top .7s ease', marginLeft:'-3px', marginTop:'-2px'});
  c.innerHTML = '<svg width="22" height="22" viewBox="0 0 22 22"><path d="M3 2 L3 18 L7.5 14 L10.5 20.5 L13 19.5 L10 13 L16 13 Z" fill="#111" stroke="#fff" stroke-width="1.4"/></svg>';
  document.body.appendChild(c);
  const pos = window.__demoCursor; if (pos) { c.style.transition = 'none'; c.style.left = pos[0] + 'px'; c.style.top = pos[1] + 'px';
    requestAnimationFrame(() => { c.style.transition = 'left .7s ease, top .7s ease'; }); }
})()"""


def voice_wav(scene_id: str) -> Path:
    f = VOICE / f"{scene_id}.wav"
    if not f.exists():
        if not (ARGS.piper_python and ARGS.voice):
            sys.exit(f"missing {f}: pass --piper-python and --voice to generate it")
        VOICE.mkdir(parents=True, exist_ok=True)
        subprocess.run([ARGS.piper_python, "-m", "piper", "-m", ARGS.voice, "--length-scale", "1.05",
                        "--sentence-silence", "0.25", "-f", str(f)], input=SCENES[scene_id].encode("utf-8"), check=True)
    return f


def wav_seconds(f: Path) -> float:
    with wave.open(str(f)) as w:
        return w.getnframes() / w.getframerate()


async def main() -> int:
    frames_dir = Path(tempfile.mkdtemp(prefix="demo-frames-"))
    proc = subprocess.Popen([ARGS.chrome, "--headless=new", "--disable-gpu", f"--remote-debugging-port={PORT}",
                             f"--window-size={W},{H}", f"--user-data-dir={tempfile.mkdtemp(prefix='demo-chrome-')}",
                             "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    frames: list[tuple[float, Path]] = []
    starts: list[tuple[str, float]] = []
    errors: list[str] = []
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
                elif m.get("method") == "Runtime.exceptionThrown":
                    d = m["params"]["exceptionDetails"]
                    errors.append((d.get("exception", {}) or {}).get("description", d.get("text", ""))[:200])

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

            async def wait_for(expr, timeout=25.0):
                end = time.time() + timeout
                while time.time() < end:
                    if await js(expr):
                        return True
                    await pump(0.3)
                raise RuntimeError(f"timed out waiting for: {expr[:90]}")

            async def goto(url, ready="document.querySelector('h1')"):
                await send("Page.navigate", {"url": url})
                await wait_for(f"!!({ready})")
                await js(CURSOR_JS)
                await pump(0.8)

            async def point(el_expr, click=True):
                """Glide the cursor to the element's centre, then click it like a user."""
                ok = await js(f"""(() => {{ const el = {el_expr}; if (!el) return false;
                    el.scrollIntoView({{block:'center', behavior:'smooth'}}); return true; }})()""")
                if not ok:
                    raise RuntimeError(f"element not found: {el_expr[:90]}")
                await pump(0.7)
                await js(f"""(() => {{ const el = {el_expr}; const r = el.getBoundingClientRect();
                    const x = r.left + Math.min(r.width / 2, 60), y = r.top + r.height / 2;
                    const c = document.getElementById('demo-cursor'); c.style.left = x + 'px'; c.style.top = y + 'px';
                    window.__demoCursor = [x, y]; }})()""")
                await pump(0.9)
                if click:
                    await js(f"({el_expr}).click()")
                    await pump(0.6)

            async def type_into(el_expr, text):
                await point(el_expr, click=False)
                await js(f"({el_expr}).focus()")
                for ch in text:
                    await send("Input.dispatchKeyEvent", {"type": "char", "text": ch})
                    await pump(0.07)

            async def scroll(y):
                await js(f"window.scrollTo({{top: {y}, behavior: 'smooth'}})")
                await pump(1.2)

            def btn(text, scope="document"):
                return f"[...{scope}.querySelectorAll('button')].find(b => b.textContent.trim() === {json.dumps(text)})"

            async def scene(sid, actions):
                """Start the voice-over, run the actions while it plays, hold until it ends."""
                if ARGS.only and sid not in ARGS.only.split(","):
                    return
                dur = wav_seconds(voice_wav(sid))
                t0 = time.time()
                starts.append((sid, t0))
                await actions()
                left = t0 + dur + 0.6 - time.time()
                if left > 0:
                    await pump(left)
                print(f"scene {sid:11s} voice {dur:5.1f}s, ran {time.time() - t0:5.1f}s", flush=True)

            await send("Page.enable")
            await send("Runtime.enable")
            await send("Emulation.setDeviceMetricsOverride", {"width": W, "height": H, "deviceScaleFactor": 1, "mobile": False})
            async def remove_demo_lists():
                """Delete every watchlist named 'Demo list' (left by an interrupted earlier run, or this one)."""
                await goto(BASE + "/watchlists", "document.querySelector('h1')")
                await pump(1.5)
                card = ("[...document.querySelectorAll('section.panel')].find(s => s.querySelector('h2') && "
                        "s.querySelector('h2').textContent.trim() === 'Demo list')")
                for _ in range(5):
                    if not await js(f"!!({card})"):
                        return
                    await js(f"{btn('Delete watchlist', f'({card})')}.click()")
                    await pump(0.8)
                    await js(f"{btn('Delete', f'({card})')}.click()")
                    await pump(1.5)

            await remove_demo_lists()
            await goto(BASE + "/", "document.querySelector('article, h3')")
            await send("Page.startScreencast", {"format": "jpeg", "quality": 82, "maxWidth": W, "maxHeight": H})
            await pump(0.5)

            async def a_intro():
                await pump(6)
                await point("document.querySelector('a[href=\"/alerts\"].btn')", click=False)

            async def a_feed():
                await scroll(470)
                await pump(5)
                await point("[...document.querySelectorAll('a[href^=\"/stocks/\"].chip')][0]", click=False)
                await pump(7)
                await point(btn("Why it matters ▾"))
                await pump(2)

            async def a_sort():
                await scroll(0)
                await point(btn("Highest impact"))
                await pump(3)
                await point("[...document.querySelectorAll('aside button, section button')].find(b => /stories ·/.test(b.textContent))",
                            click=False)

            async def a_stock():
                await goto(BASE + "/stocks/ICICIBANK", "document.querySelector('canvas')")
                await pump(5)
                await point(btn("3Y"))
                await pump(4)
                await scroll(760)

            async def a_studies():
                await goto(BASE + "/studies", "document.querySelector('table')")
                await pump(8)
                await point(btn("Order win"))
                await pump(3)

            async def a_sue():
                await point(btn("Results"))
                await pump(1.5)
                await point(btn("Earnings surprise (SUE)"))
                await pump(2)
                await scroll(420)

            async def a_coverage():
                await scroll(0)
                await point(btn("Filings vs media"))
                await pump(2)
                await scroll(300)

            async def a_alerts():
                await goto(BASE + "/alerts", "document.querySelector('table a[href^=\"/alerts/\"]')")
                await pump(5)
                await point("document.querySelector('table tbody tr td:nth-child(5)')", click=False)
                await pump(5)
                no_edge = "[...document.querySelectorAll('table tbody tr td')].find(td => /no edge/.test(td.textContent))"
                if await js(f"!!({no_edge})"):
                    await point(no_edge, click=False)

            async def a_alert():
                await point("document.querySelector('table a[href^=\"/alerts/\"]')")
                await wait_for("location.pathname.startsWith('/alerts/') && !!document.querySelector('h1')")
                await js(CURSOR_JS)
                await pump(4)
                await scroll(250)

            async def a_watchlists():
                await goto(BASE + "/watchlists", "document.querySelector('input[placeholder=\"Banks I hold\"]')")
                await type_into("document.querySelector('input[placeholder=\"Banks I hold\"]')", "Demo list")
                await point(btn("Create watchlist"))
                card = ("[...document.querySelectorAll('section.panel')].find(s => s.querySelector('h2') && "
                        "s.querySelector('h2').textContent.trim() === 'Demo list')")
                await wait_for(f"!!({card})")
                await type_into(f"({card}).querySelector('input[placeholder=\"RELIANCE\"]')", "CRISIL")
                await point(btn("Add", f"({card})"))
                await wait_for(f"({card}).textContent.includes('CRISIL')")
                await pump(2)

            async def a_search():
                await goto(BASE + "/search", "document.querySelector('#q')")
                await type_into("document.querySelector('#q')", "credit rating downgrade")
                await wait_for("document.querySelectorAll('main li time').length > 0")
                await pump(5)
                await point(btn("Best match"))
                await pump(2)

            async def a_model():
                await goto(BASE + "/model", "document.querySelector('table')")
                await pump(8)
                await scroll(480)                  # the gold-set metrics; stays on the quality tables

            async def a_glossary():
                await goto(BASE + "/glossary", "document.querySelector('#gq')")
                await type_into("document.querySelector('#gq')", "abnormal")
                await pump(2)

            async def a_api():
                await goto(ARGS.api.rstrip("/") + "/docs", "document.querySelector('.swagger-ui .opblock')")
                await pump(5)
                await scroll(600)
                await pump(4)
                await goto(BASE + "/", "document.querySelector('article, h3')")

            for sid, act in [("intro", a_intro), ("feed", a_feed), ("sort", a_sort), ("stock", a_stock),
                             ("studies", a_studies), ("sue", a_sue), ("coverage", a_coverage), ("alerts", a_alerts),
                             ("alert", a_alert), ("watchlists", a_watchlists), ("search", a_search),
                             ("model", a_model), ("glossary", a_glossary), ("api", a_api)]:
                await scene(sid, act)
            await pump(1.0)
            await send("Page.stopScreencast")

            await remove_demo_lists()          # after recording, so it is not in the video
    finally:
        proc.terminate()

    if errors:
        print("browser errors during recording:", *errors[:5], sep="\n  ")
    if len(frames) < 2:
        print("no frames captured", file=sys.stderr)
        return 1
    # video: each frame shown until the next one
    concat = frames_dir / "frames.txt"
    lines = []
    # keep at most one frame per 1/25 s, each shown until the next kept one, so the video's length is exactly
    # the wall-clock time and stays in sync with the voice-over (clamping short gaps up would stretch it)
    kept = [frames[0]]
    for t, f in frames[1:]:
        if t - kept[-1][0] >= 0.04:
            kept.append((t, f))
    for (t, f), (t2, _) in zip(kept, kept[1:] + [(kept[-1][0] + 1.0, None)], strict=True):
        lines += [f"file '{f.as_posix()}'", f"duration {t2 - t:.3f}"]
    lines.append(f"file '{kept[-1][1].as_posix()}'")
    concat.write_text("\n".join(lines) + "\n", encoding="utf-8")
    # audio: each scene's voice-over placed at the moment its scene started
    t_video = frames[0][0]
    with wave.open(str(voice_wav(starts[0][0]))) as w0:
        rate, width, chans = w0.getframerate(), w0.getsampwidth(), w0.getnchannels()
    track = frames_dir / "narration.wav"
    with wave.open(str(track), "wb") as out:
        out.setnchannels(chans)
        out.setsampwidth(width)
        out.setframerate(rate)
        written = 0
        for sid, t0 in starts:
            at = max(int((t0 - t_video) * rate), written)
            out.writeframes(b"\x00" * (at - written) * width * chans)
            with wave.open(str(voice_wav(sid))) as w:
                data = w.readframes(w.getnframes())
            out.writeframes(data)
            written = at + len(data) // (width * chans)
    out_path = Path(ARGS.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([ARGS.ffmpeg, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(concat),
                    "-i", str(track), "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2,fps=25", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-crf", "26", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
                    str(out_path)], check=True)
    print(f"{len(frames)} frames, {frames[-1][0] - frames[0][0]:.0f} s -> {out_path} ({out_path.stat().st_size // 1024} KB)")
    shutil.rmtree(frames_dir, ignore_errors=True)
    return 0


sys.exit(asyncio.run(main()))
