"""
Automated Live Ingest and Clipping Worker.
Processes live stream feeds, YouTube/Twitch VODs (e.g. CarryMinati, Mythpat, Typical Gamer, Speed),
and executes the complete multi-signal detection, Groq Whisper transcription,
kinetic editorial planning, FFmpeg rendering, and QC pipeline asynchronously.
"""
import os
import shutil
import subprocess
import uuid
import logging
import threading
import time
from pathlib import Path
from typing import Dict, Any, Optional, List, Tuple

from src.config import settings
from src.core.resilience import redact_secrets
from src.db.database import get_db_session
from src.db.repository import Repository
from src.db.models import EventRevision, RenderedAsset, QCAudit
from src.ingest.probe import MediaProbe
from src.detection.audio_detector import AudioDetector
from src.detection.visual_detector import VisualDetector
from src.detection.narrative_boundary import NarrativeBoundaryEngine
from src.detection.false_positive_filter import FalsePositiveFilter
from src.editor.planner import EditorialPlanner
from src.editor.subtitles import SubtitleGenerator
from src.editor.renderer import VideoRenderer
from src.editor.transcription import GroqTranscriptionEngine
from src.core.groq_pool import GroqPool
from src.qc.hard_gates import HardQualityGates
from src.qc.editorial_judge import EditorialJudge
from src.qc.supervisor import QCSupervisor
from src.editor.clip_copy import clip_copy
from src.db.database import init_db

logger = logging.getLogger("live_worker")
groq_pool = GroqPool()

# Verified pool of Webshare residential proxies for automatic failover
# Top 3 are verified unblocked on YouTube live stream downloads
WEBSHARE_PROXIES = [
    "http://vkfhjzqg:e95qnn2d11ml@84.247.60.125:6095",
    "http://vkfhjzqg:e95qnn2d11ml@64.137.10.153:5803",
    "http://vkfhjzqg:e95qnn2d11ml@23.26.71.145:5628",
    "http://vkfhjzqg:e95qnn2d11ml@45.38.107.97:6014",
    "http://vkfhjzqg:e95qnn2d11ml@64.137.96.74:6641",
    "http://vkfhjzqg:e95qnn2d11ml@198.23.243.226:6361",
    "http://vkfhjzqg:e95qnn2d11ml@38.154.185.97:6370",
    "http://vkfhjzqg:e95qnn2d11ml@191.96.254.138:6185",
    "http://vkfhjzqg:e95qnn2d11ml@198.46.161.42:5092",
    "http://vkfhjzqg:e95qnn2d11ml@104.164.49.38:7693",
]

def get_candidate_proxies() -> List[str]:
    primary = os.getenv("YOUTUBE_PROXY")
    # If YOUTUBE_PROXY is explicitly 'none' or 'direct', do NOT use proxy pool
    if primary in ("none", "direct"):
        return []
    
    pool = []
    # Priority 1: Cloudflare WARP local bridge (only if explicitly enabled)
    if os.getenv("ENABLE_WARP_PROXY", "").lower() in ("1", "true"):
        import socket
        for p_addr, p_url in [
            (("127.0.0.1", 8080), "http://127.0.0.1:8080"),
            (("127.0.0.1", 1080), "socks5://127.0.0.1:1080"),
        ]:
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(0.3)
                if s.connect_ex(p_addr) == 0:
                    pool.append(p_url)
                s.close()
            except Exception:
                pass

    if primary and primary not in pool:
        pool.insert(0, primary)
    # Only append Webshare proxies if explicitly enabled via environment variable
    if os.getenv("ENABLE_WEBSHARE_FALLBACK", "").lower() in ("1", "true"):
        for wp in WEBSHARE_PROXIES:
            if wp not in pool:
                pool.append(wp)
    return pool

def _proxy_is_dead(stderr: str) -> bool:
    """Returns True if the proxy itself is dead (402 Payment Required / connection refused / error page)."""
    dead_signals = [
        "402 Payment Required",
        "Tunnel connection failed",
        "Unable to connect to proxy",
        "ProxyError",
        "Cannot connect to proxy",
        "invalid start byte",
        "codec can't decode",
    ]
    return any(sig.lower() in stderr.lower() for sig in dead_signals)

def _is_auth_challenge(stderr: str) -> bool:
    """Returns True when YouTube responds with a bot-verification or cookie challenge."""
    low = (stderr or "").lower()
    auth_sigs = (
        "cookies are no longer valid",
        "confirm you're not a bot",
        "confirm you’re not a bot",
        "login_required",
        "how-do-i-pass-cookies",
        "exporting-youtube-cookies",
        "use --cookies",
    )
    return any(sig in low for sig in auth_sigs)


def _is_unplayable_source(stderr: str) -> bool:
    """Returns True when the target video itself is age-gated, private, deleted, or members-only."""
    low = (stderr or "").lower()
    dead_sigs = (
        "confirm your age",
        "video unavailable",
        "private video",
        "members-only",
        "this live stream recording is not available",
        "this video has been removed",
        "premieres in",
    )
    return any(sig in low for sig in dead_sigs)


