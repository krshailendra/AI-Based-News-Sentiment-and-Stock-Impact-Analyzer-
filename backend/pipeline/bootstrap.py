"""Container entrypoint: load the seed snapshot into an empty data volume, run
migrations, then exec the given command (uvicorn or the worker).

The seed (data/seed/) is a real subset of the full build, made by
`python -m pipeline.cli build-seed`; nothing in it is synthetic.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

from app.config import DATA_DIR, SEED_MARKER, get_settings

log = logging.getLogger("bootstrap")
SEED_DIR = Path(os.environ.get("SEED_DIR", DATA_DIR / "seed"))   # /app/seed in the image


def db_path() -> str | None:
    url = get_settings().resolved_database_url()
    return url.removeprefix("sqlite:///") if url.startswith("sqlite:///") else None


def load_seed() -> bool:
    path = db_path()
    if path is None or os.path.exists(path) or not (SEED_DIR / "arihant.sqlite").exists():
        return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    shutil.copyfile(SEED_DIR / "arihant.sqlite", path)
    src = SEED_DIR / "processed"
    if src.exists():
        shutil.copytree(src, DATA_DIR / "processed", dirs_exist_ok=True)
    models = DATA_DIR.parent / "models" / "impact"
    if (SEED_DIR / "models" / "impact").exists() and not models.exists():
        shutil.copytree(SEED_DIR / "models" / "impact", models)
    for name in ("reports", "gold"):
        if (SEED_DIR / name).exists():
            shutil.copytree(SEED_DIR / name, DATA_DIR / name, dirs_exist_ok=True)
    SEED_MARKER.write_text("data volume filled from data/seed/; full-history study outputs are kept\n",
                           encoding="utf-8")
    log.info("seed snapshot loaded into %s", path)
    return True


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s level=%(levelname)s logger=%(name)s %(message)s")
    load_seed()
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)
    cmd = sys.argv[1:] or ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
    if os.name == "nt":                 # execvp mis-quotes paths with spaces on Windows
        sys.exit(subprocess.call(cmd))
    os.execvp(cmd[0], cmd)


if __name__ == "__main__":
    main()
