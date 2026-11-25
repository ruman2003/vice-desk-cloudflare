"""
Grok Survival-Mode Instagram Growth & Insights Engine.

Implements an autonomous "Earn Likes/Views/Followers or Die" $500 Survival Credit
feedback loop modeled after Instagram 2026 Reels ranking signals:
1. Sends / DM Shares (#1 cold-reach distribution signal)
2. First-3-second Skip Prevention (Curiosity Gap & Pattern Interrupt hooks)
3. Watch Time / Completion / Saves
4. Comment Debate Prompts & strictly 3-5 targeted niche hashtags (avoiding 10+ spam)

Reads real Instagram Graph API v19-v21 metrics (followers_count, views/reach,
likes, comments, saved, shares), updates persistent Survival Credits in
`data/survival_state.json`, feeds survival urgency directly into xAI Grok API
(`https://api.x.ai/v1/chat/completions`), and mutates creative strategy cleanly on
death/rebirth WITHOUT ever halting the 24/7 autonomous publisher loop.
"""
import json
import logging
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.core.cloudflare_ai import cloudflare_ai

logger = logging.getLogger("grok_survival_optimizer")

SURVIVAL_STATE_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "survival_state.json"

SURVIVAL_STRATEGIES = [
    "curiosity_gap_share",
    "controversy_comment_bait",
    "save_worthy_secret_breakdown",
    "fast_pattern_interrupt_reaction",
]

GROK_MODELS = [
    "grok-3-mini",
    "grok-3",
    "grok-4",
]


class GrokClient:
    """Client for xAI Grok REST API (https://api.x.ai/v1/chat/completions)."""

    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None):
        self.api_key = (
            api_key
            or os.environ.get("XAI_API_KEY", "").strip()
            or os.environ.get("GROK_API_KEY", "").strip()
        )
        self.base_url = (base_url or os.environ.get("XAI_BASE_URL", "https://api.x.ai/v1")).rstrip("/")

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    def chat(
        self,
        messages: List[Dict[str, str]],
        max_tokens: int = 320,
        temperature: float = 0.75,
    ) -> str:
        """
        Calls xAI Grok API if configured, gracefully falling back to Cloudflare
        Workers AI if Grok key is missing or unreachable so 24/7 publishing never blocks.
        """
        if self.is_configured:
            env_model = os.environ.get("GROK_MODEL", "").strip()
            models = [env_model] + [m for m in GROK_MODELS if m != env_model] if env_model else list(GROK_MODELS)
            endpoint = f"{self.base_url}/chat/completions"

            for model in models:
                payload = json.dumps({
                    "model": model,
                    "messages": messages,
                    "max_tokens": max_tokens,
                    "temperature": temperature,
                    "stream": False,
                }).encode("utf-8")
                headers = {
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "User-Agent": "ViceDesk-GrokSurvival/1.0",
                }
                req = urllib.request.Request(endpoint, data=payload, headers=headers, method="POST")
                try:
                    with urllib.request.urlopen(req, timeout=25) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                        choices = data.get("choices") or []
                        if choices:
                            content = (choices[0].get("message", {}).get("content") or "").strip()
                            if content:
                                logger.info("[GROK] Generated growth optimization via model '%s'", model)
                                return content
                except urllib.error.HTTPError as he:
                    err_txt = he.read().decode("utf-8", errors="ignore")
                    logger.warning("[GROK] Model %s HTTP %s: %s", model, he.code, err_txt[:180])
                    if he.code in (401, 403):
                        break
                except Exception as exc:
                    logger.warning("[GROK] Request error on %s: %s", model, str(exc)[:180])

        # Safe fallback to zero-cost Cloudflare Workers AI
        if cloudflare_ai.is_configured:
            try:
                cf_out = cloudflare_ai.generate_chat(
                    messages=messages,
                    max_tokens=max_tokens,
                    temperature=temperature,
                )
                if cf_out:
                    return cf_out
            except Exception as exc:
                logger.debug("[GROK] Cloudflare fallback note: %s", exc)

        return ""