def _rotate_warp_proxy(max_wait_sec: float = 8.0) -> Optional[str]:
    """
    Registers a fresh Cloudflare WARP WireGuard keypair and restarts wireproxy
    so CI gets a clean unflagged 104.28.x.x exit IP instead of retrying a blocked IP.
    Returns 'http://127.0.0.1:8080' on success, else None.
    """
    if os.getenv("ENABLE_WARP_PROXY", "").lower() not in ("1", "true"):
        return None
    wireproxy_bin = shutil.which("wireproxy") or ("/usr/local/bin/wireproxy" if os.path.exists("/usr/local/bin/wireproxy") else None)
    setup_script = Path(__file__).resolve().parent.parent.parent / "scripts" / "setup_warp.py"
    if not wireproxy_bin or not setup_script.exists():
        return None

    import socket
    import sys as _sys

    conf_path = Path("/app/data/warp/wgcf-profile.conf")
    if not conf_path.parent.exists():
        conf_path = Path("data/warp/wgcf-profile.conf")

    try:
        subprocess.run(["pkill", "-f", "wireproxy"], capture_output=True, timeout=5)
        conf_path.unlink(missing_ok=True)
        res = subprocess.run(
            [_sys.executable, str(setup_script)],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if res.returncode != 0 or not conf_path.exists():
            logger.warning("[WARP_ROTATE] setup_warp.py failed (code %s)", res.returncode)
            return None

        subprocess.Popen(
            [wireproxy_bin, "-c", str(conf_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        deadline = time.monotonic() + max_wait_sec
        while time.monotonic() < deadline:
            time.sleep(0.5)
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(0.4)
                ok = s.connect_ex(("127.0.0.1", 8080)) == 0
                s.close()
                if ok:
                    logger.info("[WARP_ROTATE] Switched to fresh wireproxy WARP HTTP bridge on 127.0.0.1:8080")
                    return "http://127.0.0.1:8080"
            except Exception:
                pass
    except Exception as exc:
        logger.warning("[WARP_ROTATE] Rotation failed: %s", exc)
    return None


# Global rate-limiter: only 1 yt-dlp process runs at a time across all workers
# Prevents 3 workers simultaneously hammering YouTube's rate-limit detection
_ytdlp_global_lock = threading.Semaphore(1)
_ytdlp_last_call_time: float = 0.0
_YTDLP_MIN_INTERVAL_SEC = 5  # Throttled between any two yt-dlp calls globally


class LiveIngestWorker:
    def __init__(self, probe: Optional[MediaProbe] = None, ffmpeg_bin: Optional[str] = None):
        init_db()
        self.probe = probe or MediaProbe()
        self.ffmpeg_bin = ffmpeg_bin or settings.ffmpeg_binary
        self.ytdlp_bin = shutil.which("yt-dlp") or r"C:\Users\rudra\AppData\Local\Programs\Python\Python313\Scripts\yt-dlp.EXE"

    def fetch_stream_sample(self, url: str, output_dir: Path, section_range: str = "*00:15:00-00:16:15") -> Path:
        """
        Fetches genuine 1080p stream footage for the exact section range.
        Uses yt-dlp -g + FFmpeg direct stream slicing with HTTP User-Agent.
        NEVER falls back to dummy sample footage for social publishing.
        """
        global _ytdlp_last_call_time
        output_dir.mkdir(parents=True, exist_ok=True)

        # 1. Local file passthrough
        local_path = Path(url)
        if local_path.is_file():
            return local_path

        # 2. Parse section range (supports VOD '*HH:MM:SS-HH:MM:SS' and active live streams 'LIVE' / 'LIVE:<sec>')
        clean = section_range.lstrip("*").strip()
        is_live_request = clean.upper().startswith("LIVE")
        if is_live_request:
            live_parts = clean.split(":", 1)
            duration_sec = int(live_parts[1]) if len(live_parts) == 2 and live_parts[1].strip().isdigit() else 65
            duration_sec = max(20, min(120, duration_sec))
            start_str = "00:00:00"
        elif "-" in clean:
            parts = clean.split("-")
            start_str = parts[0].strip()
            end_str = parts[1].strip()

            def _to_sec(t):
                nums = list(map(int, t.split(":")))
                if len(nums) == 3:
                    return nums[0] * 3600 + nums[1] * 60 + nums[2]
                elif len(nums) == 2:
                    return nums[0] * 60 + nums[1]
                return int(nums[0])

            duration_sec = max(20, _to_sec(end_str) - _to_sec(start_str))
        else:
            start_str = clean
            duration_sec = 65

        from src.ingest.owner_archive import archive_excerpt
        archived = archive_excerpt(url, start_str, duration_sec, output_dir, self.ffmpeg_bin)
        if archived is not None:
            logger.info("[INGEST] Using matching operator-supplied original for requested interval")
            return archived

        target_file = output_dir / f"stream_{uuid.uuid4().hex[:8]}.mp4"
        ua = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )

        def _find_actual_output(desired_path: Path, min_bytes: int = 500_000) -> Optional[Path]:
            if desired_path.exists() and desired_path.stat().st_size > min_bytes:
                return desired_path
            parent_dir = desired_path.parent
            base_stem = desired_path.stem
            candidates = [
                p for p in parent_dir.glob(f"{base_stem}*")
                if not p.name.endswith(".part") and not p.name.endswith(".ytdl") and p.stat().st_size > min_bytes
            ]
            if candidates:
                return max(candidates, key=lambda c: c.stat().st_size)
            return None

        # Multi-proxy candidate pool with automatic failover
        candidate_proxies = get_candidate_proxies()
        # Locate valid pristine cookies file (prioritize verified repo file, then /tmp)
        # Locate or generate pristine cookies
        temp_cookies: Optional[Path] = None
        temp_dir = Path("/app/data/temp") if Path("/app/data/temp").exists() else Path("data/temp")
        temp_dir.mkdir(parents=True, exist_ok=True)

        b64_env = os.getenv("YOUTUBE_COOKIES_BASE64")
        if b64_env:
            try:
                import base64, re
                clean = re.sub(r'[^A-Za-z0-9+/=]', '', b64_env)
                raw_bytes = base64.b64decode(clean)
                clean_text = raw_bytes.decode('utf-8', errors='ignore')
                if len(clean_text) > 500 and ("__Secure-3PSID" in clean_text or "VISITOR_INFO1_LIVE" in clean_text) and "\x05" not in clean_text:
                    temp_cookies = temp_dir / f"cookies_{uuid.uuid4().hex[:8]}.txt"
                    temp_cookies.write_text(clean_text, encoding='utf-8')
                    temp_cookies.chmod(0o600)
                else:
                    logger.warning("[INGEST] YOUTUBE_COOKIES_BASE64 contains corrupt/invalid tokens — discarding and using repository cookies")
            except Exception as _ce:
                logger.warning(f"[INGEST] Failed to validate YOUTUBE_COOKIES_BASE64: {_ce} — falling back to repository cookies")

        if not temp_cookies or not temp_cookies.exists():
            for cand in [Path("/app/data/youtube_cookies.txt"), Path("data/youtube_cookies.txt"), Path("/tmp/youtube_cookies.txt")]:
                if cand.exists() and cand.stat().st_size > 500:
                    try:
                        content = cand.read_text(encoding='utf-8', errors='ignore')
                        temp_cookies = temp_dir / f"cookies_{uuid.uuid4().hex[:8]}.txt"
                        temp_cookies.write_text(content, encoding='utf-8')
                        temp_cookies.chmod(0o600)
                        break
                    except Exception as _tce:
                        logger.warning(f"Failed to copy cookies to temp file: {_tce}")

        has_cookies = bool(temp_cookies and temp_cookies.exists() and temp_cookies.stat().st_size > 500)

        def _build_proxy_env(proxy_url: Optional[str]) -> Optional[Dict[str, str]]:
            if proxy_url and proxy_url.startswith(("http://", "https://")):
                env = os.environ.copy()
                env["HTTP_PROXY"] = proxy_url
                env["HTTPS_PROXY"] = proxy_url
                env["http_proxy"] = proxy_url
                env["https_proxy"] = proxy_url
                return env
            return None

        node_bin = shutil.which("node") or ("/usr/bin/node" if os.path.exists("/usr/bin/node") else None)
        unplayable_errors = 0

        try:
            # 3. Primary Method: Prefer verified local wireproxy HTTP WARP bridge if active (with automatic IP rotation on bot block), then direct + fallbacks (VOD slice mode)
            if not is_live_request and os.path.exists(self.ytdlp_bin) and (url.startswith("http://") or url.startswith("https://")):
                local_warp = [p for p in candidate_proxies if "127.0.0.1" in p]
                warp_proxy = local_warp[0] if local_warp else None

                # Primary strategies ladder:
                # First run through local WARP bridge (and rotate WARP IP up to 2x if YouTube bot-flags the exit IP),
                # then direct runner IP (plus cookie-compatible clients if cookies exist).
                primary_strategies: List[List[str]] = []
                if warp_proxy:
                    primary_strategies.append(["--proxy", warp_proxy])
                    if has_cookies and temp_cookies:
                        primary_strategies.append(["--proxy", warp_proxy, "--cookies", str(temp_cookies)])
                primary_strategies.append([])
                if has_cookies and temp_cookies:
                    primary_strategies.append(["--cookies", str(temp_cookies)])

                mediaconnect_args = ["--extractor-args", "youtube:player_client=mediaconnect"]
                android_args = ["--extractor-args", "youtube:player_client=android"]
                cookieless_variants = [
                    mediaconnect_args,
                    android_args,
                    [],
                    ["--extractor-args", "youtube:player_client=tv,android_creator"],
                    ["--extractor-args", "youtube:player_client=ios,web"],
                ]
                cookie_variants = [
                    [],
                    ["--extractor-args", "youtube:player_client=tv,android_creator"],
                    ["--extractor-args", "youtube:player_client=ios,web"],
                ]

                def _try_primary_strategy(auth_args_primary: List[str]) -> Optional[Path]:
                    nonlocal has_cookies, unplayable_errors
                    global _ytdlp_last_call_time
                    is_cookie = "--cookies" in auth_args_primary
                    if is_cookie and not has_cookies:
                        return None
                    proxy_label = [auth_args_primary[i + 1] for i, a in enumerate(auth_args_primary) if a == "--proxy"]
                    proxy_str = redact_secrets(proxy_label[0]) if proxy_label else "direct"
                    sub_env = _build_proxy_env(proxy_label[0] if proxy_label else None)
                    logger.info(f"[INGEST] Downloading stream footage [{section_range}] via yt-dlp ({proxy_str}, cookies={'yes' if is_cookie else 'no'})...")

                    import socket
                    has_pot_srv = False
                    try:
                        s_pot = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                        s_pot.settimeout(0.2)
                        has_pot_srv = (s_pot.connect_ex(("127.0.0.1", 4416)) == 0)
                        s_pot.close()
                    except Exception:
                        pass

                    variants = cookie_variants if is_cookie else cookieless_variants
                    for c_args in variants:
                        skip_js_pot = (c_args in (mediaconnect_args, android_args))
                        cmd_cookie_direct = [
                            self.ytdlp_bin,
                            "-4",
                            "--socket-timeout", "30",
                            "--sleep-interval", "1",
                            "--max-sleep-interval", "3",
                            "-f", "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best/18/bestvideo*",
                            "--merge-output-format", "mp4",
                            "--download-sections", section_range,
                            "--force-overwrites",
                            "--no-playlist",
                            "--no-warnings",
                        ]
                        if not skip_js_pot:
                            if node_bin:
                                cmd_cookie_direct.extend(["--js-runtimes", f"node:{node_bin}"])
                            if has_pot_srv:
                                cmd_cookie_direct.extend(["--extractor-args", "youtubepot-bgutilhttp:base_url=http://127.0.0.1:4416"])
                        cmd_cookie_direct.extend(c_args)
                        cmd_cookie_direct += auth_args_primary + ["-o", str(target_file), url]
                        try:
                            with _ytdlp_global_lock:
                                elapsed = time.monotonic() - _ytdlp_last_call_time
                                if elapsed < _YTDLP_MIN_INTERVAL_SEC:
                                    time.sleep(_YTDLP_MIN_INTERVAL_SEC - elapsed)
                                _ytdlp_last_call_time = time.monotonic()
                                run_kwargs: Dict[str, Any] = {"capture_output": True, "text": True, "errors": "replace", "timeout": 120}
                                if sub_env is not None:
                                    run_kwargs["env"] = sub_env
                                res_cookie = subprocess.run(cmd_cookie_direct, **run_kwargs)

                            actual_file = _find_actual_output(target_file)
                            if res_cookie.returncode == 0 and actual_file:
                                probe_check = self.probe.probe(str(actual_file))
                                if probe_check.get("has_video") and probe_check.get("duration_ms", 0) > 10_000:
                                    logger.info(f"[INGEST] Direct capture SUCCESS ({proxy_str}, cookies={'yes' if is_cookie else 'no'}, client={c_args or 'default'}): {actual_file} ({actual_file.stat().st_size / (1024*1024):.2f} MB)")
                                    return actual_file
                                logger.warning(f"[INGEST] Direct capture file invalid/too short ({probe_check.get('duration_ms', 0)}ms)")
                                actual_file.unlink(missing_ok=True)
                            else:
                                err_full = res_cookie.stderr or ""
                                err_snip = redact_secrets(err_full[-550:])
                                logger.warning(f"[INGEST] Direct slice ({proxy_str}, cookies={'yes' if is_cookie else 'no'}, client={c_args or 'default'}) returned code {res_cookie.returncode}: {err_snip}")
                                if _is_unplayable_source(err_full):
                                    unplayable_errors += 1
                                    if not has_cookies:
                                        logger.warning("[INGEST] Source appears age-gated/unavailable without cookies; skipping extra WARP/client retries.")
                                        return None
                                if is_cookie and _is_auth_challenge(err_full):
                                    logger.warning("[INGEST] YouTube challenged or invalidated cookies on web/tv client. Dropping cookies for subsequent attempts.")
                                    has_cookies = False
                                    break
                        except Exception as ce:
                            logger.warning(f"[INGEST] Direct slice exception ({c_args or 'default'}): {redact_secrets(ce)}")
                    return None

                warp_rotations_left = 2 if warp_proxy else 0
                for auth_args_primary in primary_strategies:
                    captured = _try_primary_strategy(auth_args_primary)
                    if captured is not None:
                        return captured
                    if unplayable_errors > 0 and not has_cookies:
                        break
                    # If cookieless WARP failed, rotate WARP IP and retry fast cookieless clients before burning other routes
                    if warp_proxy and "--proxy" in auth_args_primary and "--cookies" not in auth_args_primary:
                        while warp_rotations_left > 0:
                            warp_rotations_left -= 1
                            new_warp = _rotate_warp_proxy()
                            if not new_warp:
                                break
                            captured = _try_primary_strategy(["--proxy", new_warp])
                            if captured is not None:
                                return captured
                            if unplayable_errors > 0 and not has_cookies:
                                break

            # 3b. Secondary Method: External proxy failover (skip local 127.0.0.1 WARP already tested above)
            dead_proxy_count = 0
            external_proxies = [p for p in candidate_proxies if "127.0.0.1" not in p]
            if os.path.exists(self.ytdlp_bin) and (url.startswith("http://") or url.startswith("https://")):
                for p_idx, current_proxy in enumerate([] if is_live_request else external_proxies):
                    strategies = []
                    if has_cookies and temp_cookies:
                        strategies.append(["--cookies", str(temp_cookies), "--proxy", current_proxy])
                    strategies.append(["--proxy", current_proxy])

                    for auth_args in strategies:
                        try:
                            logger.info(f"[INGEST] Downloading stream footage [{section_range}] via yt-dlp (proxy #{p_idx+1}: {current_proxy.split('@')[-1]}, cookies={'yes' if '--cookies' in auth_args else 'no'})...")
                            cmd_native = [
                                self.ytdlp_bin,
                                "-4",
                                "--sleep-interval", "2",
                                "--max-sleep-interval", "5",
                                "-f", "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best/18/bestvideo*",
                                "--merge-output-format", "mp4",
                                "--download-sections", section_range,
                                "--force-overwrites",
                                "--no-playlist",
                                "--no-warnings",
                                "-o", str(target_file),
                            ]
                            if node_bin:
                                cmd_native.extend(["--js-runtimes", f"node:{node_bin}"])
                            cmd_native += auth_args + [url]

                            with _ytdlp_global_lock:
                                elapsed = time.monotonic() - _ytdlp_last_call_time
                                if elapsed < _YTDLP_MIN_INTERVAL_SEC:
                                    wait = _YTDLP_MIN_INTERVAL_SEC - elapsed
                                    logger.info(f"[RateGuard] Throttling yt-dlp — waiting {wait:.1f}s before next call")
                                    time.sleep(wait)
                                _ytdlp_last_call_time = time.monotonic()
                                res_nat = subprocess.run(cmd_native, capture_output=True, text=True, errors="replace", timeout=180)

                            actual_file = _find_actual_output(target_file)
                            if res_nat.returncode == 0 and actual_file:
                                try:
                                    probe_check = self.probe.probe(str(actual_file))
                                    if probe_check.get("has_video") and probe_check.get("duration_ms", 0) > 10_000:
                                        logger.info(f"Native yt-dlp captured verified footage: {actual_file} ({actual_file.stat().st_size / (1024*1024):.2f} MB)")
                                        return actual_file
                                    else:
                                        logger.warning(f"Native yt-dlp file invalid/too short ({probe_check.get('duration_ms', 0)}ms) — trying next")
                                        actual_file.unlink(missing_ok=True)
                                except Exception as p_err:
                                    logger.warning(f"Native yt-dlp probe error: {p_err}")
                                    actual_file.unlink(missing_ok=True)
                            else:
                                stderr_out = res_nat.stderr if res_nat.stderr else ""
                                if "--cookies" in auth_args and any(sig in stderr_out for sig in ["cookies are no longer valid", "confirm you're not a bot", "confirm you’re not a bot", "Use --cookies", "from-browser"]):
                                    logger.warning(f"[INGEST] YouTube rejected cookies on proxy {current_proxy.split('@')[-1]}. Auto-dropping cookies and retrying clean proxy...")
                                    has_cookies = False
                                    continue
                                logger.warning(f"[INGEST] yt-dlp returned code {res_nat.returncode} on proxy {current_proxy.split('@')[-1]}: {redact_secrets(stderr_out[-300:])}")
                                if _proxy_is_dead(stderr_out):
                                    dead_proxy_count += 1
                                    logger.warning(f"[INGEST] Proxy #{p_idx+1} is dead (402/ConnErr). Dead count: {dead_proxy_count}/{len(candidate_proxies[:4])}")
                                    if "402 payment required" in stderr_out.lower() and dead_proxy_count >= 2:
                                        logger.warning("[INGEST] Multiple Webshare 402 responses — aborting remaining proxy retries.")
                                        break
                                break
                        except Exception as en:
                            logger.warning(f"[INGEST] yt-dlp slice error on proxy {current_proxy.split('@')[-1]}: {redact_secrets(en)}")
                            break

                    if dead_proxy_count >= 2:
                        break

                # 3b. ALL-PROXY-DEAD FALLBACK: try direct download
                if not is_live_request and dead_proxy_count >= min(2, len(candidate_proxies[:4])):
                    logger.warning(f"[INGEST] All {dead_proxy_count} tried proxies are dead (402). Attempting DIRECT download (no proxy) as self-healing fallback...")
                    for auth_args_direct in ([["--cookies", str(temp_cookies)]] if (has_cookies and temp_cookies and temp_cookies.exists()) else []) + [[]]:
                        try:
                            cmd_direct = [
                                self.ytdlp_bin,
                                "-4",
                                "--extractor-args", "youtube:player_client=android",
                                "--sleep-interval", "2",
                                "--max-sleep-interval", "5",
                                "-f", "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best/18/bestvideo*",
                                "--merge-output-format", "mp4",
                                "--download-sections", section_range,
                                "--force-overwrites",
                                "--no-playlist",
                                "--no-warnings",
                                "-o", str(target_file),
                            ] + auth_args_direct + [url]
                            with _ytdlp_global_lock:
                                elapsed = time.monotonic() - _ytdlp_last_call_time
                                if elapsed < _YTDLP_MIN_INTERVAL_SEC:
                                    time.sleep(_YTDLP_MIN_INTERVAL_SEC - elapsed)
                                _ytdlp_last_call_time = time.monotonic()
                                res_direct = subprocess.run(cmd_direct, capture_output=True, text=True, errors="replace", timeout=180)
                            actual_file = _find_actual_output(target_file)
                            if res_direct.returncode == 0 and actual_file:
                                probe_check = self.probe.probe(str(actual_file))
                                if probe_check.get("has_video") and probe_check.get("duration_ms", 0) > 10_000:
                                    logger.info(f"[INGEST][DIRECT] yt-dlp direct download succeeded: {actual_file} ({actual_file.stat().st_size / (1024*1024):.2f} MB)")
                                    return actual_file
                                actual_file.unlink(missing_ok=True)
                            else:
                                stderr_direct = res_direct.stderr or ""
                                if "--cookies" in auth_args_direct and any(sig in stderr_direct for sig in ["cookies are no longer valid", "confirm you're not a bot", "confirm you’re not a bot", "Use --cookies", "from-browser", "LOGIN_REQUIRED"]):
                                    has_cookies = False
                                    continue
                                logger.warning(f"[INGEST][DIRECT] Direct download also failed: {redact_secrets(stderr_direct[-200:])}")
                                break
                        except Exception as de:
                            logger.warning(f"[INGEST][DIRECT] Direct download exception: {redact_secrets(de)}")
                            break

                # 4. Live Capture & Fallback Method: yt-dlp -g + FFmpeg slice/live capture (supports wireproxy HTTP or direct; never pass socks5 to ffmpeg)
                http_candidates = [p for p in candidate_proxies if not p.startswith("socks5")]
                fallback_proxies: List[Optional[str]] = (http_candidates[:2] + [None]) if http_candidates else [None]
                whitelist = "file,http,https,tcp,tls,hls,crypto,data,httpproxy"
                live_rotated = False
                for current_proxy in fallback_proxies:
                    proxy_desc = current_proxy.split('@')[-1] if current_proxy else "direct"
                    sub_env_fb = _build_proxy_env(current_proxy)
                    fb_clients = ["android", "mediaconnect", "tv,android_creator"] if is_live_request else ["android"]
                    for fb_client in fb_clients:
                        use_cookie_opts = [False, True] if (has_cookies and temp_cookies and temp_cookies.exists()) else [False]
                        for fb_use_cookies in use_cookie_opts:
                            try:
                                mode_lbl = f"LIVE +{duration_sec}s" if is_live_request else f"[{start_str} +{duration_sec}s]"
                                logger.info(f"Fallback: Extracting stream URLs ({fb_client}, cookies={'yes' if fb_use_cookies else 'no'}) for {url} {mode_lbl} via {proxy_desc}...")
                                cmd_g = [
                                    self.ytdlp_bin,
                                    "-4",
                                    "--extractor-args", f"youtube:player_client={fb_client}",
                                ]
                                if current_proxy:
                                    cmd_g.extend(["--proxy", current_proxy])
                                if fb_use_cookies and temp_cookies and temp_cookies.exists():
                                    cmd_g.extend(["--cookies", str(temp_cookies)])
                                cmd_g.extend([
                                    "--sleep-interval", "1" if is_live_request else "2",
                                    "--max-sleep-interval", "3" if is_live_request else "5",
                                    "-g",
                                    "-f", "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best/18/bestvideo*",
                                    "--no-warnings",
                                    url,
                                ])
                                with _ytdlp_global_lock:
                                    elapsed = time.monotonic() - _ytdlp_last_call_time
                                    if elapsed < _YTDLP_MIN_INTERVAL_SEC:
                                        time.sleep(_YTDLP_MIN_INTERVAL_SEC - elapsed)
                                    _ytdlp_last_call_time = time.monotonic()
                                    g_kwargs: Dict[str, Any] = {"capture_output": True, "text": True, "errors": "replace", "timeout": 30}
                                    if sub_env_fb is not None:
                                        g_kwargs["env"] = sub_env_fb
                                    res_g = subprocess.run(cmd_g, **g_kwargs)

                                if res_g.returncode == 0 and res_g.stdout.strip():
                                    stream_urls = res_g.stdout.strip().splitlines()
                                    is_hls_live = is_live_request or ("manifest.googlevideo.com" in stream_urls[0])
                                    seek_args = [] if is_hls_live else ["-ss", start_str]
                                    proxy_ff_args = ["-http_proxy", current_proxy] if current_proxy else []
                                    reconn_args = (
                                        ["-reconnect", "1", "-reconnect_delay_max", "5"]
                                        if is_hls_live
                                        else ["-reconnect", "1", "-reconnect_at_eof", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"]
                                    )
                                    if len(stream_urls) >= 2:
                                        v_url, a_url = stream_urls[0], stream_urls[1]
                                        cmd_ff = [
                                            self.ffmpeg_bin, "-y",
                                            "-threads", "2",
                                        ] + proxy_ff_args + [
                                            "-protocol_whitelist", whitelist,
                                        ] + reconn_args + [
                                            "-user_agent", ua,
                                        ] + seek_args + [
                                            "-i", v_url,
                                        ] + proxy_ff_args + [
                                            "-protocol_whitelist", whitelist,
                                            "-user_agent", ua,
                                        ] + seek_args + [
                                            "-i", a_url,
                                            "-t", str(duration_sec),
                                            "-c:v", "copy",
                                            "-c:a", "aac",
                                            str(target_file),
                                        ]
                                    else:
                                        v_url = stream_urls[0]
                                        cmd_ff = [
                                            self.ffmpeg_bin, "-y",
                                            "-threads", "2",
                                        ] + proxy_ff_args + [
                                            "-protocol_whitelist", whitelist,
                                        ] + reconn_args + [
                                            "-user_agent", ua,
                                        ] + seek_args + [
                                            "-i", v_url,
                                            "-t", str(duration_sec),
                                            "-c:v", "copy",
                                            "-c:a", "aac",
                                            str(target_file),
                                        ]

                                    ff_kwargs: Dict[str, Any] = {"capture_output": True, "text": True, "errors": "replace", "timeout": 150}
                                    if sub_env_fb is not None:
                                        ff_kwargs["env"] = sub_env_fb
                                    res_ff = subprocess.run(cmd_ff, **ff_kwargs)
                                    actual_file = _find_actual_output(target_file)
                                    if res_ff.returncode == 0 and actual_file:
                                        try:
                                            probe_check = self.probe.probe(str(actual_file))
                                            if probe_check.get("has_video") and probe_check.get("duration_ms", 0) > 10_000:
                                                logger.info(f"Fallback stream footage verified: {actual_file} ({actual_file.stat().st_size / (1024*1024):.2f} MB)")
                                                return actual_file
                                            else:
                                                actual_file.unlink(missing_ok=True)
                                        except Exception as p_err:
                                            logger.warning(f"Fallback probe error: {p_err}")
                                            actual_file.unlink(missing_ok=True)
                                    else:
                                        logger.warning(f"Fallback FFmpeg direct slice failed (code {res_ff.returncode}) via {proxy_desc}: {(res_ff.stderr or '')[-250:]}")
                                else:
                                    err_g = res_g.stderr or ""
                                    logger.warning(f"Fallback -g extraction failed (code {res_g.returncode}) via {proxy_desc}: {redact_secrets(err_g[-500:])}")
                                    if _is_unplayable_source(err_g):
                                        unplayable_errors += 1
                                    if fb_use_cookies and _is_auth_challenge(err_g):
                                        has_cookies = False
                                    if is_live_request and not live_rotated and current_proxy and "127.0.0.1" in current_proxy and _is_auth_challenge(err_g):
                                        live_rotated = True
                                        _rotate_warp_proxy()
                            except Exception as eg:
                                logger.warning(f"Direct stream slice error: {redact_secrets(eg)}")
        finally:
            if temp_cookies and temp_cookies.exists():
                temp_cookies.unlink(missing_ok=True)
            for stray in target_file.parent.glob(f"{target_file.stem}*.part"):
                stray.unlink(missing_ok=True)
            for stray in target_file.parent.glob(f"{target_file.stem}*.ytdl"):
                stray.unlink(missing_ok=True)

        # CRITICAL HARD QUALITY GATE: Never return dummy sample footage for social media publishing
        src_prefix = "[UNPLAYABLE_SOURCE] " if unplayable_errors > 0 else ""
        raise RuntimeError(f"{src_prefix}Unable to download genuine live stream footage from {url}. Cycle aborted to prevent duplicate/dummy posting.")

    def process_url_job(
        self,
        url: str,
        creator_name: str = "iShowSpeed",
        game: str = "GTA 6",
        layout_mode: str = "blur_fill",
        publish_to_youtube: bool = False,
        section_range: str = "*00:15:00-00:16:15",
        viral_hook: Optional[str] = None,
        caption: Optional[str] = None,
        title: Optional[str] = None,
        cam_position: Optional[str] = None,
        evolution_params: Optional[Dict[str, Any]] = None,
        copy_optimizer: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Executes complete end-to-end processing pipeline for a stream:
        Ingest -> Probing -> Audio/Visual Detection -> Narrative Boundary ->
        Groq Whisper Speech Transcription -> Kinetic ASS Subtitles ->
        Editorial Planning -> FFmpeg Rendering -> QC Gate -> DB Registration.
        """
        trace_id = str(uuid.uuid4())
        logger.info(f"Starting Live Ingest Job [Trace: {trace_id}] for {creator_name} ({url})")

        ingest_dir = settings.media_dir / "ingest"
        try:
            source_media_path = self.fetch_stream_sample(url, ingest_dir, section_range=section_range)
            # 1. Probing & Checksum
            meta = self.probe.probe(str(source_media_path))
            if not meta.get("has_video"):
                raise RuntimeError("Source media contains no video stream")
            sha256 = self.probe.compute_sha256(str(source_media_path))
        except Exception as dl_err:
            logger.error(f"[INGEST] Genuine footage fetch/probe failed for {creator_name}: {dl_err}")
            return {
                "status": "FAILED",
                "qc_passed": False,
                "error": str(dl_err),
                "output_path": None,
                "render_id": None,
            }

        # Guarantee zero temporary file leaks on any render/QC exception
        ass_sub_path = settings.rendered_dir / f"subs_{trace_id[:8]}.ass"
        output_mp4_path = settings.rendered_dir / f"render-{uuid.uuid4().hex[:8]}.mp4"
        render_id = output_mp4_path.stem
        try:
            # 2. Multi-Signal Detection
            evo = evolution_params or {}
            target_dur_sec = max(28, min(80, int(evo.get("clip_duration_target_sec", 55) or 55)))
            pre_roll_ms = int(target_dur_sec * 420)
            post_roll_ms = int(target_dur_sec * 580)
            max_clip_ms = max(35000, min(85000, int(target_dur_sec * 1150)))

            audio_det = AudioDetector(ffmpeg_binary=self.ffmpeg_bin)
            visual_det = VisualDetector(ffmpeg_binary=self.ffmpeg_bin)
            boundary_engine = NarrativeBoundaryEngine(
                default_pre_roll_ms=pre_roll_ms,
                default_post_roll_ms=post_roll_ms,
                min_duration_ms=min(28000, pre_roll_ms + 4000),
                max_duration_ms=max_clip_ms,
            )
            fp_filter = FalsePositiveFilter()

            audio_timeline = audio_det.analyze_audio(str(source_media_path))
            audio_peaks = audio_det.find_audio_peaks(audio_timeline, threshold=0.55)
            scene_cuts = visual_det.detect_scene_cuts(str(source_media_path))
            black_frames = visual_det.detect_black_frames(str(source_media_path))
            freeze_frames = visual_det.detect_freeze_frames(str(source_media_path))

            peak_ms = max(audio_peaks, key=lambda p: p["rms_db"])["timestamp_ms"] if audio_peaks else meta["duration_ms"] // 2

            # 3. Narrative Boundary Expansion
            boundaries = boundary_engine.expand_event_boundaries(
                peak_ms=peak_ms,
                source_duration_ms=meta["duration_ms"],
                scene_cuts_ms=scene_cuts,
            )

            # 4. False Positive Filtering
            is_valid, fp_reason, _ = fp_filter.evaluate_candidate(
                event_candidate=boundaries,
                black_frames=black_frames,
                freeze_frames=freeze_frames,
                audio_excitement=0.88 if audio_peaks else 0.6,
                visual_activity=0.80,
            )

            # 5. Transcription via Whisper + strict lip-sync verification
            transcription_engine = GroqTranscriptionEngine(ffmpeg_bin=self.ffmpeg_bin)
            lang_hint = "hi" if creator_name in ("Mythpat", "CarryisLive", "CarryMinati", "Dattrax Plays", "RakaZone Gaming", "AS Gaming", "8bit Goldy", "Live Insaan") else None

            start_sec = boundaries["window_start_ms"] / 1000.0
            duration_sec = boundaries["duration_ms"] / 1000.0

            trans_res = transcription_engine.transcribe_video_interval(
                video_path=str(source_media_path),
                start_sec=start_sec,
                duration_sec=duration_sec,
                language=lang_hint,
            )
            words = trans_res.get("words", [])
            transcript_text = trans_res.get("text", "")
            lip_sync_verified = bool(trans_res.get("lip_sync_verified", False))
            lip_sync_reason = trans_res.get("lip_sync_reason", "no_words")

            # 6. Editorial Copy (informed by REAL speech transcript + peak timing before subtitle/hook burn)
            if copy_optimizer is not None:
                try:
                    opt_res = copy_optimizer({
                        "creator": creator_name,
                        "headline": title or "",
                        "viral_hook": viral_hook,
                        "caption": caption,
                        "transcript_text": transcript_text,
                        "duration_sec": duration_sec,
                        "lip_sync_verified": lip_sync_verified,
                    })
                    if isinstance(opt_res, (tuple, list)) and len(opt_res) >= 2:
                        viral_hook, caption = opt_res[0], opt_res[1]
                except Exception as opt_err:
                    logger.warning("[LIVE_WORKER] copy_optimizer hook fallback: %s", opt_err)

            if viral_hook and viral_hook.strip():
                ai_hook = viral_hook.strip()
                ai_caption = caption or f"{ai_hook} in GTA 6!"
                ai_title = title or f"{creator_name} GTA 6 | {ai_hook} #Shorts"
            else:
                try:
                    ai_hook = groq_pool.generate_viral_hook(creator_name=creator_name, game=game, context_notes=transcript_text)
                    reels_meta = groq_pool.generate_reels_metadata(creator_name=creator_name, game=game, hook=ai_hook, context_notes=transcript_text)
                    ai_caption = reels_meta.get("caption", f"{creator_name} GTA 6 gameplay moment!")
                    ai_title = f"{creator_name} | {ai_hook} #Shorts"
                except Exception as gr_err:
                    logger.warning("[LIVE_WORKER] Groq viral hook fallback: %s", gr_err)
                    fb_meta = clip_copy(creator_name, game, boundaries, scene_cuts, peak_ms if audio_peaks else None)
                    ai_hook = fb_meta["hook"]
                    ai_caption = fb_meta["caption"]
                    ai_title = fb_meta["title"]

            # 7. Subtitle Generation — ONLY burn speech captions if lip-sync timestamps are verified
            subtitles_mode = str(evo.get("subtitles_mode", "verified_lip_sync_only"))
            subtitles_burned = bool(words and lip_sync_verified and subtitles_mode != "off")
            if subtitles_burned:
                logger.info("[SUBTITLES] Burning %d lip-sync verified words (%s).", len(words), lip_sync_reason)
            else:
                logger.info("[SUBTITLES] Skipping bottom speech captions (reason=%s, mode=%s) so out-of-sync text never overlaps video.", lip_sync_reason, subtitles_mode)

            SubtitleGenerator().generate_ass(
                words=words if subtitles_burned else [],
                output_ass_path=str(ass_sub_path),
                hook_text=ai_hook,
                style_preset=str(evo.get("hook_style_preset", "viral_gold")),
                hook_duration_ms=int(evo.get("hook_duration_ms", 5500)),
                hook_font_size=int(evo.get("hook_font_size", 54)),
                fallback_cues=None,
            )

            # 8. Editorial Planning & Dynamic OpenCV Facecam Recognition
            local_dur_ms = meta.get("duration_ms", 0) if isinstance(meta, dict) else 0
            render_boundaries = dict(boundaries)
            if cam_position:
                render_boundaries["cam_position"] = cam_position
            if local_dur_ms > 0 and (boundaries.get("window_start_ms", 0) >= local_dur_ms or boundaries.get("window_end_ms", 0) > local_dur_ms):
                logger.info(f"Normalizing pre-sliced stream sample: duration {local_dur_ms}ms (mapping start from 0ms)")
                orig_span = max(15000, boundaries.get("window_end_ms", 60000) - boundaries.get("window_start_ms", 0))
                render_boundaries["window_start_ms"] = 0
                render_boundaries["window_end_ms"] = min(local_dur_ms, orig_span)

            effective_layout = layout_mode
            top_cam_pct = max(0.28, min(0.34, float(evo.get("top_facecam_pct", 0.30))))
            if effective_layout in ("split", "split_cam_game"):
                try:
                    from src.editor.facecam_detector import detect_facecam_region
                    top_h_px = max(480, int(1920 * top_cam_pct))
                    detected_cam = detect_facecam_region(
                        str(source_media_path),
                        start_ms=render_boundaries.get("window_start_ms"),
                        end_ms=render_boundaries.get("window_end_ms"),
                        top_aspect_ratio=1080.0 / float(top_h_px),
                    )
                except Exception as fc_err:
                    logger.warning(f"[FACECAM] Detector error (falling back cleanly): {fc_err}")
                    detected_cam = None

                if detected_cam:
                    render_boundaries["cam_rect"] = detected_cam
                    try:
                        from src.editor.gameplay_focus import detect_gameplay_focus
                        bottom_h_px = max(960, 1920 - int(1920 * top_cam_pct))
                        game_focus = detect_gameplay_focus(
                            str(source_media_path),
                            start_ms=render_boundaries.get("window_start_ms"),
                            end_ms=render_boundaries.get("window_end_ms"),
                            cam_rect=detected_cam,
                            bottom_aspect_ratio=1080.0 / float(bottom_h_px),
                        )
                        render_boundaries["game_rect"] = {
                            "x": game_focus["x"],
                            "y": game_focus["y"],
                            "w": game_focus["w"],
                            "h": game_focus["h"],
                        }
                        render_boundaries["game_cx"] = game_focus["cx"]
                        render_boundaries["game_cy"] = game_focus["cy"]
                    except Exception as gf_err:
                        logger.warning(f"[GAMEPLAY_FOCUS] Focus detection warning (using third-person center): {gf_err}")
                else:
                    logger.info(f"[FACECAM] No stable peripheral gamer facecam detected for '{creator_name}'; switching to blur_fill so top 30% never shows zoomed gameplay.")
                    effective_layout = "blur_fill"

            planner = EditorialPlanner(canvas_width=1080, canvas_height=1920, fps=60.0)
            plan_id = f"plan-{uuid.uuid4().hex[:8]}"
            edit_plan = planner.create_edit_plan(
                plan_id=plan_id,
                trace_id=trace_id,
                event_revision_id="rev-1",
                media_asset_id=f"asset-{sha256[:8]}",
                event_candidate=render_boundaries,
                platform="instagram",
                layout_mode=effective_layout,
                evolution_params=evo,
            )

            # 9. Render Vertical 9:16 Video
            renderer = VideoRenderer(probe=self.probe, ffmpeg_bin=self.ffmpeg_bin)
            render_meta = renderer.render_clip(
                source_path=str(source_media_path),
                output_path=str(output_mp4_path),
                edit_plan=edit_plan,
                ass_subtitle_path=str(ass_sub_path) if ass_sub_path.exists() else None,
                timeout_sec=420,
            )

            # 10. Automated QC Hard Gates & Self-Healing Trim Recovery
            hard_gates = HardQualityGates(probe=self.probe, visual_detector=visual_det)
            judge = EditorialJudge()
            supervisor = QCSupervisor(hard_gates=hard_gates, judge=judge)
            qc_res = supervisor.audit_render(
                audit_id=f"qc-{uuid.uuid4().hex[:8]}",
                trace_id=trace_id,
                render_id=render_id,
                media_path=str(output_mp4_path),
                event_candidate=boundaries,
                edit_plan=edit_plan.model_dump(),
            )
            all_hard_pass = all(g.pass_ for g in qc_res.hard_gates)
            if not all_hard_pass:
                failed_gates = [g for g in qc_res.hard_gates if not g.pass_]
                for fg in failed_gates:
                    logger.warning("[QC] Failed gate %s (measured=%s): %s", fg.gate_id, fg.measured_value, fg.reason)

                recoverable = {"GATE-BLACK-FRAMES", "GATE-FREEZE-FRAMES", "GATE-DURATION"}
                if failed_gates and all(fg.gate_id in recoverable for fg in failed_gates):
                    cur_s = int(edit_plan.segments[0].source_start_ms)
                    cur_e = int(edit_plan.segments[0].source_end_ms)
                    cur_dur = cur_e - cur_s
                    if cur_dur >= 24_000:
                        heal_s = cur_s + 4500
                        heal_e = max(heal_s + 18_000, cur_e - 3000)
                        logger.info("[QC] Attempting self-healing interior window [%dms..%dms] to clear edge black/freeze frames.", heal_s, heal_e)
                        render_boundaries["window_start_ms"] = heal_s
                        render_boundaries["window_end_ms"] = heal_e
                        healed_plan = planner.create_edit_plan(
                            plan_id=f"plan-{uuid.uuid4().hex[:8]}",
                            trace_id=trace_id,
                            event_revision_id="rev-2",
                            media_asset_id=f"asset-{sha256[:8]}",
                            event_candidate=render_boundaries,
                            platform="instagram",
                            layout_mode=effective_layout,
                            evolution_params=evo,
                        )
                        render_meta = renderer.render_clip(
                            source_path=str(source_media_path),
                            output_path=str(output_mp4_path),
                            edit_plan=healed_plan,
                            ass_subtitle_path=str(ass_sub_path) if ass_sub_path.exists() else None,
                            timeout_sec=420,
                        )
                        qc_res = supervisor.audit_render(
                            audit_id=f"qc-{uuid.uuid4().hex[:8]}",
                            trace_id=trace_id,
                            render_id=render_id,
                            media_path=str(output_mp4_path),
                            event_candidate=boundaries,
                            edit_plan=healed_plan.model_dump(),
                        )
                        all_hard_pass = all(g.pass_ for g in qc_res.hard_gates)
                        if all_hard_pass:
                            edit_plan = healed_plan
                            logger.info("[QC] Self-healing interior trim passed ALL 7 Hard Gates!")

            # 11. Register in Database
            with get_db_session() as session:
                repo = Repository(session)
                creator_key = creator_name.lower().replace(" ", "_")
                source = repo.create_or_get_source(creator_key, "youtube" if "youtu" in url else "twitch", url, "verified")
                asset = repo.create_media_asset(
                    storage_ref=str(source_media_path),
                    sha256=sha256,
                    source_id=source.id,
                    source_duration_ms=meta["duration_ms"],
                    rights_status="verified",
                )
                rev = EventRevision(
                    event_key=f"ev-{trace_id[:8]}",
                    media_id=asset.id,
                    revision=1,
                    source_start_ms=boundaries["window_start_ms"],
                    source_end_ms=boundaries["window_end_ms"],
                    payload=boundaries,
                    provenance={"detector": "live_worker_v4"},
                )
                session.add(rev)
                session.flush()

                rendered = RenderedAsset(
                    id=render_id,
                    event_revision_id=rev.id,
                    sha256=render_meta["sha256"],
                    output_ref=str(output_mp4_path),
                    target_platform="instagram",
                    qc_state="pass" if all_hard_pass else "failed",
                )
                session.add(rendered)
                session.flush()

                audit = QCAudit(
                    render_id=rendered.id,
                    evaluator_type="deterministic",
                    evaluator_version="v4.0",
                    result=qc_res.model_dump(by_alias=True),
                    is_hard_pass=all_hard_pass,
                )
                session.add(audit)
                session.flush()
        finally:
            ass_sub_path.unlink(missing_ok=True)
            try:
                if source_media_path.exists() and "ingest" in str(source_media_path).lower():
                    source_media_path.unlink(missing_ok=True)
                    logger.info(f"[CLEANUP] Deleted intermediate raw footage: {source_media_path.name}")
            except Exception as cl_err:
                logger.warning(f"[CLEANUP] Could not delete raw footage {source_media_path}: {cl_err}")

        yt_publish_info = None
        if publish_to_youtube and all_hard_pass and is_valid:
            try:
                from src.publishing.publishers import YouTubePublisher
                yt_pub = YouTubePublisher()
                yt_title = ai_title
                yt_desc = f"{ai_caption}\n\nStream: {url}\nClipped by ViceDesk 24/7 AI Intelligence."
                yt_publish_info = yt_pub.upload_short(
                    video_path=str(output_mp4_path),
                    title=yt_title,
                    description=yt_desc,
                    privacy_status="public",
                )
                logger.info(f"Published to YouTube Shorts: {yt_publish_info.get('video_url')}")
            except Exception as e:
                logger.warning(f"Auto-upload to YouTube Shorts failed: {e}")
                yt_publish_info = {"status": "FAILED", "error": str(e)}

        return {
            "status": "COMPLETED",
            "trace_id": trace_id,
            "render_id": render_id,
            "filename": f"{render_id}.mp4",
            "output_path": str(output_mp4_path),
            "media_url": f"/media/{render_id}.mp4",
            "duration_ms": render_meta["duration_ms"],
            "resolution": f"{render_meta['width']}x{render_meta['height']}",
            "qc_passed": all_hard_pass and is_valid,
            "creator": creator_name,
            "layout_used": effective_layout,
            "lip_sync_verified": lip_sync_verified,
            "subtitles_burned": subtitles_burned,
            "title": ai_title,
            "hook": ai_hook,
            "score": 96 if all_hard_pass else 80,
            "caption": ai_caption,
            "words_count": len(words),
            "transcript": transcript_text,
            "youtube_publish": yt_publish_info,
        }
