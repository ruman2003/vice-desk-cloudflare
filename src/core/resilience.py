"""
Core Crash-Proof, Fail-Proof, and Leak-Proof Primitives.

Provides:
1. Secret / token redaction so credentials never leak into logs, tracebacks, or JSON state.
2. Irreversible token fingerprinting for automatic cooldown recovery upon secret rotation.
3. Crash-safe atomic file writes (temp + flush + fsync + os.replace) preventing partial JSON corruption.
4. Workspace temporary media/cookie garbage collection to prevent disk leaks on cloud runners.
"""
import hashlib
import json
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("resilience")

_SECRET_PATTERNS = [
    (re.compile(r"(access_token=)[^&\s\"'<>]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"([?&](?:api_key|apikey|token|key|secret)=)[^&\s\"'<>]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-~+/=]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(https?://)([^:\s/@]+):([^@\s/]+)@", re.IGNORECASE), r"\1[REDACTED]:[REDACTED]@"),
    (re.compile(r"\b(?:gsk|xai)_[A-Za-z0-9_\-]{10,}|\bxai-[A-Za-z0-9_\-]{10,}"), "[REDACTED_LLM_KEY]"),
    (re.compile(r"\b(?:EAA|IGAA)[A-Za-z0-9_\-]{16,}"), "[REDACTED_META_TOKEN]"),
]


def redact_secrets(text: Any) -> str:
    """Scrubs API keys, bearer headers, query tokens, and proxy credentials from text."""
    raw = str(text or "")
    for pat, repl in _SECRET_PATTERNS:
        raw = pat.sub(repl, raw)
    return raw


def token_fingerprint(token: Optional[str]) -> Optional[str]:
    """Returns a non-reversible 12-hex-char SHA-256 fingerprint for secret-change detection."""
    clean = str(token or "").strip()
    if not clean:
        return None
    return hashlib.sha256(clean.encode("utf-8")).hexdigest()[:12]


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    """Atomically writes text to disk via temp file + fsync + os.replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(tmp, "w", encoding=encoding) as fh:
            fh.write(text)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def atomic_write_json(path: Path, data: Any) -> None:
    """Atomically serializes data as formatted UTF-8 JSON."""
    serialized = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    atomic_write_text(path, serialized, encoding="utf-8")


def cleanup_stale_workspace_files(project_root: Path, max_age_minutes: int = 90) -> int:
    """
    Reclaims disk space by removing stale temporary cookies, audio extracts,
    incomplete `.part`/`.ytdl` files, and orphaned media older than `max_age_minutes`.
    Returns number of deleted files.
    """
    cutoff = time.time() - max(1, max_age_minutes) * 60.0
    removed = 0
    candidate_dirs = [
        Path(project_root) / "data" / "temp",
        Path(project_root) / "data" / "media" / "ingest",
        Path(project_root) / "data" / "rendered",
    ]
    transient_prefixes = ("cookies_", "audio_", "subs_", "_clean_", "stream_", "render-")
    transient_suffixes = (".part", ".ytdl", ".tmp", ".wav", ".ass")

    for d in candidate_dirs:
        if not d.exists() or not d.is_dir():
            continue
        for item in d.iterdir():
            if not item.is_file():
                continue
            try:
                is_transient = (
                    item.name.startswith(transient_prefixes)
                    or item.name.endswith(transient_suffixes)
                    or item.suffix.lower() in (".mp4", ".mkv", ".webm")
                )
                if not is_transient:
                    continue
                if max_age_minutes == 0 or item.stat().st_mtime < cutoff:
                    item.unlink(missing_ok=True)
                    removed += 1
            except Exception as exc:
                logger.debug("[CLEANUP] Could not inspect/remove %s: %s", item, exc)

    if removed > 0:
        logger.info("[CLEANUP] Reclaimed %d stale temporary media/cookie file(s).", removed)
    return removed