class InstagramInsightsCollector:
    """
    Collects real-time account followers and recent Reels views/likes/comments/shares/saves
    via Instagram Graph API without risking publishing errors.
    """

    @staticmethod
    def _fetch_json(url: str, timeout: int = 12) -> Dict[str, Any]:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def collect(self, ig_publisher: Any, media_limit: int = 12) -> Dict[str, Any]:
        """Collects live account & recent Reels engagement metrics."""
        if not ig_publisher or getattr(ig_publisher, "dry_run", True) or not getattr(ig_publisher, "access_token", None):
            return {
                "available": False,
                "followers": 0,
                "total_views": 0,
                "total_likes": 0,
                "total_comments": 0,
                "total_shares": 0,
                "total_saves": 0,
                "creator_scores": {},
                "top_reel": None,
                "worst_reel": None,
            }

        token = ig_publisher.access_token
        account_id = ig_publisher.account_id
        base_url = getattr(ig_publisher, "base_url", "https://graph.facebook.com/v19.0")

        followers = 0
        try:
            acc_data = self._fetch_json(
                f"{base_url}/{account_id}?fields=followers_count,media_count&access_token={token}"
            )
            followers = int(acc_data.get("followers_count") or 0)
        except Exception as exc:
            logger.debug("[INSIGHTS] Account followers query note: %s", exc)

        reels = []
        try:
            reels = ig_publisher.get_recent_reels(limit=media_limit) or []
        except Exception as exc:
            logger.debug("[INSIGHTS] Recent reels fetch note: %s", exc)

        total_views = 0
        total_likes = 0
        total_comments = 0
        total_shares = 0
        total_saves = 0
        scored_reels: List[Dict[str, Any]] = []
        creator_scores: Dict[str, List[float]] = {}

        for r in reels:
            mid = r.get("id")
            likes = int(r.get("like_count") or 0)
            comments = int(r.get("comments_count") or 0)
            views = 0
            shares = 0
            saves = 0

            # Query media insights across v21+ (`views`) and v19-v20 (`plays`/`reach`) safely
            if mid:
                for metric_list in ("views,reach,saved,shares", "reach,saved,shares", "plays"):
                    try:
                        ins = self._fetch_json(
                            f"https://graph.facebook.com/v21.0/{mid}/insights?metric={metric_list}&access_token={token}",
                            timeout=8,
                        )
                        for entry in ins.get("data", []):
                            name = entry.get("name", "")
                            vals = entry.get("values") or [{}]
                            val = int(vals[0].get("value") or 0)
                            if name in ("views", "plays", "reach"):
                                views = max(views, val)
                            elif name == "shares":
                                shares = max(shares, val)
                            elif name == "saved":
                                saves = max(saves, val)
                        if views > 0 or shares > 0 or saves > 0:
                            break
                    except Exception:
                        continue

            total_views += views
            total_likes += likes
            total_comments += comments
            total_shares += shares
            total_saves += saves

            caption = r.get("caption") or ""
            score = views * 0.05 + likes * 2.0 + comments * 5.0 + shares * 8.0 + saves * 6.0
            topic = caption.split("\n")[0][:70] if caption else "GTA 6 Gameplay"
            scored_reels.append({
                "id": mid,
                "topic": topic,
                "views": views,
                "likes": likes,
                "comments": comments,
                "shares": shares,
                "saves": saves,
                "score": round(score, 2),
            })

            # Attribute score to Streamer tag if present
            m_creator = re.search(r"Streamer:\s*([^\n#]+)", caption)
            if m_creator:
                cname = m_creator.group(1).strip()
                creator_scores.setdefault(cname, []).append(score)

        scored_reels.sort(key=lambda x: x["score"], reverse=True)
        creator_avg = {c: round(sum(vals) / len(vals), 2) for c, vals in creator_scores.items() if vals}

        return {
            "available": True,
            "followers": followers,
            "total_views": total_views,
            "total_likes": total_likes,
            "total_comments": total_comments,
            "total_shares": total_shares,
            "total_saves": total_saves,
            "creator_scores": creator_avg,
            "top_reel": scored_reels[0] if scored_reels else None,
            "worst_reel": scored_reels[-1] if len(scored_reels) > 1 else None,
        }


