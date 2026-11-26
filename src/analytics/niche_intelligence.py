"""
Cross-Platform Niche Intelligence & Self-Learning Engine.

Strictly scoped to the GTA 6 / Gaming Creator Clips & Reels field so off-topic videos
never pollute creative or algorithmic adaptation:
1. 110% Own Instagram Analytics (`graph.facebook.com/v21.0`):
   - Account-level insights (reach, views, profile_views, accounts_engaged, peak hours)
   - Full Reel breakdown (views, reach, likes, comments, shares, saves, avg_watch_time)
   - Structural hook/caption/CTA/hashtag performance ratios
2. Niche Instagram Competitor Learning (`business_discovery` API):
   - Studies verified gaming/GTA creator IG Reels strictly inside this niche
   - Extracts winning hook styles, share/comment triggers, caption pacing, and 3-5 niche hashtags
3. YouTube Niche Insights & Viewer Retention Heatmap Analysis:
   - YouTube Data API v3 stats (when OAuth/API key available) + cookie-less yt-dlp GTA 6 Shorts/VOD analysis
   - Pinpoints highest viewer-replayed `heatmap` timestamps and trending niche creators/topics
4. Self-Healing & Self-Learning Synthesis + Persistent Reports:
   - Outputs `data/intelligence_report.json` and `data/intelligence_report.md`
   - Feeds actionable bounded edits + live-or-die lessons into `GrokSurvivalGrowthAdvisor` & `EvolutionConfigManager`
"""
import json
import logging
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.core.resilience import atomic_write_json, atomic_write_text, redact_secrets

logger = logging.getLogger("niche_intelligence")

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
INTEL_REPORT_JSON_PATH = PROJECT_ROOT / "data" / "intelligence_report.json"
INTEL_REPORT_MD_PATH = PROJECT_ROOT / "data" / "intelligence_report.md"

# Strictly niche-scoped GTA 6 / gaming creator Instagram Business/Creator accounts
DEFAULT_NICHE_IG_HANDLES = [
    "ishowspeed",
    "carryminati",
    "mythpat",
    "typicalgamer",
    "techno_gamerz",
    "rockstargames",
]

DEFAULT_YT_NICHE_QUERIES = [
    "GTA 6 shorts viral reaction",
    "IShowSpeed GTA 6 live clips",
    "CarryisLive Mythpat GTA 6 gameplay",
]

_TOPIC_NICHE_KEYWORDS = (
    "gta", "gta6", "gtavi", "vice city", "leonida", "rockstar", "lucia", "jason",
    "gaming", "gameplay", "gamer", "stream", "livestream", "5 star", "police chase",
    "wanted", "npc", "supercar", "alligator", "heist", "ps5", "controller",
)

_CREATOR_NICHE_KEYWORDS = (
    "ishowspeed", "speed", "carry", "carryminati", "carryislive",
    "mythpat", "live insaan", "typical gamer", "techno gamerz",
    "rakazone", "tgg", "ducky", "kreek", "dattrax", "kai cenat", "goldy",
)


def is_caption_in_field(text: str) -> bool:
    """Strict topic-only filter so off-topic posts (e.g. shoe unboxings by a gamer) are excluded."""
    low = (text or "").lower()
    return any(kw in low for kw in _TOPIC_NICHE_KEYWORDS)


def is_niche_relevant(text: str) -> bool:
    """Topical filter covering GTA 6 / gaming topics and core GTA creators."""
    low = (text or "").lower()
    return any(kw in low for kw in (_TOPIC_NICHE_KEYWORDS + _CREATOR_NICHE_KEYWORDS))


