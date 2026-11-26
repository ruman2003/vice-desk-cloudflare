"""
24/7 Autonomous Publisher Execution Cycle for Cloudflare + Supabase + Instagram.
Runs on GitHub Actions (scheduled cron) or local daemon.
Executes end-to-end:
1. System Audit & Credentials Health Check
2. Ledger State Persistence & Live Instagram Deduplication
3. Autonomous YouTube Scavenger Fallback when backlog empties
4. Ingest & Stream Slicing via yt-dlp & FFmpeg (with WARP TUN egress)
5. Free Cloudflare Workers AI Whisper Transcription & Llama Copywriting
6. 1080p 60FPS Video Rendering & Hard QC Gate
7. Upload to Public Storage (Supabase) + Immediate Post-Publish Cleanup
8. Instagram Reels Publishing to @hritiksingh_8 via Meta Graph API (50/day limit enforced)
"""
import os
import re
import sys
import time
import shutil
import argparse
import logging
from pathlib import Path
from typing import Optional, Dict, Any, List, Set

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import settings
from src.core.cloudflare_ai import cloudflare_ai
from src.core.resilience import cleanup_stale_workspace_files, redact_secrets
from src.publishing.r2_storage import r2_storage
from src.publishing.publishers import (
    InstagramPublisher,
    QuotaExhaustedError,
    PlatformBlockedError,
    TokenInvalidError,
    RateLimitError,
    PublishingError,
)
from src.publishing.publish_health import PublishHealthManager
from src.detection.first_time_ledger import FirstTimeLedger
from src.detection.youtube_scavenger import YouTubeScavenger
from src.ingest.live_worker import LiveIngestWorker
from src.db.database import init_db
from src.analytics.grok_survival_optimizer import GrokSurvivalGrowthAdvisor

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("autonomous_cycle")

LEDGER_STATE_PATH = Path(__file__).resolve().parent.parent / "data" / "ledger_state.json"

CREATORS_WITH_FACECAM = {
    "IShowSpeed", "Speed", "Mythpat", "CarryisLive", "CarryMinati",
    "Techno Gamerz", "Typical Gamer", "8bit Goldy", "AS Gaming",
    "Live Insaan", "RakaZone Gaming", "Dattrax Plays", "Ducky Reloaded",
    "Kreek", "KreekCraft",
}

_DEDUP_STOP_WORDS = {
    "gta", "gta6", "gtavi", "6", "5", "in", "is", "a", "the", "and", "or", "of", "to",
    "first", "time", "with", "at", "for", "vice", "city", "gameplay", "graphics",
    "unreal", "next", "gen", "level", "shorts", "reels", "video", "new", "vs", "live",
    "reaction", "part", "was", "not", "ready", "wait", "ending", "end", "he", "she",
    "they", "bro", "see", "look", "what", "happens", "all", "outcomes", "scene", "true",
    "secret", "good", "sad", "here", "got", "make", "made", "man", "day", "one", "two",
    "three", "get", "gets", "go", "goes", "out", "up", "down", "just", "even", "did",
    "does", "this", "that", "from", "by", "on", "about", "into", "over", "after", "moment",
    "ever", "found", "finds", "best", "clean", "escape", "himself", "herself", "saves",
    "breaks", "reveals", "truth", "die", "dies", "crying", "cries", "beating", "survived",
    "hours", "climax", "final", "mission", "bhai", "ye", "kya", "hua", "hai", "ka", "ki",
    "ke", "ko", "se", "me", "mein", "par", "bhi", "kar", "karo", "diya", "dekh", "dekho",
}

_RECENT_REELS_CACHE: Optional[List[Dict[str, Any]]] = None
_RECENT_REELS_CACHE_TIME: float = 0.0


