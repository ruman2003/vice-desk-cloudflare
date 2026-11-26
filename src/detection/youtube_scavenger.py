"""
YouTube Real-Time Scavenger & Discovery Engine (A04_SCAVENGER).
Powered by 2 Dedicated Groq Scout Brains (EXTRA_GROQ_SCOUT_KEY_1 & 2).
Autonomously searches across YouTube 24/7 for:
1. Newly started GTA 6 live streams (IShowSpeed, CarryisLive, Typical Gamer, etc.)
2. High-curiosity explorations (Vice City Airport, secret underground bunkers, hidden islands)
3. Crazy physics & 5-star police chases (tank warfare, tire blowout sparks, alligator ambushes)
4. Longer narrative clips (60s to 85s) that maximize watch-time and trigger the YouTube & Instagram algorithm.
"""
import os
import json
import logging
import subprocess
import shutil
from pathlib import Path
from typing import List, Dict, Any, Optional
from datetime import datetime, timezone

from src.detection.stream_scout_agent import StreamScoutAgent
from src.detection.first_time_ledger import FirstTimeLedger
from src.analytics.niche_intelligence import extract_heatmap_peak_sec
from src.core.resilience import redact_secrets

logger = logging.getLogger("youtube_scavenger")

SEARCH_TOPICS = [
    {"query": "IShowSpeed GTA 6 live", "category": "SPEED_LIVE_HIGHLIGHT", "priority": 92},
    {"query": "IShowSpeed GTA 6 highest views stream", "category": "SPEED_STREAM_HIGHLIGHT", "priority": 90},
    {"query": "GTA 6 live stream gamers reaction", "category": "LIVE_STREAM_REACTION", "priority": 88},
    {"query": "CarryMinati CarryisLive GTA 6 gameplay", "category": "CARRY_VICE_CITY", "priority": 86},
    {"query": "Mythpat Live Insaan GTA 6 gameplay", "category": "INDIAN_GAMER_GTA6", "priority": 84},
    {"query": "Typical Gamer GTA 6 crazy stunts physics", "category": "VEHICLE_PHYSICS", "priority": 80},
    {"query": "GTA 6 ending emotional scene Lucia Jason", "category": "EMOTIONAL_STORY_ENDING", "priority": 76},
    {"query": "GTA 6 5 star wanted military police chase", "category": "5_STAR_POLICE", "priority": 74},
]

_FACECAM_HINTS = (
    "ishowspeed", "speed", "carry", "mythpat", "insaan", "typical gamer",
    "techno gamerz", "goldy", "as gaming", "rakazone", "dattrax", "ducky", "kreek", "kai cenat",
)


