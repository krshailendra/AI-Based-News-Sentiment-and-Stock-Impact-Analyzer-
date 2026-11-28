"""Demo seed snapshot (spec 9, phase 9): a real subset of the full build, so that
`docker compose up` on a clean clone shows a populated app. Nothing is synthetic:
rows are copied from the built database and Parquet store.

Contents (data/seed/):
  arihant.sqlite   all securities and aliases; documents published on or after
                   --since plus every document of a story that has an alert;
                   their entities, sectors, sentiment, events, stories, affected
                   stocks, story sentiment and study rows; all alerts and watchlists;
                   earnings; job runs. Plus the FTS5 index for those documents.
  processed/       prices_adj for Nifty 500 stocks from --prices-from; index levels;
                   trading calendar; study outputs (phase3, phase6) except the
                   per-day AR matrices; embeddings for the seeded documents.
  models/impact/   the trained LightGBM impact model (small text files).
  reports/         evaluation and study reports.
  gold/            labelled gold-set decisions (data/gold/*.jsonl).
"""
from __future__ import annotations

import datetime as dt
import logging
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import duckdb
import pandas as pd

from app.config import DATA_DIR, PROCESSED_DIR, REPO_ROOT, get_settings
from pipeline.nlp.embeddings import STORE as EMB_DIR
from pipeline.study.sector_map import MARKET_INDEX, ROBUSTNESS_INDEX, SECTOR_INDEX_CANDIDATES

log = logging.getLogger("seed")
SEED = DATA_DIR / "seed"
STUDY_FILES = ["event_study_aggregates.parquet", "car_curves.parquet", "reaction_stock.parquet",
               "reaction_sector.parquet", "impact_dataset.parquet",
               "sue_buckets.parquet"]   # precomputed on the full history (the seed has recent stories only)
FULL_TABLES = ["securities", "aliases", "earnings", "job_runs", "watchlists", "watchlist_items", "alerts",
               "alembic_version"]


def _src_db() -> Path:
    return Path(get_settings().resolved_database_url().removeprefix("sqlite:///"))


def _create_schema(path: Path) -> None:
    env = {"DATABASE_URL": f"sqlite:///{path.as_posix()}"}
    import os

    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True,
                   env={**os.environ, **env}, cwd=REPO_ROOT / "backend")


def build_seed(since: dt.date, prices_from: dt.date) -> dict:
    if SEED.exists():
        shutil.rmtree(SEED)
    (SEED / "processed").mkdir(parents=True)
    db = SEED / "arihant.sqlite"
    _create_schema(db)
    con = sqlite3.connect(db)
    con.execute("ATTACH DATABASE ? AS src", (str(_src_db()),))
    cols = lambda t: ", ".join(r[1] for r in con.execute(f"PRAGMA main.table_info({t})"))  # noqa: E731
    con.execute("DELETE FROM main.alembic_version")
    for t in FULL_TABLES:
        con.execute(f"INSERT INTO main.{t} ({cols(t)}) SELECT {cols(t)} FROM src.{t}")
    # stories: recent ones plus every story with an alert
    con.execute("CREATE TEMP TABLE keep_story AS SELECT id FROM src.stories WHERE first_seen_at >= ? "
                "UNION SELECT story_id FROM src.alerts", (since.isoformat(),))
    con.execute("CREATE TEMP TABLE keep_doc AS SELECT id FROM src.documents WHERE published_at >= ? "
                "UNION SELECT document_id FROM src.story_documents WHERE story_id IN (SELECT id FROM keep_story)",
                (since.isoformat(),))
    con.execute(f"INSERT INTO main.stories ({cols('stories')}) SELECT {cols('stories')} FROM src.stories "
                "WHERE id IN (SELECT id FROM keep_story) OR id IN (SELECT story_id FROM src.story_documents "
                "WHERE document_id IN (SELECT id FROM keep_doc))")
    con.execute(f"INSERT INTO main.documents ({cols('documents')}) SELECT {cols('documents')} FROM src.documents "
                "WHERE id IN (SELECT id FROM keep_doc)")
    by_doc = ["document_texts", "document_entities", "document_sectors", "entity_sentiment", "sector_sentiment",
              "story_documents"]
    for t in by_doc:
        con.execute(f"INSERT INTO main.{t} ({cols(t)}) SELECT {cols(t)} FROM src.{t} "
                    "WHERE document_id IN (SELECT id FROM main.documents)")
    con.execute(f"INSERT INTO main.events ({cols('events')}) SELECT {cols('events')} FROM src.events "
                "WHERE document_id IN (SELECT id FROM main.documents)")
    for t in ("story_affected", "story_sentiment", "impact_predictions"):
        con.execute(f"INSERT INTO main.{t} ({cols(t)}) SELECT {cols(t)} FROM src.{t} "
                    "WHERE story_id IN (SELECT id FROM main.stories)")
    # study rows: seeded stories, plus every row of watchlist stocks (their reaction history)
    con.execute(f"INSERT INTO main.reaction_returns ({cols('reaction_returns')}) SELECT {cols('reaction_returns')} "
                "FROM src.reaction_returns WHERE story_id IN (SELECT id FROM main.stories) "
                "OR symbol IN (SELECT symbol FROM src.watchlist_items WHERE symbol IS NOT NULL)")
    con.execute("UPDATE main.documents SET raw_path = NULL")   # local cache paths mean nothing in the seed
    con.commit()
    con.execute("DETACH DATABASE src")
    counts = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
              for t in ["documents", "stories", "events", "alerts", "reaction_returns", "securities"]}
    con.execute("VACUUM")
    con.close()
    _index(db)
    _processed(prices_from, db)
    _extras()
    vac = sqlite3.connect(db)
    vac.execute("VACUUM")
    vac.close()
    counts["size_mb"] = round(sum(f.stat().st_size for f in SEED.rglob("*") if f.is_file()) / 1e6, 1)
    return counts