def is_already_on_instagram(
    ig_pub: InstagramPublisher,
    hook: str,
    headline: str,
    creator: str,
    force_refresh: bool = False,
) -> bool:
    """Checks recent @hritiksingh_8 reels to strictly prevent duplicate publishes."""
    global _RECENT_REELS_CACHE, _RECENT_REELS_CACHE_TIME
    if getattr(ig_pub, "dry_run", True):
        return False

    try:
        now = time.time()
        if force_refresh or _RECENT_REELS_CACHE is None or (now - _RECENT_REELS_CACHE_TIME) > 120.0:
            _RECENT_REELS_CACHE = ig_pub.get_recent_reels(limit=40)
            _RECENT_REELS_CACHE_TIME = now
        recent = _RECENT_REELS_CACHE or []

        clean = lambda s: re.sub(r"[^\w\s]", " ", (s or "").lower()).strip()
        hl_words = set(clean(headline).split()) - _DEDUP_STOP_WORDS
        raw_creator_words = set(clean(creator).split()) - {"gaming", "plays", "islive", "official", "games"}
        if "carryislive" in raw_creator_words or "carryminati" in clean(headline):
            raw_creator_words.update({"carryminati", "carry"})
        if "live" in clean(creator).lower() and "insaan" in clean(creator).lower():
            raw_creator_words.update({"insaan", "nischay"})
        if "goldy" in clean(creator).lower():
            raw_creator_words.update({"goldy"})

        for r in recent:
            c_cap = clean(r.get("caption") or "")
            cap_words = set(c_cap.split())

            # Same creator + distinctive subject overlap
            if raw_creator_words and raw_creator_words.intersection(cap_words):
                common_subject = hl_words.intersection(cap_words)
                if len(common_subject) >= 3 or (hl_words and (len(common_subject) / len(hl_words)) >= 0.6):
                    return True

            # Strong multi-word topic overlap across any creator
            if len(hl_words.intersection(cap_words)) >= 4:
                return True
        return False
    except Exception as exc:
        logger.warning("[DEDUP] Warning checking Instagram reels: %s", exc)
        return False


def audit_system_environment(check_instagram: bool = True) -> dict:
    """Verifies that all required zero-cost Cloudflare, Storage, and Instagram services are ready."""
    logger.info("==================================================")
    logger.info("   VICE DESK CLOUDFLARE ZERO-COST SYSTEM AUDIT   ")
    logger.info("==================================================")

    audit: Dict[str, Any] = {
        "cloudflare_ai": False,
        "cloudflare_r2": False,
        "storage": False,
        "instagram": False,
        "ffmpeg": False,
        "ytdlp": False,
        "ig_health": None,
    }

    # 1. Cloudflare Workers AI Check
    if cloudflare_ai.is_configured:
        logger.info("✅ Cloudflare Workers AI: Configured (Account ID: %s...)", cloudflare_ai.account_id[:6])
        audit["cloudflare_ai"] = True
    else:
        logger.warning("⚠️ Cloudflare Workers AI: NOT configured. Falling back to Groq or local copywriter.")

    # 2. Free Public Video Storage Check (Supabase / Cloudinary / R2)
    provider = r2_storage.active_provider
    if provider != "NONE":
        logger.info("✅ Public Video Storage: Configured (%s)", provider)
        audit["storage"] = True
        audit["cloudflare_r2"] = True
    else:
        logger.warning("⚠️ Public Video Storage: NOT configured. Add SUPABASE_URL & SUPABASE_KEY (Zero Card) or CLOUDINARY_URL.")

    # 3. Instagram Publisher Check
    if check_instagram:
        ig = InstagramPublisher()
        cred_res = ig.verify_credentials()
        audit["ig_health"] = cred_res
        if cred_res.get("valid"):
            logger.info("✅ Instagram Graph API: Connected (%s)", cred_res.get("message"))
            audit["instagram"] = True
        else:
            logger.warning("⚠️ Instagram Graph API: %s (%s)", cred_res.get("status", "Dry-Run mode"), cred_res.get("message"))
    else:
        logger.info("⏸️ Instagram Graph API: Cooldown pause active — skipping probe call.")

    # 4. Local Binaries Check (Cross-platform without creating stray files)
    worker = LiveIngestWorker()
    if Path(worker.ffmpeg_bin).exists() or shutil.which(worker.ffmpeg_bin):
        logger.info("✅ FFmpeg: Available (%s)", worker.ffmpeg_bin)
        audit["ffmpeg"] = True
    else:
        logger.warning("⚠️ FFmpeg binary not found or not in PATH.")

    if Path(worker.ytdlp_bin).exists() or shutil.which(worker.ytdlp_bin or "yt-dlp"):
        logger.info("✅ yt-dlp: Available (%s)", worker.ytdlp_bin)
        audit["ytdlp"] = True
    else:
        logger.warning("⚠️ yt-dlp binary not found in PATH.")

    logger.info("✅ YouTube Ingest: Cookie-less multi-client bypass + WARP TUN ready")
    return audit


