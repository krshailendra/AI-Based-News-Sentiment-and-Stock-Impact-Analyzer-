"""Local gold-labelling tool (spec 8, guideline 15).

Run from the repo root:   .venv/Scripts/python labeling/server.py      (Windows)
                          .venv/bin/python labeling/server.py          (macOS/Linux)
then open http://127.0.0.1:8650
(8650 because Windows with WSL/Hyper-V reserves 8759-9555; override with LABELING_PORT)

Reads queues from data/gold/queue/<task>.jsonl (built by `pipeline.cli build-gold-queue`)
and appends human decisions to data/gold/<task>.jsonl. The latest decision per
item wins; Undo removes the last one. Nothing here touches the database.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import threading
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
GOLD = ROOT / "data" / "gold"
QUEUE = GOLD / "queue"
STATIC = Path(__file__).parent / "static"
LABELER = os.environ.get("LABELER", "user")
_lock = threading.Lock()

app = FastAPI(title="Gold labelling", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _queue(task: str) -> list[dict]:
    items = _read_jsonl(QUEUE / f"{task}.jsonl")
    if not items:
        raise HTTPException(404, f"No queue for task '{task}'. Build it with: python -m pipeline.cli build-gold-queue --task {task}")
    return items


def _decisions(task: str) -> dict[str, dict]:
    latest: dict[str, dict] = {}
    for d in _read_jsonl(GOLD / f"{task}.jsonl"):
        latest[d["item_id"]] = d
    return latest


def _progress(task: str, items: list[dict], decisions: dict[str, dict]) -> dict:
    labelled = [d for d in decisions.values() if not d.get("skipped")]
    with_pre = [d for d in labelled if d.get("prelabel")]
    accepted = sum(1 for d in with_pre if d.get("prelabel_accepted"))
    return {"task": task, "total": len(items), "labelled": len(labelled),
            "skipped": sum(1 for d in decisions.values() if d.get("skipped")),
            "remaining": len(items) - len(decisions),
            "prelabel_accepted": accepted, "prelabel_seen": len(with_pre)}


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/api/tasks")
def tasks() -> list[dict]:
    out = []
    for path in sorted(QUEUE.glob("*.jsonl")) if QUEUE.exists() else []:
        task = path.stem
        out.append(_progress(task, _read_jsonl(path), _decisions(task)))
    return out


@app.get("/api/next")
def next_item(task: str) -> dict:
    items = _queue(task)
    decisions = _decisions(task)
    pending = [i for i in items if i["item_id"] not in decisions]
    return {"item": pending[0] if pending else None, "progress": _progress(task, items, decisions)}


class Decision(BaseModel):
    task: str = Field(pattern=r"^[a-z_]+$")
    item_id: str = Field(min_length=1, max_length=200)
    label: str | None = Field(default=None, max_length=64)
    fields: dict | None = None
    skipped: bool = False


@app.post("/api/decision")
def decide(d: Decision) -> dict:
    items = {i["item_id"]: i for i in _queue(d.task)}
    item = items.get(d.item_id)
    if item is None:
        raise HTTPException(404, "Item is not in this queue.")
    if not d.skipped and d.label not in item.get("options", []):
        raise HTTPException(422, f"Label must be one of: {', '.join(item.get('options', []))}")
    record = {
        "item_id": d.item_id, "task": d.task, "split": item.get("split"), "text_hash": item.get("text_hash"),
        "label": None if d.skipped else d.label, "fields": None if d.skipped else d.fields,
        "labeler": LABELER, "labeled_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "prelabel": item.get("prelabel"), "prelabel_method": item.get("prelabel_method"),
        "prelabel_accepted": (not d.skipped) and d.label == item.get("prelabel"),
        "skipped": d.skipped,
    }
    with _lock:
        GOLD.mkdir(parents=True, exist_ok=True)
        with (GOLD / f"{d.task}.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return next_item(d.task)


class Undo(BaseModel):
    task: str = Field(pattern=r"^[a-z_]+$")


@app.post("/api/undo")
def undo(u: Undo) -> dict:
    path = GOLD / f"{u.task}.jsonl"
    with _lock:
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()] if path.exists() else []
        if not lines:
            raise HTTPException(409, "Nothing to undo.")
        last = json.loads(lines[-1])
        path.write_text("\n".join(lines[:-1]) + ("\n" if len(lines) > 1 else ""), encoding="utf-8")
    items = {i["item_id"]: i for i in _queue(u.task)}
    return {"item": items.get(last["item_id"]), "progress": _progress(u.task, list(items.values()), _decisions(u.task)),
            "undone": last}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("LABELING_PORT", "8650")))
