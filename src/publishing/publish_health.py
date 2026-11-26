"""
Pre-flight Publish Health & Circuit-Breaker State Manager (`data/publish_health.json`).
Protects 24/7 cloud workflows from wasting runner minutes, spamming blocked Meta Graph
endpoints, leaking tokens, or poisoning valid video events during temporary Meta outages.
"""
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from src.core.resilience import atomic_write_json, redact_secrets, token_fingerprint

logger = logging.getLogger("publish_health")

PUBLISH_HEALTH_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "publish_health.json"


class PublishHealthManager:
    """Persists platform health, token fingerprints, & exponential probe backoff across ephemeral CI runs."""

    def __init__(self, health_path: Optional[Path] = None):
        self.health_path = Path(health_path) if health_path else PUBLISH_HEALTH_PATH
        self.state = self._load()

    @staticmethod
    def _default_state() -> Dict[str, Any]:
        return {
            "status": "HEALTHY",
            "consecutive_pauses": 0,
            "last_checked_utc": None,
            "last_published_utc": None,
            "next_probe_utc": None,
            "token_fingerprint": None,
            "error_code": None,
            "error_subcode": None,
            "fbtrace_id": None,
            "last_error": None,
            "recovery_hint": None,
        }

    def _load(self) -> Dict[str, Any]:
        if self.health_path.exists():
            try:
                loaded = json.loads(self.health_path.read_text(encoding="utf-8"))
                base = self._default_state()
                if isinstance(loaded, dict):
                    base.update(loaded)
                return base
            except Exception as exc:
                logger.debug("[PUBLISH_HEALTH] Could not load %s: %s", self.health_path, exc)
        return self._default_state()

    def save(self) -> None:
        if self.state.get("last_error"):
            self.state["last_error"] = redact_secrets(self.state["last_error"])[:300]
        atomic_write_json(self.health_path, self.state)

    @staticmethod
    def _parse_iso(ts: Optional[str]) -> Optional[datetime]:
        if not ts:
            return None
        try:
            dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except Exception:
            return None

    def can_attempt_probe(
        self,
        force_probe: bool = False,
        now_utc: Optional[datetime] = None,
        current_token: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """
        Returns whether pre-flight should contact Meta Graph API or stay in cool-off sleep.
        Self-healing: automatically bypasses cooldown if the configured access token changed.
        """
        if force_probe or self.state.get("status") == "HEALTHY":
            return True, "ready"

        cur_fp = token_fingerprint(current_token)
        saved_fp = self.state.get("token_fingerprint")
        if cur_fp and cur_fp != saved_fp:
            return True, "token_rotated_probe_now"

        now = now_utc or datetime.now(timezone.utc)
        next_probe = self._parse_iso(self.state.get("next_probe_utc"))
        if next_probe and now < next_probe:
            rem_min = max(1, int((next_probe - now).total_seconds() // 60))
            return False, (
                f"Platform status={self.state.get('status')} (subcode={self.state.get('error_subcode')}); "
                f"cooling off {rem_min}m until {next_probe.isoformat()}"
            )
        return True, "probe_window_open"

    def seconds_since_last_publish(self, now_utc: Optional[datetime] = None) -> Optional[float]:
        last_pub = self._parse_iso(self.state.get("last_published_utc"))
        if not last_pub:
            return None
        now = now_utc or datetime.now(timezone.utc)
        return max(0.0, (now - last_pub).total_seconds())

    def record_pause(
        self,
        status: str,
        error_msg: str,
        error_code: Optional[int] = None,
        error_subcode: Optional[int] = None,
        fbtrace_id: Optional[str] = None,
        backoff_minutes: Optional[int] = None,
        recovery_hint: Optional[str] = None,
        now_utc: Optional[datetime] = None,
        current_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Records an external platform block/quota/token pause with clean exponential backoff."""
        now = now_utc or datetime.now(timezone.utc)
        pauses = int(self.state.get("consecutive_pauses") or 0) + 1
        if backoff_minutes is None:
            if status == "PAUSED_META_BLOCKED":
                # 60m -> 90m -> 120m -> 180m cap so Meta auto-locks cool down cleanly
                backoff_minutes = min(180, 45 + pauses * 15)
            elif status in ("PAUSED_TOKEN_INVALID", "PAUSED_MISSING_PERMISSIONS"):
                backoff_minutes = 60
            else:
                backoff_minutes = 30

        self.state.update({
            "status": status,
            "consecutive_pauses": pauses,
            "last_checked_utc": now.isoformat(),
            "next_probe_utc": (now + timedelta(minutes=backoff_minutes)).isoformat(),
            "token_fingerprint": token_fingerprint(current_token) or self.state.get("token_fingerprint"),
            "error_code": error_code,
            "error_subcode": error_subcode,
            "fbtrace_id": fbtrace_id,
            "last_error": redact_secrets(error_msg)[:300],
            "recovery_hint": recovery_hint,
        })
        self.save()
        return self.state

    def record_healthy(
        self,
        published: bool = False,
        now_utc: Optional[datetime] = None,
        current_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Marks Meta Graph publishing healthy and optionally records latest publish timestamp."""
        now = now_utc or datetime.now(timezone.utc)
        self.state.update({
            "status": "HEALTHY",
            "consecutive_pauses": 0,
            "last_checked_utc": now.isoformat(),
            "next_probe_utc": None,
            "token_fingerprint": token_fingerprint(current_token) or self.state.get("token_fingerprint"),
            "error_code": None,
            "error_subcode": None,
            "fbtrace_id": None,
            "last_error": None,
            "recovery_hint": None,
        })
        if published:
            self.state["last_published_utc"] = now.isoformat()
        self.save()
        return self.state
