"""Labelling tool server and ZIP attachments. Queue items are SYNTHETIC."""
import importlib.util
import io
import json
import zipfile
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.enums import TextStatus
from pipeline.nlp.text_extract import extract_attachment

SERVER = Path(__file__).resolve().parents[2] / "labeling" / "server.py"


@pytest.fixture
def labeling(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("labeling_server", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    gold, queue = tmp_path / "gold", tmp_path / "gold" / "queue"
    queue.mkdir(parents=True)
    monkeypatch.setattr(mod, "GOLD", gold)
    monkeypatch.setattr(mod, "QUEUE", queue)
    items = [{"item_id": f"doc:{i}", "task": "events", "split": "dev", "text_hash": f"h{i}", "title": f"Filing {i}",
              "text": "", "source": "nse_announcement", "prelabel": "order_win", "options": ["order_win", "routine"]}
             for i in range(3)]
    (queue / "events.jsonl").write_text("\n".join(json.dumps(i) for i in items) + "\n", encoding="utf-8")
    return TestClient(mod.app), gold


def test_label_flow_with_undo_and_acceptance_rate(labeling):
    client, gold = labeling
    first = client.get("/api/next", params={"task": "events"}).json()
    assert first["item"]["item_id"] == "doc:0" and first["progress"]["remaining"] == 3

    r = client.post("/api/decision", json={"task": "events", "item_id": "doc:0", "label": "order_win"}).json()
    assert r["item"]["item_id"] == "doc:1"
    client.post("/api/decision", json={"task": "events", "item_id": "doc:1", "label": "routine"})
    p = client.get("/api/next", params={"task": "events"}).json()["progress"]
    assert p["labelled"] == 2 and p["prelabel_accepted"] == 1 and p["prelabel_seen"] == 2

    undone = client.post("/api/undo", json={"task": "events"}).json()
    assert undone["undone"]["item_id"] == "doc:1" and undone["item"]["item_id"] == "doc:1"
    records = [json.loads(x) for x in (gold / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(records) == 1
    rec = records[0]
    assert rec["label"] == "order_win" and rec["prelabel_accepted"] and rec["split"] == "dev"
    assert {"item_id", "text_hash", "label", "fields", "labeler", "labeled_at", "prelabel"} <= set(rec)


def test_label_must_be_an_allowed_option(labeling):
    client, _ = labeling
    r = client.post("/api/decision", json={"task": "events", "item_id": "doc:0", "label": "made_up"})
    assert r.status_code == 422


def test_skip_is_recorded_without_a_label(labeling):
    client, gold = labeling
    client.post("/api/decision", json={"task": "events", "item_id": "doc:0", "skipped": True})
    rec = json.loads((gold / "events.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert rec["skipped"] and rec["label"] is None and not rec["prelabel_accepted"]


def test_missing_queue_is_a_clear_404(labeling):
    client, _ = labeling
    r = client.get("/api/next", params={"task": "sentiment"})
    assert r.status_code == 404 and "build-gold-queue" in r.json()["detail"]


def _pdf(text: str) -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_textbox(pymupdf.Rect(72, 72, 520, 760), text, fontsize=10)
    data = doc.tobytes()
    doc.close()
    return data


def test_zip_of_pdfs_is_extracted():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("intimation.pdf", _pdf("Appointment of Mr. A as Chief Financial Officer. " * 20))
        zf.writestr("readme.txt", "not a pdf")
    ext = extract_attachment(buf.getvalue())
    assert ext.status == TextStatus.ok and "Chief Financial Officer" in ext.text


def test_zip_without_pdf_is_not_pdf():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("data.xml", "<xbrl/>")
    assert extract_attachment(buf.getvalue()).status == TextStatus.not_pdf