def _index(db: Path) -> None:
    """Build the FTS5 index for the seeded documents (same code as the full build)."""
    import os

    code = "from pipeline.search import index_documents; print(index_documents())"
    subprocess.run([sys.executable, "-c", code], check=True, cwd=REPO_ROOT / "backend",
                   env={**os.environ, "DATABASE_URL": f"sqlite:///{db.as_posix()}"})


def _processed(prices_from: dt.date, db: Path) -> None:
    out = SEED / "processed"
    con = duckdb.connect()
    px = con.execute(f"SELECT * FROM read_parquet('{(PROCESSED_DIR / 'prices_adj').as_posix()}/**/*.parquet', "
                     "hive_partitioning=true) WHERE date >= ?", [prices_from]).df()
    # every NSE symbol (feed chips and stock pages of smaller companies need prices too)
    for year, g in px.groupby("year"):
        d = out / "prices_adj" / f"year={year}"
        d.mkdir(parents=True)
        g.drop(columns=["year"]).to_parquet(d / "part-0.parquet", index=False)
    ix = con.execute(f"SELECT * FROM read_parquet('{(PROCESSED_DIR / 'index_levels').as_posix()}/**/*.parquet', "
                     "hive_partitioning=true)").df()
    from app.services.pulse import TAPE_INDICES

    keep = ({MARKET_INDEX, ROBUSTNESS_INDEX} | {n for c in SECTOR_INDEX_CANDIDATES.values() for n in c}
            | set(TAPE_INDICES))
    ix = ix[ix["index_name"].isin(keep)]
    for year, g in ix.groupby("year"):
        d = out / "index_levels" / f"year={year}"
        d.mkdir(parents=True)
        g.drop(columns=["year"]).to_parquet(d / "part-0.parquet", index=False)
    for f in ("trading_calendar.parquet", "corp_action_factors.parquet", "symbol_renames.parquet"):
        if (PROCESSED_DIR / f).exists():
            shutil.copy2(PROCESSED_DIR / f, out / f)
    if (PROCESSED_DIR / "prices_bse").exists():          # BSE-only companies (unadjusted closes)
        shutil.copytree(PROCESSED_DIR / "prices_bse", out / "prices_bse")
    for run in ("phase3", "phase6"):
        # per-pair rows only for phase6 (SUE split, analogs); phase3 serves aggregates and curves
        for f in (STUDY_FILES if run == "phase6" else STUDY_FILES[:2]):
            p = PROCESSED_DIR / "study" / run / f
            if p.exists():
                (out / "study" / run).mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, out / "study" / run / f)
    ids = {r[0] for r in sqlite3.connect(db).execute("SELECT id FROM documents")}
    shards = sorted(EMB_DIR.glob("shard_*.parquet"))
    if shards:
        emb = pd.concat([pd.read_parquet(s) for s in shards], ignore_index=True)
        emb = emb[emb["doc_id"].isin(ids)].drop_duplicates("doc_id", keep="last")
        rel = EMB_DIR.relative_to(PROCESSED_DIR)
        (out / rel).mkdir(parents=True, exist_ok=True)
        emb.to_parquet(out / rel / "shard_00000.parquet", index=False)


def _extras() -> None:
    imp = REPO_ROOT / "models" / "impact"
    if imp.exists():
        shutil.copytree(imp, SEED / "models" / "impact")
    rep = DATA_DIR / "reports"
    if rep.exists():
        shutil.copytree(rep, SEED / "reports")
    gold = DATA_DIR / "gold"
    if gold.exists():   # labelled gold sets (decisions only; queues stay out)
        (SEED / "gold").mkdir(parents=True, exist_ok=True)
        for p in gold.glob("*.jsonl"):
            shutil.copyfile(p, SEED / "gold" / p.name)