def extract_heatmap_peak_sec(video_meta: Dict[str, Any], default_sec: int = 480) -> int:
    """
    Inspects YouTube's 'Most Replayed' `heatmap` array returned by yt-dlp when present
    and returns the climax start second (shifted -8s pre-roll so reaction setup is captured).
    """
    heatmap = video_meta.get("heatmap")
    duration = int(video_meta.get("duration") or 0)
    if isinstance(heatmap, list) and heatmap:
        best_pt = None
        best_val = -1.0
        for pt in heatmap:
            if not isinstance(pt, dict):
                continue
            try:
                s = float(pt.get("start_time", 0.0))
                val = float(pt.get("value", 0.0))
            except (TypeError, ValueError):
                continue
            # Skip opening 15s intro bumper unless video is short
            if duration > 120 and s < 15.0:
                continue
            if val > best_val:
                best_val = val
                best_pt = s
        if best_pt is not None and best_val > 0.25:
            lead = max(0, int(round(best_pt)) - 8)
            if duration > 90:
                lead = min(lead, max(0, duration - 70))
            return lead
    if duration > 90:
        return min(default_sec, max(30, duration // 3))
    return max(0, min(default_sec, 10))


def analyze_caption_structure(caption: str) -> Dict[str, Any]:
    """Extracts structural creative signals from a niche Reel caption."""
    clean = (caption or "").strip()
    low = clean.lower()
    lines = [ln.strip() for ln in clean.splitlines() if ln.strip()]
    lead = lines[0] if lines else ""
    tags = re.findall(r"#[A-Za-z0-9_]+", clean)
    has_question = "?" in clean
    has_share_cta = any(k in low for k in ("share", "send", "bhej", "tag", "duo", "squad", "friend", "dost"))
    has_debate_cta = has_question or any(k in low for k in ("comment", "rate", "batao", "agree", "vs", "opinion"))
    has_save_cta = any(k in low for k in ("save", "bookmark", "secret", "detail", "easter egg"))
    return {
        "lead_length": len(lead),
        "line_count": len(lines),
        "hashtag_count": len(tags),
        "hashtags": tags[:8],
        "has_question": has_question,
        "has_share_cta": has_share_cta,
        "has_debate_cta": has_debate_cta,
        "has_save_cta": has_save_cta,
    }


class NicheIntelligenceEngine:
    """
    Collects, filters, synthesizes, and persists cross-platform intelligence across:
    1) Own 110% Instagram insights,
    2) Niche Instagram gaming/GTA creators (Business Discovery),
    3) YouTube niche insights & most-replayed heatmaps.
    """

    def __init__(
        self,
        report_json_path: Optional[Path] = None,
        report_md_path: Optional[Path] = None,
        ytdlp_bin: Optional[str] = None,
    ):
        self.report_json_path = Path(report_json_path) if report_json_path else INTEL_REPORT_JSON_PATH
        self.report_md_path = Path(report_md_path) if report_md_path else INTEL_REPORT_MD_PATH
        self.ytdlp_bin = ytdlp_bin or shutil.which("yt-dlp") or "yt-dlp"

    @staticmethod
    def _http_get_json(url: str, headers: Optional[Dict[str, str]] = None, timeout: int = 12) -> Dict[str, Any]:
        req = urllib.request.Request(
            url,
            headers=headers or {"User-Agent": "Mozilla/5.0"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    # ------------------------------------------------------------------
    # 1. 110% Own Instagram Account + Reel Insights
    # ------------------------------------------------------------------
    def analyze_own_instagram(
        self,
        ig_publisher: Any,
        own_metrics: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Enriches our account + Reel performance with account-level insights, active hours, and rate ratios."""
        base = dict(own_metrics or {})
        account_insights: Dict[str, Any] = {
            "followers_count": int(base.get("followers") or 0),
            "reach_day": 0,
            "profile_views_day": 0,
            "accounts_engaged_day": 0,
            "total_interactions_day": 0,
            "peak_active_hours_utc": [],
        }

        if (
            ig_publisher
            and not getattr(ig_publisher, "dry_run", True)
            and getattr(ig_publisher, "access_token", None)
            and getattr(ig_publisher, "account_id", None)
        ):
            tok = ig_publisher.access_token
            acc_id = ig_publisher.account_id

            # Best-effort account-level daily reach/engagement insights
            for metric_param, extra_param in (
                ("reach,profile_views,accounts_engaged,total_interactions", "&metric_type=total_value&period=day"),
                ("reach,profile_views", "&period=day"),
            ):
                try:
                    data = self._http_get_json(
                        f"https://graph.facebook.com/v21.0/{acc_id}/insights?metric={metric_param}{extra_param}&access_token={tok}",
                        timeout=10,
                    )
                    for row in data.get("data") or []:
                        m_name = str(row.get("name") or "")
                        val = 0
                        if isinstance(row.get("total_value"), dict):
                            val = int(row["total_value"].get("value") or 0)
                        elif row.get("values"):
                            val = int((row["values"][-1] or {}).get("value") or 0)
                        if m_name == "reach":
                            account_insights["reach_day"] = max(account_insights["reach_day"], val)
                        elif m_name == "profile_views":
                            account_insights["profile_views_day"] = max(account_insights["profile_views_day"], val)
                        elif m_name == "accounts_engaged":
                            account_insights["accounts_engaged_day"] = max(account_insights["accounts_engaged_day"], val)
                        elif m_name == "total_interactions":
                            account_insights["total_interactions_day"] = max(account_insights["total_interactions_day"], val)
                    break
                except urllib.error.HTTPError as he:
                    body = he.read().decode("utf-8", errors="ignore")
                    if any(k in body for k in ("5258005", "API access blocked", '"code":190', '"code":4', '"code":17')):
                        break
                except Exception:
                    continue

        scored_reels = list(base.get("scored_reels") or [])
        followers = max(1, account_insights["followers_count"])
        reel_rates: List[Dict[str, Any]] = []
        hour_buckets: Dict[int, List[float]] = {}

        for r in scored_reels:
            views = max(0, int(r.get("views") or 0))
            reach = max(views, int(r.get("reach") or 0), 1)
            likes = int(r.get("likes") or 0)
            comments = int(r.get("comments") or 0)
            shares = int(r.get("shares") or 0)
            saves = int(r.get("saves") or 0)
            share_rate = round((shares / reach) * 100.0, 2)
            save_rate = round((saves / reach) * 100.0, 2)
            like_rate = round((likes / reach) * 100.0, 2)
            virality_x = round(views / float(followers), 2) if views > 0 else 0.0

            reel_rates.append({
                "id": r.get("id"),
                "creator": r.get("creator"),
                "topic": r.get("topic"),
                "views": views,
                "likes": likes,
                "comments": comments,
                "shares": shares,
                "saves": saves,
                "avg_watch_time_sec": r.get("avg_watch_time_sec", 0.0),
                "score": r.get("score", 0.0),
                "share_rate_pct": share_rate,
                "save_rate_pct": save_rate,
                "like_rate_pct": like_rate,
                "views_per_follower": virality_x,
            })

            ts = r.get("timestamp")
            if ts:
                try:
                    dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
                    hour_buckets.setdefault(dt.hour, []).append(float(r.get("score") or 0.0))
                except Exception:
                    pass

        if hour_buckets:
            best_hours = sorted(hour_buckets.items(), key=lambda kv: sum(kv[1]) / len(kv[1]), reverse=True)
            account_insights["peak_active_hours_utc"] = [h for h, _ in best_hours[:4]]

        avg_share_rate = round(sum(x["share_rate_pct"] for x in reel_rates) / len(reel_rates), 2) if reel_rates else 0.0
        avg_like_rate = round(sum(x["like_rate_pct"] for x in reel_rates) / len(reel_rates), 2) if reel_rates else 0.0
        avg_save_rate = round(sum(x["save_rate_pct"] for x in reel_rates) / len(reel_rates), 2) if reel_rates else 0.0

        return {
            "available": bool(base.get("available")),
            "account": account_insights,
            "avg_share_rate_pct": avg_share_rate,
            "avg_like_rate_pct": avg_like_rate,
            "avg_save_rate_pct": avg_save_rate,
            "creator_scores": dict(base.get("creator_scores") or {}),
            "top_reel": base.get("top_reel"),
            "worst_reel": base.get("worst_reel"),
            "reel_breakdowns": reel_rates[:10],
        }

    # ------------------------------------------------------------------
    # 2. Niche Instagram Competitor Intelligence (Business Discovery)
    # ------------------------------------------------------------------
    def analyze_instagram_niche_creators(
        self,
        ig_publisher: Any,
        handles: Optional[List[str]] = None,
        max_handles: int = 4,
    ) -> Dict[str, Any]:
        """
        Queries Instagram Business Discovery API strictly on GTA/gaming creator handles
        and keeps ONLY GTA/gaming reels so off-niche posts never pollute patterns.
        """
        out: Dict[str, Any] = {
            "available": False,
            "handles_checked": [],
            "niche_posts_analyzed": 0,
            "top_hooks": [],
            "top_hashtags": [],
            "winning_cta_traits": {},
            "avg_engagement_per_1k_followers": 0.0,
            "top_examples": [],
        }
        if (
            not ig_publisher
            or getattr(ig_publisher, "dry_run", True)
            or not getattr(ig_publisher, "access_token", None)
            or not getattr(ig_publisher, "account_id", None)
        ):
            return out

        env_handles = [
            h.strip().lstrip("@")
            for h in os.environ.get("NICHE_IG_HANDLES", "").split(",")
            if h.strip()
        ]
        target_handles = (handles or env_handles or DEFAULT_NICHE_IG_HANDLES)[:max_handles]
        tok = ig_publisher.access_token
        acc_id = ig_publisher.account_id

        hashtag_scores: Dict[str, float] = {}
        cta_counts = {"share": 0, "debate": 0, "save": 0, "question": 0}
        collected_posts: List[Dict[str, Any]] = []

        for handle in target_handles:
            fields = (
                f"business_discovery.username({handle})"
                "{username,followers_count,media_count,media.limit(6)"
                "{id,caption,comments_count,like_count,media_type,media_product_type,timestamp,permalink}}"
            )
            url = f"https://graph.facebook.com/v21.0/{acc_id}?fields={urllib.parse.quote(fields, safe='(){},.')}&access_token={tok}"
            try:
                data = self._http_get_json(url, timeout=10)
                bd = data.get("business_discovery") or {}
                if not bd:
                    continue
                out["handles_checked"].append(handle)
                f_count = max(100, int(bd.get("followers_count") or 1000))
                media_items = (bd.get("media") or {}).get("data") or []
                for item in media_items:
                    caption = str(item.get("caption") or "")
                    prod_type = str(item.get("media_product_type") or item.get("media_type") or "")
                    if not is_caption_in_field(caption):
                        continue
                    likes = int(item.get("like_count") or 0)
                    comments = int(item.get("comments_count") or 0)
                    eng_per_1k = round(((likes + comments * 3.0) / float(f_count)) * 1000.0, 2)
                    # Boost REELS relevance slightly when mixing feed/reels
                    if prod_type.upper() == "REELS":
                        eng_per_1k = round(eng_per_1k * 1.15, 2)
                    struct = analyze_caption_structure(caption)
                    lead_hook = (caption.splitlines()[0] if caption else "").strip()[:90]
                    collected_posts.append({
                        "handle": handle,
                        "media_product_type": prod_type,
                        "likes": likes,
                        "comments": comments,
                        "eng_per_1k": eng_per_1k,
                        "lead": lead_hook,
                        "hashtags": struct["hashtags"],
                        "permalink": item.get("permalink"),
                    })
                    if eng_per_1k > 0:
                        if struct["has_share_cta"]:
                            cta_counts["share"] += 1
                        if struct["has_debate_cta"]:
                            cta_counts["debate"] += 1
                        if struct["has_save_cta"]:
                            cta_counts["save"] += 1
                        if struct["has_question"]:
                            cta_counts["question"] += 1
                        for tg in struct["hashtags"][:5]:
                            hashtag_scores[tg] = hashtag_scores.get(tg, 0.0) + eng_per_1k
            except urllib.error.HTTPError as he:
                err_body = he.read().decode("utf-8", errors="ignore")
                logger.debug("[NICHE_IG] Discovery note for @%s HTTP %s: %s", handle, he.code, redact_secrets(err_body[:140]))
                if any(tok_err in err_body for tok_err in ("5258005", "API access blocked", '"code":190', '"code":4', '"code":17')):
                    break
            except Exception as exc:
                logger.debug("[NICHE_IG] Discovery note for @%s: %s", handle, redact_secrets(exc))

        if not collected_posts:
            return out

        collected_posts.sort(key=lambda x: x["eng_per_1k"], reverse=True)
        ranked_tags = [tg for tg, _ in sorted(hashtag_scores.items(), key=lambda kv: kv[1], reverse=True) if len(tg) > 2]
        out.update({
            "available": True,
            "niche_posts_analyzed": len(collected_posts),
            "top_hooks": [p["lead"] for p in collected_posts[:5] if p["lead"]],
            "top_hashtags": ranked_tags[:6],
            "winning_cta_traits": cta_counts,
            "avg_engagement_per_1k_followers": round(
                sum(p["eng_per_1k"] for p in collected_posts) / len(collected_posts), 2
            ),
            "top_examples": collected_posts[:5],
        })
        return out

    # ------------------------------------------------------------------
    # 3. YouTube Niche Insights & Channel Analytics
    # ------------------------------------------------------------------
    def _ytdlp_search_rich(self, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        if not self.ytdlp_bin or not (shutil.which(self.ytdlp_bin) or Path(self.ytdlp_bin).exists()):
            return []
        cmd = [
            self.ytdlp_bin,
            f"ytsearch{limit}:{query}",
            "--extractor-args", "youtube:player_client=android",
            "--dump-json",
            "--flat-playlist",
            "--no-warnings",
        ]
        run_kw: Dict[str, Any] = {"capture_output": True, "text": True, "errors": "replace", "timeout": 20}
        try:
            from src.ingest.live_worker import get_candidate_proxies
            http_proxies = [p for p in get_candidate_proxies() if p.startswith(("http://", "https://"))]
            if http_proxies:
                p = http_proxies[0]
                cmd.extend(["--proxy", p])
                env = os.environ.copy()
                env["HTTP_PROXY"] = p
                env["HTTPS_PROXY"] = p
                env["http_proxy"] = p
                env["https_proxy"] = p
                run_kw["env"] = env
        except Exception:
            pass

        items: List[Dict[str, Any]] = []
        try:
            res = subprocess.run(cmd, **run_kw)
            if res.returncode == 0 and res.stdout.strip():
                for line in res.stdout.splitlines():
                    if not line.strip():
                        continue
                    try:
                        d = json.loads(line)
                        vid = d.get("id")
                        title = str(d.get("title") or "")
                        uploader = str(d.get("uploader") or d.get("channel") or "Unknown")
                        if vid and is_caption_in_field(title):
                            views = int(d.get("view_count") or 0)
                            likes = int(d.get("like_count") or 0)
                            dur = int(d.get("duration") or 0)
                            items.append({
                                "id": vid,
                                "title": title,
                                "uploader": uploader,
                                "views": views,
                                "likes": likes,
                                "duration": dur,
                                "like_ratio_pct": round((likes / views) * 100.0, 2) if views > 0 and likes > 0 else 0.0,
                                "url": f"https://www.youtube.com/watch?v={vid}",
                            })
                    except Exception:
                        continue
        except Exception as exc:
            logger.debug("[NICHE_YT] yt-dlp search note for '%s': %s", query, exc)
        return items

    def _collect_own_youtube_channel_insights(self) -> Dict[str, Any]:
        """Collects our own YouTube channel & Shorts stats when Google/YouTube API creds exist."""
        try:
            from src.publishing.publishers import YouTubePublisher
            yt = YouTubePublisher()
            tok = yt.refresh_access_token_if_needed()
            if not tok:
                return {"available": False}
            ch = self._http_get_json(
                "https://www.googleapis.com/youtube/v3/channels?part=snippet,statistics,contentDetails&mine=true",
                headers={"Authorization": f"Bearer {tok}", "User-Agent": "Mozilla/5.0"},
                timeout=12,
            )
            items = ch.get("items") or []
            if not items:
                return {"available": False}
            first = items[0]
            stats = first.get("statistics") or {}
            uploads_pl = ((first.get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads")
            videos_out: List[Dict[str, Any]] = []
            if uploads_pl:
                pl = self._http_get_json(
                    f"https://www.googleapis.com/youtube/v3/playlistItems?part=contentDetails&maxResults=8&playlistId={uploads_pl}",
                    headers={"Authorization": f"Bearer {tok}", "User-Agent": "Mozilla/5.0"},
                    timeout=12,
                )
                v_ids = [
                    it["contentDetails"]["videoId"]
                    for it in (pl.get("items") or [])
                    if (it.get("contentDetails") or {}).get("videoId")
                ]
                if v_ids:
                    vdata = self._http_get_json(
                        f"https://www.googleapis.com/youtube/v3/videos?part=snippet,statistics&id={','.join(v_ids)}",
                        headers={"Authorization": f"Bearer {tok}", "User-Agent": "Mozilla/5.0"},
                        timeout=12,
                    )
                    for vit in vdata.get("items") or []:
                        vs = vit.get("statistics") or {}
                        vw = int(vs.get("viewCount") or 0)
                        lk = int(vs.get("likeCount") or 0)
                        cm = int(vs.get("commentCount") or 0)
                        videos_out.append({
                            "id": vit.get("id"),
                            "title": (vit.get("snippet") or {}).get("title", "")[:80],
                            "views": vw,
                            "likes": lk,
                            "comments": cm,
                            "like_ratio_pct": round((lk / vw) * 100.0, 2) if vw > 0 else 0.0,
                        })
                    videos_out.sort(key=lambda x: x["views"], reverse=True)
            return {
                "available": True,
                "channel_title": (first.get("snippet") or {}).get("title"),
                "subscribers": int(stats.get("subscriberCount") or 0),
                "total_views": int(stats.get("viewCount") or 0),
                "video_count": int(stats.get("videoCount") or 0),
                "top_own_videos": videos_out[:5],
            }
        except Exception as exc:
            logger.debug("[NICHE_YT] Own channel stats note: %s", redact_secrets(exc))
            return {"available": False}

    def analyze_youtube_niche_insights(
        self,
        queries: Optional[List[str]] = None,
        max_queries: int = 2,
    ) -> Dict[str, Any]:
        """Analyzes top-performing GTA 6 YouTube Shorts/VODs + optional own YouTube channel metrics."""
        own_ch = self._collect_own_youtube_channel_insights()
        target_queries = (queries or DEFAULT_YT_NICHE_QUERIES)[:max_queries]

        dedup: Dict[str, Dict[str, Any]] = {}
        for q in target_queries:
            for item in self._ytdlp_search_rich(q, limit=5):
                vid = item["id"]
                if vid not in dedup or item["views"] > dedup[vid]["views"]:
                    dedup[vid] = item

        ranked = sorted(dedup.values(), key=lambda x: (x["views"], x["like_ratio_pct"]), reverse=True)
        short_durs = [r["duration"] for r in ranked if 15 <= r["duration"] <= 90]
        rec_dur = int(round(sum(short_durs) / len(short_durs))) if short_durs else 0

        top_creators: Dict[str, int] = {}
        for r in ranked:
            c = r["uploader"]
            top_creators[c] = top_creators.get(c, 0) + int(r["views"])

        top_creator_names = [
            c for c, _ in sorted(top_creators.items(), key=lambda kv: kv[1], reverse=True)
        ][:5]

        winning_titles = [r["title"][:85] for r in ranked[:5]]
        return {
            "available": bool(ranked or own_ch.get("available")),
            "own_channel": own_ch,
            "videos_analyzed": len(ranked),
            "recommended_short_duration_sec": rec_dur,
            "top_niche_creators": top_creator_names,
            "top_niche_titles": winning_titles,
            "top_videos": ranked[:6],
        }

    # ------------------------------------------------------------------
    # 4. Cross-Platform Synthesis & Report Generation
    # ------------------------------------------------------------------
    def synthesize_learning_report(
        self,
        own_ig: Dict[str, Any],
        niche_ig: Dict[str, Any],
        yt_niche: Dict[str, Any],
        survival_state: Dict[str, Any],
        evolution_config: Dict[str, Any],
        publish_health: Optional[Dict[str, Any]] = None,
        applied_mutations: Optional[Dict[str, Any]] = None,
        mutation_reason: str = "steady_state",
    ) -> Dict[str, Any]:
        """Compiles cross-platform intelligence and persists JSON + Markdown self-learning reports."""
        now_iso = datetime.now(timezone.utc).isoformat()
        suggested_queries: List[str] = []
        for creator in (yt_niche.get("top_niche_creators") or [])[:3]:
            q = f"{creator} GTA 6 gameplay reaction"
            if q not in suggested_queries:
                suggested_queries.append(q)

        learned_hashtags: List[str] = []
        for tg in niche_ig.get("top_hashtags") or []:
            if tg not in learned_hashtags and (is_caption_in_field(tg) or tg.lower() in ("#reels", "#viral", "#gaming", "#gamingreels")):
                learned_hashtags.append(tg)

        lessons: List[str] = []
        if own_ig.get("top_reel"):
            tr = own_ig["top_reel"]
            lessons.append(
                f"Best Own Reel: '{tr.get('topic')}' ({tr.get('views', 0)} views, {tr.get('likes', 0)} likes, "
                f"{tr.get('shares', 0)} shares, avg_watch={tr.get('avg_watch_time_sec', 0)}s)."
            )
        if niche_ig.get("available"):
            lessons.append(
                f"Niche IG Benchmark ({niche_ig.get('niche_posts_analyzed')} reels across "
                f"{', '.join(niche_ig.get('handles_checked') or [])}): avg {niche_ig.get('avg_engagement_per_1k_followers')} eng/1k followers; "
                f"top tags={', '.join((niche_ig.get('top_hashtags') or [])[:4])}."
            )
        if yt_niche.get("videos_analyzed", 0) > 0:
            lessons.append(
                f"YouTube Niche Benchmark ({yt_niche.get('videos_analyzed')} GTA 6 videos): "
                f"top creators={', '.join((yt_niche.get('top_niche_creators') or [])[:3])}, "
                f"avg short length={yt_niche.get('recommended_short_duration_sec') or 48}s."
            )

        report = {
            "generated_at_utc": now_iso,
            "niche_scope": "GTA 6 / Gaming Creator Reactions & Clips",
            "publish_health": {
                "status": (publish_health or {}).get("status", "UNKNOWN"),
                "consecutive_pauses": (publish_health or {}).get("consecutive_pauses", 0),
                "last_error": redact_secrets((publish_health or {}).get("last_error") or ""),
                "recovery_hint": (publish_health or {}).get("recovery_hint"),
            },
            "survival": {
                "generation": survival_state.get("generation", 1),
                "credits": survival_state.get("credits", 500.0),
                "tier": survival_state.get("tier", "THRIVING"),
                "active_strategy": survival_state.get("active_strategy"),
                "total_deaths": survival_state.get("total_deaths", 0),
            },
            "own_instagram": own_ig,
            "niche_instagram": niche_ig,
            "youtube_niche": yt_niche,
            "evolution": {
                "clip_duration_target_sec": evolution_config.get("clip_duration_target_sec"),
                "hook_style_preset": evolution_config.get("hook_style_preset"),
                "caption_tone": evolution_config.get("caption_tone"),
                "zoom_factor": evolution_config.get("zoom_factor"),
                "top_facecam_pct": evolution_config.get("top_facecam_pct"),
                "subtitles_mode": evolution_config.get("subtitles_mode"),
                "last_mutation_reason": mutation_reason,
                "applied_mutations": applied_mutations or {},
                "suggested_search_queries": suggested_queries,
                "learned_hashtags": learned_hashtags[:6],
            },
            "lessons": lessons,
        }

        atomic_write_json(self.report_json_path, report)

        md_lines = [
            "# ViceDesk Self-Healing & Self-Learning Intelligence Report",
            "",
            f"- **Generated (UTC):** `{now_iso}`",
            f"- **Niche Scope:** GTA 6 / Gaming Creator Reactions & Clips",
            f"- **Platform Health:** `{report['publish_health']['status']}`",
            f"- **Survival Engine:** Gen `#{report['survival']['generation']}` | "
            f"`{report['survival']['credits']}/500.0` Credits (`{report['survival']['tier']}`) | "
            f"Strategy: `{report['survival']['active_strategy']}` | Deaths: `{report['survival']['total_deaths']}`",
            "",
            "## Key Cross-Platform Learnings",
        ]
        for ls in (lessons or ["Awaiting live Instagram insights / creator discovery signal."]):
            md_lines.append(f"- {ls}")

        md_lines.extend([
            "",
            "## Self-Tuned Pipeline Parameters (`data/evolution_config.json`)",
            f"- Clip Target Duration: `{report['evolution']['clip_duration_target_sec']}s`",
            f"- Hook Preset / Tone: `{report['evolution']['hook_style_preset']}` / `{report['evolution']['caption_tone']}`",
            f"- Split Ratio / Zoom: `30/70` (`top_facecam_pct={report['evolution']['top_facecam_pct']}`) / `{report['evolution']['zoom_factor']}x`",
            f"- Subtitles Gate: `{report['evolution']['subtitles_mode']}`",
            f"- Mutation Reason: `{mutation_reason}`",
            "",
            "## Health & Recovery Status",
            f"- Last Error: `{report['publish_health']['last_error'] or 'None'}`",
            f"- Recovery Hint: `{report['publish_health']['recovery_hint'] or 'Healthy — autonomous 24/7 loop active.'}`",
        ])

        atomic_write_text(self.report_md_path, "\n".join(md_lines) + "\n")
        return report
