"""Distributing the trained models, which are too large for git (~550 MB each).

`package-models` zips each installed model folder and writes models/manifest.json (committed) with
the file name, size and SHA-256 of each zip. Publish the zips anywhere that serves plain HTTPS
downloads (for example as GitHub release assets). `fetch-models --base-url <url>` then downloads the
models a fresh clone is missing, verifies each checksum against the manifest, and unpacks them, so a
new install runs the evaluated models instead of the rules/lexicon fallback.
"""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
import zipfile
from pathlib import Path

import httpx

from pipeline.nlp.models import MODELS_DIR

log = logging.getLogger("model_dist")
DISTRIBUTED = ("event_classifier", "entity_sentiment")
MANIFEST = MODELS_DIR / "manifest.json"
CHUNK = 1 << 20


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def installed(name: str) -> bool:
    return (MODELS_DIR / name / "model" / "config.json").exists()


def package_models(out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict = {}
    for name in DISTRIBUTED:
        src = MODELS_DIR / name
        if not installed(name):
            log.warning("model %s not installed: not packaged", name)
            continue
        target = out_dir / f"{name}.zip"
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for p in sorted(src.rglob("*")):
                if p.is_file():
                    z.write(p, p.relative_to(MODELS_DIR).as_posix())
        meta = json.loads((src / "metrics.json").read_text(encoding="utf-8"))
        manifest[name] = {"file": target.name, "bytes": target.stat().st_size, "sha256": _sha256(target),
                          "model_version": meta.get("model_version", name)}
        log.info("packaged %s: %d bytes", name, target.stat().st_size)
    MANIFEST.write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    return manifest


def fetch_models(base_url: str, force: bool = False) -> dict[str, str]:
    """Download, verify and unpack every model in the manifest that is not installed yet."""
    if not MANIFEST.exists():
        raise RuntimeError("models/manifest.json is missing: run package-models on a machine with the models")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    out: dict[str, str] = {}
    for name, entry in manifest.items():
        if installed(name) and not force:
            out[name] = "already installed"
            continue
        url = f"{base_url.rstrip('/')}/{entry['file']}"
        tmp = MODELS_DIR / f".{entry['file']}.part"
        with httpx.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(60.0, read=300.0)) as r:
            r.raise_for_status()
            with tmp.open("wb") as f:
                for block in r.iter_bytes(CHUNK):
                    f.write(block)
        digest = _sha256(tmp)
        if digest != entry["sha256"]:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"{name}: checksum mismatch (got {digest[:12]}, manifest {entry['sha256'][:12]})")
        if (MODELS_DIR / name).exists():
            shutil.rmtree(MODELS_DIR / name)
        with zipfile.ZipFile(tmp) as z:
            for member in z.namelist():           # refuse paths that would escape models/
                if member.startswith(("/", "\\")) or ".." in Path(member).parts:
                    raise RuntimeError(f"{name}: unsafe path in archive: {member}")
            z.extractall(MODELS_DIR)
        tmp.unlink(missing_ok=True)
        out[name] = f"installed {entry.get('model_version', '')}".strip()
        log.info("model %s installed from %s", name, url)
    return out