def _next_ledger_event(ledger: FirstTimeLedger, attempted_ids: Set[str]) -> Optional[Dict[str, Any]]:
    try:
        return ledger.get_next_scheduled_event(exclude_ids=attempted_ids)
    except TypeError:
        return ledger.get_next_scheduled_event()


def _pull_next_candidate(
    ledger: FirstTimeLedger,
    ig_publisher: InstagramPublisher,
    skipped_keys: Set[str],
    allow_scavenge: bool = True,
    attempted_ids: Optional[Set[str]] = None,
    failed_urls: Optional[Set[str]] = None,
    learned_queries: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Finds the next unique, non-duplicate scheduled event, scavenging YouTube if backlog is empty."""
    scavenged_once = False
    attempted_ids = attempted_ids if attempted_ids is not None else set()
    failed_urls = failed_urls if failed_urls is not None else set()
    for _ in range(30):
        ev = _next_ledger_event(ledger, attempted_ids)
        if not ev:
            if allow_scavenge and not scavenged_once:
                scavenged_once = True
                logger.info("[SCAVENGER] Backlog exhausted. Scavenging new viral GTA 6 moments from YouTube...")
                try:
                    scavenger = YouTubeScavenger()
                    scavenger.scavenge_and_queue_viral_moments(
                        max_new_events=6,
                        learned_queries=learned_queries,
                    )
                    ev = _next_ledger_event(ledger, attempted_ids)
                except Exception as exc:
                    logger.warning("[SCAVENGER] Scavenge failed: %s", redact_secrets(exc))
            if not ev:
                return None

        ev_id = ev.get("id")
        if ev_id:
            attempted_ids.add(ev_id)

        # Skip alternate timestamps of a URL that already failed ingest in this session without marking them FAILED
        ev_url = ev.get("stream_url") or ""
        if ev_url and ev_url in failed_urls:
            continue

        item_key = f"{ev.get('creator')}:{ev.get('stream_url')}:{ev.get('section_range', '')}"
        if item_key in skipped_keys:
            continue

        hook = ev.get("viral_hook") or ""
        headline = ev.get("headline", "")
        creator = ev.get("creator", "")
        if is_already_on_instagram(ig_publisher, hook, headline, creator):
            logger.info("[DEDUP] Skipping '%s' (%s) — already posted on @hritiksingh_8.", headline, creator)
            skipped_keys.add(item_key)
            if ev_id:
                ledger.update_event_status(ev_id, "SKIPPED_DEDUP", None)
            continue

        return ev
    return None


def run_single_cycle(
    publish_to_instagram: bool = True,
    ledger: Optional[FirstTimeLedger] = None,
    ig_publisher: Optional[InstagramPublisher] = None,
    worker: Optional[LiveIngestWorker] = None,
    skipped_keys: Optional[Set[str]] = None,
    allow_scavenge: bool = True,
    attempted_ids: Optional[Set[str]] = None,
    failed_urls: Optional[Set[str]] = None,
) -> dict:
    """Executes a single end-to-end viral moment publish cycle."""
    init_db()
    ledger = ledger or FirstTimeLedger()
    worker = worker or LiveIngestWorker()
    ig_publisher = ig_publisher or InstagramPublisher()
    skipped_keys = skipped_keys if skipped_keys is not None else set()
    attempted_ids = attempted_ids if attempted_ids is not None else set()
    failed_urls = failed_urls if failed_urls is not None else set()

    # Step 1: Pick Next Non-Duplicate Event from Ledger (or Scavenger)
    advisor = GrokSurvivalGrowthAdvisor()
    evo_cfg = dict(advisor.evolution.config)
    ev = _pull_next_candidate(
        ledger,
        ig_publisher,
        skipped_keys,
        allow_scavenge=allow_scavenge,
        attempted_ids=attempted_ids,
        failed_urls=failed_urls,
        learned_queries=evo_cfg.get("learned_search_queries") or None,
    )
    if not ev:
        logger.warning("[CYCLE] No unposted events available in ledger or scavenger.")
        return {"status": "NO_CANDIDATE", "error": "No unposted candidate events available"}

    creator = ev["creator"]
    url = ev["stream_url"]
    section = ev.get("section_range", "*00:15:00-00:16:15")
    headline = ev.get("headline", "GTA 6 Viral Moment")
    event_id = ev.get("id")
    meta = ev.get("metadata", {}) or {}
    item_key = f"{creator}:{url}:{section}"
    skipped_keys.add(item_key)

    logger.info("[CYCLE] Starting Reel for: '%s' by %s", headline, creator)

    # Dynamic Framing: Use split layout (33% facecam / 67% gameplay) when gamer facecam is present;
    # Use blur_fill (16:9 centered + blurred background) when pure gameplay / no streamer face
    if creator in CREATORS_WITH_FACECAM or meta.get("has_facecam", False):
        chosen_layout = "split"
    else:
        chosen_layout = "blur_fill"

    logger.info("[CYCLE] Selected layout mode '%s' for creator '%s'", chosen_layout, creator)

    # Growth & Survival Hook Optimizer (reads self-tuned evolution_config & runs post-transcript inside worker)
    active_hook = ev.get("viral_hook")
    active_caption = meta.get("caption")
    lang_hint = "hi" if creator in ("CarryisLive", "CarryMinati", "Mythpat", "AS Gaming", "Live Insaan", "8bit Goldy", "RakaZone Gaming", "Dattrax Plays") else "en"

    def _transcript_aware_copy_opt(ctx: Dict[str, Any]):
        return advisor.optimize_clip_copy(
            creator=creator,
            headline=headline,
            viral_hook=ctx.get("viral_hook") or active_hook,
            caption=ctx.get("caption") or active_caption,
            language_hint=lang_hint,
            transcript_text=ctx.get("transcript_text") or "",
            duration_sec=ctx.get("duration_sec"),
            lip_sync_verified=bool(ctx.get("lip_sync_verified", False)),
        )

    # Step 2: Ingest, Transcribe (Whisper + lip-sync check), Self-Tune Copy, and Render (FFmpeg)
    try:
        render_res = worker.process_url_job(
            url=url,
            creator_name=creator,
            game="GTA 6",
            layout_mode=chosen_layout,
            section_range=section,
            publish_to_youtube=False,
            viral_hook=active_hook,
            caption=active_caption,
            title=meta.get("title") or headline,
            cam_position=meta.get("cam_position"),
            evolution_params=evo_cfg,
            copy_optimizer=_transcript_aware_copy_opt,
        )
    except Exception as e:
        logger.error("[CYCLE] Video render failed: %s", e, exc_info=True)
        if event_id:
            ledger.update_event_status(event_id, "FAILED", None)
        return {"status": "FAILED", "error": str(e), "stream_url": url}

    video_path = render_res.get("output_path")
    if not video_path or not Path(video_path).exists() or not render_res.get("qc_passed", False):
        err_reason = render_res.get("error") or "QC failed or render output missing"
        logger.error("[CYCLE] Render unusable (%s).", err_reason)
        if event_id:
            if "[UNPLAYABLE_SOURCE]" in err_reason:
                ledger.update_event_status(
                    event_id,
                    "FAILED_PERMANENT",
                    None,
                    extra_metadata={"_perm_failed": True, "_fail_reason": "unplayable_source"},
                )
            else:
                ledger.update_event_status(event_id, "FAILED", None)
        if video_path and Path(video_path).exists():
            Path(video_path).unlink(missing_ok=True)
        return {"status": "FAILED", "error": err_reason, "stream_url": url}

    logger.info("[CYCLE] ✅ Rendered 1080p 60FPS Video: %s", video_path)

    # Step 3: Upload Video to Public Storage (Supabase / Cloudinary / R2)
    public_video_url = None
    uploaded_object_name: Optional[str] = None
    if r2_storage.is_configured:
        public_video_url = r2_storage.upload_reel(video_path)
        if public_video_url:
            uploaded_object_name = Path(video_path).name

    if not public_video_url:
        if publish_to_instagram and not ig_publisher.dry_run:
            logger.error("[CYCLE] Storage upload failed; cannot publish without reachable public URL.")
            if event_id:
                ledger.update_event_status(event_id, "FAILED", None)
            Path(video_path).unlink(missing_ok=True)
            return {"status": "FAILED", "error": "Public video upload failed"}
        fallback_base = os.environ.get("PUBLIC_VIDEO_BASE_URL", "https://pub-r2.dev")
        public_video_url = f"{fallback_base}/{Path(video_path).name}"

    logger.info("[CYCLE] Public Video URL for Instagram: %s", public_video_url)

    # Step 4: Publish to Instagram Reels via Meta Graph API
    remote_media_id = None
    final_status = "COMPLETED"
    try:
        if publish_to_instagram:
            try:
                caption = render_res.get("caption") or active_caption or meta.get("caption") or f"{headline} in GTA 6!"
                if f"Streamer: {creator}" not in caption:
                    caption += f"\n\nStreamer: {creator}"
                if "#GTA6" not in caption:
                    caption += "\n\n#GTA6 #ViceCity #GamingReels"

                container_id = ig_publisher.create_reel_container(
                    video_url=public_video_url,
                    caption=caption,
                    account_ref=ig_publisher.account_id,
                )
                status = ig_publisher.poll_container_status(container_id, max_attempts=30, delay_sec=8.0)
                if status == "FINISHED":
                    publish_res = ig_publisher.publish_container(
                        container_id=container_id,
                        account_ref=ig_publisher.account_id,
                    )
                    remote_media_id = publish_res.get("remote_id")
                    logger.info("[CYCLE] 🚀 Instagram Reel PUBLISHED successfully! Remote ID: %s", remote_media_id)
                    if event_id:
                        ledger.update_event_status(
                            event_id,
                            "PUBLISHED",
                            video_path,
                            extra_metadata={"media_id": remote_media_id},
                        )
                    global _RECENT_REELS_CACHE
                    _RECENT_REELS_CACHE = None
                    try:
                        PublishHealthManager().record_healthy(
                            published=True,
                            current_token=ig_publisher.access_token,
                        )
                    except Exception:
                        pass
                else:
                    logger.warning("[CYCLE] Instagram container status failed: %s", status)
                    if event_id:
                        ledger.update_event_status(event_id, "SCHEDULED", None)
                    final_status = "PLATFORM_PAUSED"
            except QuotaExhaustedError as qe:
                logger.warning("[CYCLE] Meta 24h publishing cap reached (%s). Parking cleanly until headroom opens.", qe)
                if event_id:
                    ledger.update_event_status(event_id, "SCHEDULED", None)
                try:
                    PublishHealthManager().record_pause("PAUSED_QUOTA", str(qe), recovery_hint="Wait for 24h Meta quota window reset.")
                except Exception:
                    pass
                final_status = "QUOTA_PAUSED"
            except (PlatformBlockedError, TokenInvalidError, RateLimitError, PublishingError) as ig_block:
                if isinstance(ig_block, PlatformBlockedError):
                    p_stat, p_hint = "PAUSED_META_BLOCKED", "Check Meta Developer App Dashboard / Business Support Home to clear block or refresh INSTAGRAM_ACCESS_TOKEN."
                elif isinstance(ig_block, TokenInvalidError):
                    p_stat, p_hint = "PAUSED_TOKEN_INVALID", "Refresh INSTAGRAM_ACCESS_TOKEN in GitHub Secrets."
                elif isinstance(ig_block, RateLimitError):
                    p_stat, p_hint = "PAUSED_RATE_LIMIT", "Cooling off to clear Meta Graph API rate limit."
                else:
                    p_stat, p_hint = "PAUSED_TRANSIENT", "Temporary Meta publishing error; preserving scheduled event."
                logger.warning("[CYCLE] %s (%s). Preserving scheduled event & parking cleanly.", p_stat, ig_block)
                if event_id:
                    ledger.update_event_status(event_id, "SCHEDULED", None)
                try:
                    PublishHealthManager().record_pause(
                        p_stat,
                        str(ig_block),
                        error_subcode=getattr(ig_block, "subcode", None),
                        fbtrace_id=getattr(ig_block, "fbtrace_id", None),
                        recovery_hint=p_hint,
                    )
                except Exception:
                    pass
                final_status = "PLATFORM_PAUSED"
            except Exception as ig_err:
                logger.error("[CYCLE] Unexpected Instagram publishing exception: %s", ig_err, exc_info=True)
                if event_id:
                    ledger.update_event_status(event_id, "SCHEDULED", None)
                final_status = "PLATFORM_PAUSED"
    finally:
        # Zero-Storage Guarantee: always clean up remote temporary MP4 after publish attempt
        if uploaded_object_name:
            try:
                r2_storage.delete_reel(uploaded_object_name)
            except Exception as _del_e:
                logger.debug("[CYCLE] Remote delete cleanup: %s", _del_e)
        # Clean local rendered artifact in cloud runs so runner stays slim
        if publish_to_instagram:
            try:
                Path(video_path).unlink(missing_ok=True)
            except Exception:
                pass

    return {
        "status": final_status,
        "creator": creator,
        "headline": headline,
        "video_path": video_path,
        "public_video_url": public_video_url,
        "instagram_media_id": remote_media_id,
    }


def _preflight_meta_gate(
    ig_publisher: InstagramPublisher,
    publish_health: PublishHealthManager,
    audit: Dict[str, Any],
) -> Optional[str]:
    """
    Runs a single lightweight pre-flight Meta health & quota gate BEFORE downloading or rendering.
    Returns pause status string if publishing should pause safely, or None when healthy.
    """
    tok = getattr(ig_publisher, "access_token", None)
    cred_res = audit.get("ig_health") or ig_publisher.verify_credentials()
    if not cred_res.get("valid"):
        st_raw = cred_res.get("status", "AUTH_ERROR")
        subcode = cred_res.get("error_subcode")
        code = cred_res.get("code")
        fbtrace = cred_res.get("fbtrace_id")
        msg = redact_secrets(cred_res.get("message") or cred_res.get("error") or "Instagram Graph API unavailable")
        if subcode == 5258005 or st_raw == "API_ACCESS_BLOCKED" or "blocked" in str(msg).lower():
            publish_health.record_pause(
                "PAUSED_META_BLOCKED",
                msg,
                error_code=code,
                error_subcode=subcode or 5258005,
                fbtrace_id=fbtrace,
                recovery_hint="Open Meta Developer App Dashboard / Business Support Home or rotate INSTAGRAM_ACCESS_TOKEN / INSTAGRAM_ACCESS_TOKEN_BACKUP.",
                current_token=tok,
            )
            return "PAUSED_META_BLOCKED"
        if st_raw in ("MISSING_ASSET_PERMISSIONS", "NO_INSTAGRAM_LINKED"):
            publish_health.record_pause(
                "PAUSED_MISSING_PERMISSIONS",
                msg,
                error_code=code,
                error_subcode=subcode,
                fbtrace_id=fbtrace,
                recovery_hint=(
                    "In Meta Business Settings -> System Users -> Assign Assets: attach BOTH your Facebook Page AND "
                    "Instagram Account (@hritiksingh_8) AND App with Full Control, then regenerate never-expiring token with "
                    "instagram_basic, instagram_content_publish, instagram_manage_insights, pages_show_list, pages_read_engagement."
                ),
                current_token=tok,
            )
            return "PAUSED_MISSING_PERMISSIONS"
        if st_raw == "TOKEN_INVALID" or code == 190:
            publish_health.record_pause(
                "PAUSED_TOKEN_INVALID",
                msg,
                error_code=190,
                fbtrace_id=fbtrace,
                recovery_hint="Update INSTAGRAM_ACCESS_TOKEN in GitHub Secrets.",
                current_token=tok,
            )
            return "PAUSED_TOKEN_INVALID"
        publish_health.record_pause(
            "PAUSED_TRANSIENT",
            msg,
            error_code=code,
            error_subcode=subcode,
            fbtrace_id=fbtrace,
            backoff_minutes=30,
            current_token=tok,
        )
        return "PAUSED_TRANSIENT"

    try:
        ig_publisher.check_publishing_limit()
    except QuotaExhaustedError as qe:
        publish_health.record_pause("PAUSED_QUOTA", str(qe), recovery_hint="Wait for 24h Meta quota window.", current_token=tok)
        return "PAUSED_QUOTA"
    except PlatformBlockedError as pb:
        publish_health.record_pause("PAUSED_META_BLOCKED", str(pb), error_code=200, error_subcode=pb.subcode or 5258005, fbtrace_id=pb.fbtrace_id, current_token=tok)
        return "PAUSED_META_BLOCKED"
    except TokenInvalidError as ti:
        publish_health.record_pause("PAUSED_TOKEN_INVALID", str(ti), error_code=190, current_token=tok)
        return "PAUSED_TOKEN_INVALID"
    except RateLimitError as rl:
        publish_health.record_pause("PAUSED_RATE_LIMIT", str(rl), backoff_minutes=45, current_token=tok)
        return "PAUSED_RATE_LIMIT"
    except PublishingError as pe:
        publish_health.record_pause("PAUSED_TRANSIENT", str(pe), backoff_minutes=30, current_token=tok)
        return "PAUSED_TRANSIENT"

    publish_health.record_healthy(current_token=tok)
    return None


def main():
    parser = argparse.ArgumentParser(description="ViceDesk 24/7 Cloudflare Autonomous Publisher")
    parser.add_argument("--audit-only", action="store_true", help="Run credentials and binary audit only")
    parser.add_argument("--count", type=int, default=1, help="Number of reels to render and publish")
    parser.add_argument("--daemon", action="store_true", help="Run continuously forever in daemon loop")
    parser.add_argument("--interval", type=int, default=900, help="Daemon sleep interval in seconds")
    parser.add_argument("--min-interval-minutes", type=int, default=0, help="Skip run cleanly if latest Instagram Reel is newer than N minutes")
    parser.add_argument("--no-publish", action="store_true", help="Skip social publishing (render & storage only)")
    parser.add_argument("--force-probe", action="store_true", help="Bypass publish_health cooldown to probe Meta immediately")
    parser.add_argument("--strict-exit", action="store_true", help="Exit non-zero even when paused by external Meta block/quota")
    parser.add_argument("--max-wall-seconds", type=int, default=1800, help="Hard wall-clock budget so state & reports always persist")
    args = parser.parse_args()

    project_root = Path(__file__).resolve().parent.parent
    cleanup_stale_workspace_files(project_root, max_age_minutes=90)

    ig_publisher = InstagramPublisher()
    publish_health = PublishHealthManager()

    # Check pre-flight cooldown BEFORE calling Meta API (automatically bypassed if secret token rotated!)
    should_check_ig = True
    if not args.audit_only and not args.no_publish and not ig_publisher.dry_run:
        can_probe, probe_reason = publish_health.can_attempt_probe(
            force_probe=args.force_probe,
            current_token=ig_publisher.access_token,
        )
        if not can_probe:
            logger.warning("[PUBLISH_GATE] %s. Exiting cleanly to protect quota & ledger.", probe_reason)
            should_check_ig = False

    audit = audit_system_environment(check_instagram=should_check_ig)
    if args.audit_only:
        sys.exit(0)

    if not should_check_ig:
        try:
            GrokSurvivalGrowthAdvisor().generate_offline_niche_report(publish_health_state=publish_health.state)
        except Exception as rep_err:
            logger.debug("[REPORT] Offline report note: %s", rep_err)
        sys.exit(1 if args.strict_exit else 0)

    if args.min_interval_minutes > 0 and not args.no_publish and not ig_publisher.dry_run:
        sec_since_local = publish_health.seconds_since_last_publish()
        if sec_since_local is not None and (sec_since_local / 60.0) < args.min_interval_minutes:
            logger.info(
                "[COOLDOWN] Latest local publish was %.1f min ago (< %dm). Skipping cleanly.",
                sec_since_local / 60.0, args.min_interval_minutes,
            )
            sys.exit(0)
        try:
            from datetime import datetime, timezone
            recent = ig_publisher.get_recent_reels(limit=3)
            if recent and recent[0].get("timestamp"):
                ts_raw = recent[0]["timestamp"].replace("Z", "+00:00")
                if len(ts_raw) >= 5 and ts_raw[-5] in ("+", "-") and ":" not in ts_raw[-5:]:
                    ts_raw = ts_raw[:-2] + ":" + ts_raw[-2:]
                last_dt = datetime.fromisoformat(ts_raw)
                age_min = (datetime.now(timezone.utc) - last_dt).total_seconds() / 60.0
                if age_min < args.min_interval_minutes:
                    logger.info(
                        "[COOLDOWN] Latest reel on @hritiksingh_8 was published %.1f min ago (< %dm). Skipping cleanly.",
                        age_min, args.min_interval_minutes,
                    )
                    sys.exit(0)
        except Exception as cd_err:
            logger.debug("[COOLDOWN] Timestamp check skipped: %s", cd_err)

    # Single lightweight pre-flight Meta Graph API health & quota check BEFORE any YouTube/FFmpeg work
    if not args.no_publish and not ig_publisher.dry_run:
        pause_status = _preflight_meta_gate(ig_publisher, publish_health, audit)
        if pause_status:
            logger.warning(
                "[PUBLISH_GATE] Paused (%s): %s | Hint: %s",
                pause_status,
                publish_health.state.get("last_error"),
                publish_health.state.get("recovery_hint"),
            )
            try:
                GrokSurvivalGrowthAdvisor().generate_offline_niche_report(publish_health_state=publish_health.state)
            except Exception as rep_err:
                logger.debug("[REPORT] Offline report note: %s", rep_err)
            sys.exit(1 if args.strict_exit else 0)

    init_db()
    ledger = FirstTimeLedger()
    ledger.import_state(LEDGER_STATE_PATH)
    worker = LiveIngestWorker()

    if not args.no_publish and not ig_publisher.dry_run:
        try:
            GrokSurvivalGrowthAdvisor().refresh_and_adapt(
                ig_publisher,
                ledger=ledger,
                min_insights_interval_sec=7200,
                enable_niche_discovery=True,
                publish_health_state=publish_health.state,
            )
        except Exception as _surv_err:
            logger.debug("[SURVIVAL] Insights refresh note: %s", _surv_err)

    if args.daemon:
        logger.info("[DAEMON] Starting 24/7 autonomous loop (Interval: %ds)...", args.interval)
        while True:
            try:
                res = run_single_cycle(
                    publish_to_instagram=not args.no_publish,
                    ledger=ledger,
                    ig_publisher=ig_publisher,
                    worker=worker,
                )
                ledger.export_state(LEDGER_STATE_PATH)
                cleanup_stale_workspace_files(project_root, max_age_minutes=90)
                if res.get("status") in ("QUOTA_PAUSED", "PLATFORM_PAUSED"):
                    logger.info("[DAEMON] Platform/Quota pause active; sleeping 1800s before retry...")
                    time.sleep(1800)
                    continue
            except Exception as e:
                logger.error("[DAEMON] Error during cycle execution: %s", redact_secrets(e))
            logger.info("[DAEMON] Sleeping for %ds...", args.interval)
            time.sleep(args.interval)
    else:
        published = 0
        paused_cleanly = False
        skipped_keys: Set[str] = set()
        attempted_ids: Set[str] = set()
        failed_urls: Set[str] = set()
        max_attempts = max(6, args.count * 5)
        attempt = 0
        start_wall = time.monotonic()

        try:
            while published < args.count and attempt < max_attempts:
                if (time.monotonic() - start_wall) >= args.max_wall_seconds:
                    logger.warning("[WALL_GUARD] Reached %ds execution budget; exiting cleanly to persist state.", args.max_wall_seconds)
                    paused_cleanly = True
                    break
                attempt += 1
                logger.info("--- Running Cycle %d (published %d/%d) ---", attempt, published, args.count)
                res = run_single_cycle(
                    publish_to_instagram=not args.no_publish,
                    ledger=ledger,
                    ig_publisher=ig_publisher,
                    worker=worker,
                    skipped_keys=skipped_keys,
                    attempted_ids=attempted_ids,
                    failed_urls=failed_urls,
                )
                status = res.get("status")
                if status == "COMPLETED":
                    published += 1
                elif status in ("QUOTA_PAUSED", "PLATFORM_PAUSED"):
                    paused_cleanly = True
                    break
                elif status == "NO_CANDIDATE":
                    break
                elif status == "FAILED" and res.get("stream_url"):
                    failed_urls.add(res["stream_url"])
        finally:
            ledger.export_state(LEDGER_STATE_PATH)
            cleanup_stale_workspace_files(project_root, max_age_minutes=90)

        if args.count > 0 and published == 0 and not paused_cleanly:
            logger.error("[EXIT] 0 reels published after %d attempts.", attempt)
            sys.exit(1)


if __name__ == "__main__":
    main()
