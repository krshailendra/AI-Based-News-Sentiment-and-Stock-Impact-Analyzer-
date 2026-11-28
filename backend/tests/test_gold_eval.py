"""Gold evaluation for the spec-8 tasks beyond events/sentiment: metrics come only from
human decisions joined to queue items, and predictions are read from the DB at evaluation time."""
import datetime as dt
import json

import pytest

from app.db import session_scope
from app.models import Document, DocumentEntity, Security, Story, StoryDocument
from pipeline import evaluate as ev


def _write(tmp, task, items, decisions):
    q, g = tmp / "queue", tmp
    q.mkdir(parents=True, exist_ok=True)
    (q / f"{task}.jsonl").write_text("\n".join(json.dumps(i) for i in items), encoding="utf-8")
    (g / f"{task}.jsonl").write_text("\n".join(json.dumps(d) for d in decisions), encoding="utf-8")


@pytest.fixture
def gold_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(ev, "QUEUE_DIR", tmp_path / "queue")
    monkeypatch.setattr(ev, "GOLD_DIR", tmp_path)
    return tmp_path


def _doc(s, i, src="rss"):
    s.add(Document(id=i, source=src, source_group="media" if src == "rss" else "filing", source_id=str(i),
                   title=f"t{i}", text_hash=f"h{i}", published_at=dt.datetime(2026, 11, 1, tzinfo=dt.UTC),
                   time_precision="exact", fetched_at=dt.datetime(2026, 11, 1, tzinfo=dt.UTC), status="typed"))


def test_entities_precision_recall_from_human_lists(gold_dir):
    with session_scope() as s:
        _doc(s, 1), _doc(s, 2)
        s.add_all([Security(symbol=x, name=x) for x in ("TCS", "INFY", "NTPC", "WIPRO")])
        s.flush()
        for d, sym in [(1, "TCS"), (1, "INFY"), (2, "NTPC")]:
            s.add(DocumentEntity(document_id=d, symbol=sym, org_name=sym, mention_type="headline", salience=1.0,
                                 link_confidence=0.9, is_listed=True))
    items = [{"item_id": "doc:1", "source": "rss", "split": "test"}, {"item_id": "doc:2", "source": "rss", "split": "test"}]
    dec = [{"item_id": "doc:1", "split": "test", "label": "checked", "fields": {"companies": "tcs, WIPRO"}},
           {"item_id": "doc:2", "split": "test", "label": "checked", "fields": {"companies": "NTPC"}}]
    _write(gold_dir, "entities", items, dec)
    out = ev.evaluate_entities()
    # predicted {TCS, INFY, NTPC}, gold {TCS, WIPRO, NTPC}: tp = 2
    assert out["micro_precision"] == pytest.approx(2 / 3, abs=1e-3)
    assert out["micro_recall"] == pytest.approx(2 / 3, abs=1e-3)
    assert out["n_docs"] == 2


def test_fusion_uses_story_assignment_and_dev_threshold(gold_dir):
    with session_scope() as s:
        for i in (1, 2, 3, 4):
            _doc(s, i)
        now = dt.datetime(2026, 11, 1, tzinfo=dt.UTC)
        s.add_all([Story(id=10, first_seen_at=now, first_source="media", coverage="media_only",
                         time_precision="exact"),
                   Story(id=11, first_seen_at=now, first_source="media", coverage="media_only",
                         time_precision="exact")])
        s.flush()
        s.add_all([StoryDocument(story_id=10, document_id=1), StoryDocument(story_id=10, document_id=2),
                   StoryDocument(story_id=11, document_id=3)])
    items = [{"item_id": "pair:1-2", "split": "test", "doc_a": 1, "doc_b": 2, "similarity": 0.8, "source": "x"},
             {"item_id": "pair:3-4", "split": "test", "doc_a": 3, "doc_b": 4, "similarity": 0.5, "source": "x"},
             {"item_id": "pair:1-3", "split": "dev", "doc_a": 1, "doc_b": 3, "similarity": 0.7, "source": "x"}]
    dec = [{"item_id": "pair:1-2", "split": "test", "label": "same_story"},
           {"item_id": "pair:3-4", "split": "test", "label": "same_story"},
           {"item_id": "pair:1-3", "split": "dev", "label": "different_story"}]
    _write(gold_dir, "fusion", items, dec)
    out = ev.evaluate_fusion()
    assert out["test"]["system"]["tp"] == 1 and out["test"]["system"]["fn"] == 1
    assert out["test"]["system"]["precision"] == 1.0 and out["test"]["system"]["recall"] == 0.5
    assert out["dev"]["n"] == 1


def test_no_labels_reports_status_not_numbers(gold_dir):
    for task in ("entities", "sector", "fusion", "relevance", "search"):
        assert "status" in ev.TASKS[task]()