class SurvivalStateManager:
    """
    Manages the $500-style Lifeforce Credits economy (`data/survival_state.json`).
    The agent burns daily upkeep credits and only survives by generating real views,
    likes, comments, shares, saves, and followers. On reaching 0 credits ("death"),
    it records a postmortem, mutates strategy, increments generation, and respawns
    at 500 credits so 24/7 operation is NEVER interrupted.
    """

    MAX_CREDITS = 500.0
    DAILY_BURN_CREDITS = 50.0

    def __init__(self, state_path: Optional[Path] = None):
        self.state_path = Path(state_path) if state_path else SURVIVAL_STATE_PATH
        self.state = self._load()

    def _default_state(self) -> Dict[str, Any]:
        return {
            "generation": 1,
            "credits": self.MAX_CREDITS,
            "max_credits": self.MAX_CREDITS,
            "tier": "THRIVING",
            "active_strategy": SURVIVAL_STRATEGIES[0],
            "total_deaths": 0,
            "last_checkpoint_utc": None,
            "last_metrics": {
                "followers": 0,
                "total_views": 0,
                "total_likes": 0,
                "total_comments": 0,
                "total_shares": 0,
                "total_saves": 0,
            },
            "last_deltas": {
                "followers": 0,
                "views": 0,
                "likes": 0,
                "comments": 0,
                "shares": 0,
                "saves": 0,
            },
            "deaths_history": [],
            "top_reel_pattern": None,
            "worst_reel_pattern": None,
        }

    def _load(self) -> Dict[str, Any]:
        if self.state_path.exists():
            try:
                loaded = json.loads(self.state_path.read_text(encoding="utf-8"))
                base = self._default_state()
                base.update(loaded)
                return base
            except Exception as exc:
                logger.warning("[SURVIVAL] Could not load %s: %s", self.state_path, exc)
        return self._default_state()

    def save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(
            json.dumps(self.state, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    @staticmethod
    def _compute_tier(credits: float) -> str:
        if credits >= 400.0:
            return "THRIVING"
        if credits >= 200.0:
            return "HUNGRY"
        if credits > 0.0:
            return "CRITICAL"
        return "REBORN_MUTATION"

    def evaluate_cycle(
        self,
        metrics: Dict[str, Any],
        now_utc: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Updates Survival Credits from elapsed burn and real Instagram growth deltas."""
        now = now_utc or datetime.now(timezone.utc)
        prev_ts_str = self.state.get("last_checkpoint_utc")
        burn = 0.0

        if prev_ts_str:
            try:
                prev_ts = datetime.fromisoformat(prev_ts_str.replace("Z", "+00:00"))
                elapsed_hours = max(0.0, (now - prev_ts).total_seconds() / 3600.0)
                # Cap single-gap burn to 1.5x daily burn so transient downtime doesn't erase all generations
                burn = min(self.DAILY_BURN_CREDITS * 1.5, (elapsed_hours / 24.0) * self.DAILY_BURN_CREDITS)
            except Exception:
                burn = 2.0
        else:
            # First live checkpoint pays a nominal cycle heartbeat upkeep
            burn = 2.0

        prev_m = self.state.get("last_metrics", {})
        is_first_baseline = not bool(prev_ts_str)

        if not metrics.get("available"):
            # Even when offline/dry-run, update timestamp carefully without penalizing false 0 metrics
            self.state["last_checkpoint_utc"] = now.isoformat()
            self.save()
            return self.state

        d_followers = 0 if is_first_baseline else max(0, int(metrics.get("followers", 0)) - int(prev_m.get("followers", 0)))
        d_views = 0 if is_first_baseline else max(0, int(metrics.get("total_views", 0)) - int(prev_m.get("total_views", 0)))
        d_likes = 0 if is_first_baseline else max(0, int(metrics.get("total_likes", 0)) - int(prev_m.get("total_likes", 0)))
        d_comments = 0 if is_first_baseline else max(0, int(metrics.get("total_comments", 0)) - int(prev_m.get("total_comments", 0)))
        d_shares = 0 if is_first_baseline else max(0, int(metrics.get("total_shares", 0)) - int(prev_m.get("total_shares", 0)))
        d_saves = 0 if is_first_baseline else max(0, int(metrics.get("total_saves", 0)) - int(prev_m.get("total_saves", 0)))

        reward = (
            d_followers * 15.0
            + d_shares * 8.0
            + d_saves * 5.0
            + d_comments * 3.0
            + d_likes * 1.0
            + d_views * 0.05
        )

        new_credits = min(self.MAX_CREDITS, max(0.0, float(self.state["credits"]) - burn + reward))
        tier = self._compute_tier(new_credits)

        if new_credits <= 0.0:
            # Bot "died" from stagnant growth -> record postmortem, mutate strategy, respawn Gen N+1!
            old_gen = int(self.state.get("generation", 1))
            old_strat = self.state.get("active_strategy", SURVIVAL_STRATEGIES[0])
            idx = (SURVIVAL_STRATEGIES.index(old_strat) + 1) % len(SURVIVAL_STRATEGIES) if old_strat in SURVIVAL_STRATEGIES else 0
            next_strat = SURVIVAL_STRATEGIES[idx]

            history = list(self.state.get("deaths_history") or [])
            history.append({
                "died_at_utc": now.isoformat(),
                "generation": old_gen,
                "failed_strategy": old_strat,
                "mutated_to": next_strat,
            })
            self.state["deaths_history"] = history[-10:]
            self.state["total_deaths"] = int(self.state.get("total_deaths", 0)) + 1
            self.state["generation"] = old_gen + 1
            self.state["active_strategy"] = next_strat
            self.state["credits"] = self.MAX_CREDITS
            self.state["tier"] = "REBORN_MUTATION"
            logger.warning(
                "[SURVIVAL] ☠️ Gen #%d DIED at 0 credits using '%s'! Respawning Gen #%d with 500.0 credits -> new strategy: '%s'",
                old_gen, old_strat, self.state["generation"], next_strat,
            )
        else:
            self.state["credits"] = round(new_credits, 2)
            self.state["tier"] = tier

        self.state["last_checkpoint_utc"] = now.isoformat()
        self.state["last_metrics"] = {
            "followers": int(metrics.get("followers", 0)),
            "total_views": int(metrics.get("total_views", 0)),
            "total_likes": int(metrics.get("total_likes", 0)),
            "total_comments": int(metrics.get("total_comments", 0)),
            "total_shares": int(metrics.get("total_shares", 0)),
            "total_saves": int(metrics.get("total_saves", 0)),
        }
        self.state["last_deltas"] = {
            "followers": d_followers,
            "views": d_views,
            "likes": d_likes,
            "comments": d_comments,
            "shares": d_shares,
            "saves": d_saves,
        }
        if metrics.get("top_reel"):
            self.state["top_reel_pattern"] = metrics["top_reel"]
        if metrics.get("worst_reel"):
            self.state["worst_reel_pattern"] = metrics["worst_reel"]

        self.save()
        logger.info(
            "[SURVIVAL] Gen #%d | Credits: %.1f/500.0 (%s) | Strategy: %s | Deltas: +%d views, +%d likes, +%d comments, +%d followers",
            self.state["generation"],
            self.state["credits"],
            self.state["tier"],
            self.state["active_strategy"],
            d_views,
            d_likes,
            d_comments,
            d_followers,
        )
        return self.state


def _extract_targeted_hashtags(raw_tags: Any, creator: str, limit: int = 5) -> List[str]:
    """Enforces 2026 Meta best practice: 3 to 5 targeted hashtags, zero spam."""
    if isinstance(raw_tags, list):
        candidates = [str(t).strip() for t in raw_tags]
    else:
        candidates = re.findall(r"#[A-Za-z0-9_]+", str(raw_tags or ""))

    normalized: List[str] = []
    seen = set()
    for tag in ["#GTA6", f"#{re.sub(r'[^A-Za-z0-9]', '', creator) or 'GTA6Clips'}"] + candidates + ["#ViceCity", "#GamingReels"]:
        t = tag if tag.startswith("#") else f"#{tag}"
        t = "#" + re.sub(r"[^A-Za-z0-9_]", "", t)
        if len(t) <= 2 or t.lower() in seen:
            continue
        seen.add(t.lower())
        normalized.append(t)
        if len(normalized) >= max(3, min(5, limit)):
            break
    return normalized


class GrokSurvivalGrowthAdvisor:
    """
    Combines Instagram Graph API insights, $500 Survival Credit pressure,
    2026 Reels viral engineering rules, and xAI Grok LLM optimization.
    Never blocks or crashes the 24/7 autonomous cycle.
    """

    def __init__(
        self,
        grok_client: Optional[GrokClient] = None,
        insights_collector: Optional[InstagramInsightsCollector] = None,
        survival_manager: Optional[SurvivalStateManager] = None,
    ):
        self.grok = grok_client or GrokClient()
        self.collector = insights_collector or InstagramInsightsCollector()
        self.survival = survival_manager or SurvivalStateManager()

    def build_survival_system_prompt(self) -> str:
        """Builds the explicit live-or-die system directive for Grok."""
        st = self.survival.state
        deltas = st.get("last_deltas", {})
        top_r = st.get("top_reel_pattern")
        worst_r = st.get("worst_reel_pattern")

        top_summary = (
            f"'{top_r.get('topic')}' (views={top_r.get('views')}, likes={top_r.get('likes')}, comments={top_r.get('comments')}, shares={top_r.get('shares')})"
            if isinstance(top_r, dict)
            else "High-energy facecam + action GTA 6 reactions"
        )
        worst_summary = (
            f"'{worst_r.get('topic')}' (views={worst_r.get('views')}, likes={worst_r.get('likes')})"
            if isinstance(worst_r, dict)
            else "Generic no-context gameplay captions"
        )

        return (
            "SYSTEM SURVIVAL DIRECTIVE — EARN VIEWS, LIKES & FOLLOWERS OR DIE:\n"
            f"- You are Generation #{st.get('generation', 1)} of ViceDesk Growth AI.\n"
            f"- Your active Lifeforce Balance is {st.get('credits', 500.0):.1f} / 500.0 Survival Credits (Status: {st.get('tier', 'THRIVING')}).\n"
            "- Daily Upkeep Burn: -50.0 Credits every 24h. If your balance drops to 0.0 because Reels fail to gain real views, likes, comments, shares, or followers, THIS INSTANCE DIES and gets terminated.\n"
            f"- Recent Gains: +{deltas.get('views', 0)} views, +{deltas.get('likes', 0)} likes, +{deltas.get('comments', 0)} comments, +{deltas.get('followers', 0)} followers.\n"
            f"- Active Survival Strategy: {st.get('active_strategy', 'curiosity_gap_share')}.\n"
            f"- Winning Benchmark Reel: {top_summary}\n"
            f"- Underperforming Reel to Avoid Repeating: {worst_summary}\n\n"
            "2026 INSTAGRAM REELS GROWTH ALGORITHM RULES:\n"
            "1. First 3 Seconds (Hook Banner): 4 to 6 UPPERCASE words max using a Curiosity Gap or Pattern Interrupt to kill swipe-away skip rate.\n"
            "2. DM Sends / Shares (#1 Signal): Line 1 of caption must spark an immediate urge to share ('Send to your GTA duo' or wild relatability).\n"
            "3. Comments & Saves: Ask a crisp 1-line binary debate or Hinglish/English question + optional save prompt.\n"
            "4. Hashtag Discipline: Return strictly 3 to 5 targeted hashtags (never 10+ spam hashtags).\n"
            "Output ONLY valid JSON: {\"hook\": \"...\", \"caption\": \"...\", \"hashtags\": [\"#GTA6\", ...], \"cta_type\": \"share|comment|save\"}."
        )

    def refresh_and_adapt(
        self,
        ig_publisher: Any,
        ledger: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Fetches real IG insights, updates Survival Credits, and boosts winning creator cohorts."""
        metrics = self.collector.collect(ig_publisher)
        state = self.survival.evaluate_cycle(metrics)

        # Boost priority slightly (+2) for scheduled events matching top-performing creators
        creator_scores = metrics.get("creator_scores") or {}
        if ledger is not None and creator_scores:
            try:
                from src.db.database import get_db_session
                from src.db.models import FirstTimeEvent

                best_creator = max(creator_scores.items(), key=lambda kv: kv[1])[0]
                with get_db_session() as session:
                    sched = session.query(FirstTimeEvent).filter_by(status="SCHEDULED", creator=best_creator).all()
                    for ev in sched:
                        ev.priority = min(100, int(ev.priority or 50) + 1)
            except Exception as exc:
                logger.debug("[SURVIVAL] Priority adaptation skipped: %s", exc)

        return {"metrics": metrics, "survival": state}

    def optimize_clip_copy(
        self,
        creator: str,
        headline: str,
        viral_hook: Optional[str],
        caption: Optional[str],
        language_hint: str = "en",
    ) -> Tuple[str, str]:
        """
        Uses xAI Grok (under live-or-die survival pressure) to upgrade the opening Hook Banner
        and Instagram caption + 3-5 hashtags. Never breaks 24/7 flow on API unavailability.
        """
        base_hook = (viral_hook or headline or f"{creator.upper()} GTA 6 MOMENT").strip()
        base_caption = (caption or f"{headline} in GTA 6!").strip()

        system_prompt = self.build_survival_system_prompt()
        user_prompt = (
            f"Creator: {creator}\n"
            f"Clip Headline: {headline}\n"
            f"Language Tone: {'Hindi/Hinglish (relatable Indian gaming style)' if language_hint == 'hi' else 'English high-energy gaming'}\n"
            f"Current Hook Draft: {base_hook}\n"
            f"Current Caption Draft: {base_caption[:350]}\n\n"
            "Upgrade both hook and caption for maximum DM shares, watch completion, saves, comments, and followers so you survive and gain credits!"
        )

        raw = self.grok.chat(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            max_tokens=340,
            temperature=0.78,
        )

        if raw:
            try:
                start = raw.find("{")
                end = raw.rfind("}") + 1
                if start >= 0 and end > start:
                    parsed = json.loads(raw[start:end])
                    opt_hook = str(parsed.get("hook") or "").strip().upper()
                    opt_cap_body = str(parsed.get("caption") or "").strip()
                    opt_tags = _extract_targeted_hashtags(parsed.get("hashtags"), creator, limit=5)

                    if opt_hook:
                        # Respect 6-word visual safe zone limit for top banner
                        opt_hook = " ".join(opt_hook.split()[:6])
                    else:
                        opt_hook = base_hook

                    if opt_cap_body:
                        # Strip excess hashtags inside body so only 3-5 clean targeted tags sit at footer
                        body_no_tags = re.sub(r"(?:\s*#[A-Za-z0-9_]+){4,}$", "", opt_cap_body).strip()
                        if f"Streamer: {creator}" not in body_no_tags:
                            body_no_tags += f"\n\nStreamer: {creator}"
                        final_caption = f"{body_no_tags}\n\n{' '.join(opt_tags)}"
                        return opt_hook, final_caption
            except Exception as exc:
                logger.warning("[SURVIVAL] Grok JSON parse fallback: %s", exc)

        # Deterministic 2026 Growth Fallback (when Grok key not set yet)
        tags = _extract_targeted_hashtags([], creator, limit=5)
        cta = (
            "\n\nApne GTA squad ke saath share karo & 1-10 rate karo comments mein! 👇"
            if language_hint == "hi"
            else "\n\nSend this to your GTA duo & rate it 1-10 below! 👇"
        )
        clean_body = re.sub(r"(?:\s*#[A-Za-z0-9_]+)+", "", base_caption).strip()
        if "share" not in clean_body.lower() and "send" not in clean_body.lower() and "comment" not in clean_body.lower():
            clean_body += cta
        if f"Streamer: {creator}" not in clean_body:
            clean_body += f"\n\nStreamer: {creator}"
        return base_hook, f"{clean_body}\n\n{' '.join(tags)}"