class YouTubeScavenger:
    """
    Autonomous scavenger that mines YouTube for the freshest LIVE streams and
    highest-view GTA 6 videos, ranks them by live status + views, and queues them.
    """

    def __init__(self, ytdlp_bin: Optional[str] = None):
        self.ytdlp_bin = ytdlp_bin or shutil.which("yt-dlp") or "yt-dlp"
        self.scout_agent = StreamScoutAgent()
        self.ledger = FirstTimeLedger()
        self.last_scavenge_time: Optional[datetime] = None

    @staticmethod
    def _proxy_config() -> tuple[Optional[str], Optional[Dict[str, str]]]:
        try:
            from src.ingest.live_worker import get_candidate_proxies
            http_proxies = [p for p in get_candidate_proxies() if p.startswith(("http://", "https://"))]
            if http_proxies:
                p = http_proxies[0]
                env = os.environ.copy()
                env["HTTP_PROXY"] = p
                env["HTTPS_PROXY"] = p
                env["http_proxy"] = p
                env["https_proxy"] = p
                return p, env
        except Exception:
            pass
        return None, None

    def search_topic(self, query: str, limit: int = 6) -> List[Dict[str, Any]]:
        """
        Executes cookie-less flat playlist search via yt-dlp (routed through wireproxy
        when active) across multi-client fallbacks to discover active live streams and high-view GTA 6 videos.
        """
        proxy_url, sub_env = self._proxy_config()
        results: List[Dict[str, Any]] = []
        for client_arg in ("android", "mediaconnect", "ios"):
            cmd = [
                self.ytdlp_bin,
                f"ytsearch{limit}:{query}",
                "--extractor-args", f"youtube:player_client={client_arg}",
                "--dump-json",
                "--flat-playlist",
                "--no-warnings",
            ]
            if proxy_url:
                cmd.extend(["--proxy", proxy_url])

            try:
                run_kw: Dict[str, Any] = {"capture_output": True, "text": True, "errors": "replace", "timeout": 25}
                if sub_env is not None:
                    run_kw["env"] = sub_env
                res = subprocess.run(cmd, **run_kw)
                if res.returncode == 0 and res.stdout.strip():
                    for line in res.stdout.strip().splitlines():
                        if not line.strip():
                            continue
                        try:
                            data = json.loads(line)
                            video_id = data.get("id")
                            if video_id:
                                live_st = str(data.get("live_status") or "")
                                results.append({
                                    "id": video_id,
                                    "url": f"https://www.youtube.com/watch?v={video_id}",
                                    "title": data.get("title", ""),
                                    "uploader": data.get("uploader") or data.get("channel") or "Unknown Streamer",
                                    "view_count": int(data.get("view_count") or 0),
                                    "duration": int(data.get("duration") or 0),
                                    "live_status": live_st,
                                    "is_live": (live_st == "is_live" or bool(data.get("is_live"))),
                                    "heatmap": data.get("heatmap"),
                                })
                        except Exception:
                            continue
                    if results:
                        return results
            except Exception as e:
                logger.warning("[SCAVENGER] Search error for '%s' (%s): %s", query, client_arg, redact_secrets(e))
        return results

    def scavenge_and_queue_viral_moments(
        self,
        max_new_events: int = 5,
        live_only: bool = False,
        learned_queries: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Searches across priority + self-learned niche topics, preserves active live streams
        and up-to-48h marathon VODs, locks onto YouTube 'heatmap' most-replayed climaxes
        when available, and queues top viral moments into FirstTimeLedger.
        """
        logger.info("[SCAVENGER] Commencing YouTube live + high-view scavenging run...")
        collected: Dict[str, Dict[str, Any]] = {}

        dynamic_topics: List[Dict[str, Any]] = []
        if not live_only and learned_queries:
            for lq in learned_queries[:4]:
                clean_q = str(lq or "").strip()
                if clean_q:
                    dynamic_topics.append({"query": clean_q, "category": "LEARNED_NICHE_WINNER", "priority": 94})

        topics = SEARCH_TOPICS[:3] if live_only else (dynamic_topics + SEARCH_TOPICS)
        for topic in topics:
            query = topic["query"]
            category = topic["category"]
            base_prio = topic["priority"]

            items = self.search_topic(query, limit=6)
            for item in items:
                vid = item["id"]
                is_live = bool(item.get("is_live"))
                duration = item.get("duration") or 0
                if live_only and not is_live:
                    continue
                if not is_live and duration and (duration < 90 or duration > 172800):
                    continue
                prev = collected.get(vid)
                if prev is None or item["view_count"] > prev["view_count"] or (is_live and not prev["is_live"]):
                    collected[vid] = {**item, "category": category, "base_prio": base_prio}

        # Rank active LIVE streams first, then highest view_count descending
        ranked = sorted(
            collected.values(),
            key=lambda x: (1 if x.get("is_live") else 0, int(x.get("view_count") or 0)),
            reverse=True,
        )

        queued: List[Dict[str, Any]] = []
        for item in ranked:
            video_url = item["url"]
            title = item["title"]
            uploader = item["uploader"]
            views = int(item.get("view_count") or 0)
            duration = int(item.get("duration") or 0)
            is_live = bool(item.get("is_live"))
            category = item["category"]
            base_prio = item["base_prio"]

            plan = self.scout_agent.generate_viral_plan_for_stream(
                creator=uploader,
                title=title,
                lang="hi" if any(k in title.lower() for k in ["hindi", "carry", "mythpat", "bhai", "insaan"]) else "en",
            )

            if is_live:
                section_range = "LIVE:65"
                offset_str = "LIVE"
            else:
                if item.get("heatmap"):
                    offset_sec = extract_heatmap_peak_sec(item, default_sec=int(plan.get("section_offset_sec", 480) or 480))
                else:
                    offset_sec = int(plan.get("section_offset_sec", 480) or 480)
                    if duration and offset_sec + 75 > duration:
                        offset_sec = max(30, duration // 3)
                start_m, start_s = divmod(offset_sec, 60)
                start_h, start_m = divmod(start_m, 60)
                end_m, end_s = divmod(offset_sec + 65, 60)
                end_h, end_m = divmod(end_m, 60)
                section_range = f"*{start_h:02d}:{start_m:02d}:{start_s:02d}-{end_h:02d}:{end_m:02d}:{end_s:02d}"
                offset_str = f"{start_h:02d}:{start_m:02d}:{start_s:02d}"

            hook = plan.get("hook", f"{uploader.upper()} IN GTA 6 💀🔥")
            caption = plan.get("caption", f"Insane GTA 6 moment with {uploader}!")

            if is_live:
                prio = min(96, max(86, base_prio))
            elif views >= 5_000_000:
                prio = min(94, max(82, base_prio))
            elif views >= 1_000_000:
                prio = min(88, max(76, base_prio - 4))
            else:
                prio = max(55, min(75, base_prio - 12))

            has_facecam = any(h in f"{uploader} {title}".lower() for h in _FACECAM_HINTS)

            event_dict = {
                "creator": uploader,
                "event_category": category,
                "headline": title[:100],
                "stream_url": video_url,
                "stream_timestamp_offset": offset_str,
                "section_range": section_range,
                "viral_hook": hook,
                "priority": prio,
                "metadata_json": {
                    "caption": caption,
                    "title": plan.get("title", f"{title} #Shorts #GTA6"),
                    "source_views": views,
                    "is_live": is_live,
                    "has_facecam": has_facecam,
                    "duration_sec": 65,
                },
            }

            event_id = self.ledger.register_discovered_event(event_dict)
            if event_id:
                logger.info(
                    "[SCAVENGER] ✅ Queued %s Event: '%s' (views=%s, %s)",
                    "LIVE" if is_live else "HIGH-VIEW", title, f"{views:,}", section_range,
                )
                queued.append(event_dict)
                if len(queued) >= max_new_events:
                    break

        self.last_scavenge_time = datetime.now(timezone.utc)
        logger.info(f"[SCAVENGER] Run complete. Queued {len(queued)} live/high-view events into DB.")
        return queued
