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
from src.core.resilience import atomic_write_json, redact_secrets

logger = logging.getLogger("grok_survival_optimizer")

SURVIVAL_STATE_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "survival_state.json"
EVOLUTION_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "evolution_config.json"
LEDGER_JSON_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "ledger_state.json"

SURVIVAL_STRATEGIES = [
    "curiosity_gap_share",
    "controversy_comment_bait",
    "save_worthy_secret_breakdown",
    "fast_pattern_interrupt_reaction",
]

HOOK_PRESETS = ("viral_gold", "neon_cyan", "neon_green")
CAPTION_TONES = ("hinglish_story_curiosity", "duo_share_banter", "hot_take_debate")
DRY_REPORT_PATTERNS = (
    "tried to hold up",
    "tried to ",
    "witnesses ",
    "discovers ",
    "punches florida man",
    "in ycd",
    "clipped by vicedesk",
)

GROK_MODELS = [
    "grok-3-mini",
    "grok-3",
    "grok-4",
]


def _clamp_float(val: Any, lo: float, hi: float, default: float) -> float:
    try:
        return round(max(lo, min(hi, float(val))), 3)
    except (TypeError, ValueError):
        return default


def _clamp_int(val: Any, lo: int, hi: int, default: int) -> int:
    try:
        return max(lo, min(hi, int(round(float(val)))))
    except (TypeError, ValueError):
        return default


def score_hook_and_caption(hook: str, caption: str) -> Dict[str, Any]:
    """
    Deterministic viral retention rubric modeled on open-source Reels hook analyzers:
    rewards fast first-3s curiosity gaps, authentic human tone, DM-share triggers,
    debate prompts, and clean 3-5 hashtags; penalizes robotic third-person summaries.
    """
    score = 45
    issues: List[str] = []
    clean_hook = (hook or "").strip()
    clean_cap = (caption or "").strip()
    cap_lower = clean_cap.lower()
    hook_lower = clean_hook.lower()

    hook_words = clean_hook.split()
    if 2 <= len(hook_words) <= 6:
        score += 15
    else:
        issues.append("hook_word_count_not_2_to_6")

    # Curiosity / pattern interrupt markers
    if any(w in hook_lower for w in ("wait", "dekho", "kya", "why", "secret", "pov", "real", "bhai", "impos", "caught", "wrong", "never", "?")):
        score += 10
    if any(pat in cap_lower for pat in DRY_REPORT_PATTERNS):
        score -= 22
        issues.append("dry_literal_news_summary")

    # Lead line punchiness (first 140 chars)
    lead_line = clean_cap.split("\n")[0] if clean_cap else ""
    if 18 <= len(lead_line) <= 150:
        score += 10
    elif len(lead_line) > 190:
        score -= 8
        issues.append("lead_line_too_long")

    # DM-share & comment debate triggers
    has_share = any(w in cap_lower for w in ("share", "send", "bhej", "tag", "duo", "squad", "dost"))
    has_debate = ("?" in clean_cap) or any(w in cap_lower for w in ("comment", "rate", "batao", "kya lagta", "vs", "agree"))
    if has_share:
        score += 12
    else:
        issues.append("missing_share_trigger")
    if has_debate:
        score += 12
    else:
        issues.append("missing_comment_debate")

    tags = re.findall(r"#[A-Za-z0-9_]+", clean_cap)
    if 3 <= len(tags) <= 5:
        score += 6
    else:
        issues.append(f"hashtag_count_{len(tags)}")

    return {
        "score": max(0, min(100, score)),
        "issues": issues,
        "has_share": has_share,
        "has_debate": has_debate,
        "hashtag_count": len(tags),
    }


class EvolutionConfigManager:
    """
    Manages self-evolving editing, framing, subtitle, and copy parameters in
    `data/evolution_config.json`. Changes are bounded & schema-validated so AI
    self-tuning actively modifies Reels output without ever breaking FFmpeg/CI.
    """

    def __init__(self, config_path: Optional[Path] = None):
        self.config_path = Path(config_path) if config_path else EVOLUTION_CONFIG_PATH
        self.config = self._load()

    @staticmethod
    def _default_config() -> Dict[str, Any]:
        return {
            "version": 1,
            "clip_duration_target_sec": 48,
            "hook_style_preset": "viral_gold",
            "hook_font_size": 54,
            "hook_duration_ms": 5500,
            "zoom_factor": 1.15,
            "top_facecam_pct": 0.30,
            "subtitles_mode": "verified_lip_sync_only",
            "caption_tone": "hinglish_story_curiosity",
            "creator_boosts": {
                "CarryisLive": 4,
                "IShowSpeed": 5,
                "Mythpat": 2,
            },
            "winning_hooks": [],
            "avoid_patterns": list(DRY_REPORT_PATTERNS),
            "learned_search_queries": [],
            "learned_hashtags": [],
            "preferred_posting_hours_utc": [],
            "last_mutation_reason": "initial_baseline",
            "adaptation_history": [],
        }

    def _sanitize(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        base = self._default_config()
        out = dict(base)
        out.update(cfg or {})
        out["clip_duration_target_sec"] = _clamp_int(out.get("clip_duration_target_sec"), 28, 72, 48)
        out["hook_font_size"] = _clamp_int(out.get("hook_font_size"), 46, 62, 54)
        out["hook_duration_ms"] = _clamp_int(out.get("hook_duration_ms"), 3500, 7500, 5500)
        out["zoom_factor"] = _clamp_float(out.get("zoom_factor"), 1.05, 1.24, 1.15)
        out["top_facecam_pct"] = _clamp_float(out.get("top_facecam_pct"), 0.28, 0.34, 0.30)

        if out.get("hook_style_preset") not in HOOK_PRESETS:
            out["hook_style_preset"] = "viral_gold"
        if out.get("subtitles_mode") not in ("verified_lip_sync_only", "off"):
            out["subtitles_mode"] = "verified_lip_sync_only"
        if out.get("caption_tone") not in CAPTION_TONES:
            out["caption_tone"] = "hinglish_story_curiosity"

        raw_boosts = out.get("creator_boosts")
        clean_boosts: Dict[str, int] = {}
        if isinstance(raw_boosts, dict):
            for k, v in raw_boosts.items():
                if str(k).strip():
                    clean_boosts[str(k).strip()] = _clamp_int(v, -15, 15, 0)
        out["creator_boosts"] = clean_boosts

        raw_winners = out.get("winning_hooks")
        out["winning_hooks"] = [str(x).strip() for x in (raw_winners or []) if str(x).strip()][:8]

        raw_queries = out.get("learned_search_queries")
        out["learned_search_queries"] = [str(x).strip()[:80] for x in (raw_queries or []) if str(x).strip()][:6]

        raw_ltags = out.get("learned_hashtags")
        clean_ltags: List[str] = []
        for t in (raw_ltags or []):
            s = "#" + re.sub(r"[^A-Za-z0-9_]", "", str(t))
            if len(s) > 2 and s not in clean_ltags:
                clean_ltags.append(s)
        out["learned_hashtags"] = clean_ltags[:8]

        raw_hrs = out.get("preferred_posting_hours_utc")
        out["preferred_posting_hours_utc"] = [
            _clamp_int(h, 0, 23, 12) for h in (raw_hrs or []) if isinstance(h, (int, float))
        ][:6]

        raw_hist = out.get("adaptation_history")
        out["adaptation_history"] = list(raw_hist)[-12:] if isinstance(raw_hist, list) else []
        return out

    def _load(self) -> Dict[str, Any]:
        if self.config_path.exists():
            try:
                loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
                return self._sanitize(loaded)
            except Exception as exc:
                logger.warning("[EVOLUTION] Could not load %s: %s", self.config_path, exc)
        return self._default_config()

    def save(self) -> None:
        self.config = self._sanitize(self.config)
        atomic_write_json(self.config_path, self.config)

    def apply_mutations(self, mutations: Dict[str, Any], reason: str = "metric_feedback") -> Dict[str, Any]:
        """Safely validates, applies, and logs self-modifications to evolution config."""
        before = dict(self.config)
        candidate = dict(self.config)
        changed: Dict[str, Any] = {}

        scalar_keys = (
            "clip_duration_target_sec",
            "hook_style_preset",
            "hook_font_size",
            "hook_duration_ms",
            "zoom_factor",
            "top_facecam_pct",
            "subtitles_mode",
            "caption_tone",
        )
        for k in scalar_keys:
            if k in mutations and mutations[k] is not None:
                candidate[k] = mutations[k]

        if isinstance(mutations.get("creator_boosts_delta"), dict):
            boosts = dict(candidate.get("creator_boosts") or {})
            for cname, delta in mutations["creator_boosts_delta"].items():
                cur = int(boosts.get(cname, 0))
                boosts[cname] = _clamp_int(cur + int(round(float(delta))), -15, 15, cur)
            candidate["creator_boosts"] = boosts

        if isinstance(mutations.get("winning_hooks"), list):
            merged = list(dict.fromkeys([str(h).strip() for h in mutations["winning_hooks"] + candidate.get("winning_hooks", []) if str(h).strip()]))
            candidate["winning_hooks"] = merged[:8]

        for list_k in ("learned_search_queries", "learned_hashtags", "preferred_posting_hours_utc"):
            if isinstance(mutations.get(list_k), list) and mutations[list_k]:
                candidate[list_k] = mutations[list_k]

        sanitized = self._sanitize(candidate)
        for k in scalar_keys:
            if sanitized.get(k) != before.get(k):
                changed[k] = {"from": before.get(k), "to": sanitized.get(k)}

        sanitized["last_mutation_reason"] = str(reason or "metric_feedback")[:160]
        hist = list(sanitized.get("adaptation_history") or [])
        hist.append({
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "reason": sanitized["last_mutation_reason"],
            "changed": changed,
        })
        sanitized["adaptation_history"] = hist[-12:]
        self.config = sanitized
        self.save()
        if changed:
            logger.info("[EVOLUTION] Self-modified config (%s): %s", sanitized["last_mutation_reason"], changed)
        return self.config


def _build_media_creator_map(ledger_path: Optional[Path] = None) -> Dict[str, str]:
    """Maps Instagram remote media_id -> creator name from persisted ledger_state.json."""
    lp = Path(ledger_path) if ledger_path else LEDGER_JSON_PATH
    if not lp.exists():
        return {}
    try:
        data = json.loads(lp.read_text(encoding="utf-8"))
        out: Dict[str, str] = {}
        for ev in data.get("events", []):
            meta = ev.get("metadata_json") or {}
            mid = str(meta.get("media_id") or "").strip()
            creator = str(ev.get("creator") or "").strip()
            if mid and creator:
                out[mid] = creator
        return out
    except Exception:
        return {}


GROQ_CHAT_MODELS = [
    "openai/gpt-oss-120b",
    "llama-3.1-8b-instant",
    "llama-3.3-70b-versatile",
]


class GrokClient:
    """
    Unified Growth LLM Client supporting both xAI Grok (`xai-...`) and
    Groq Cloud (`gsk_...`) OpenAI-compatible endpoints, with safe fallback to
    Cloudflare Workers AI.
    """

    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None):
        if api_key is not None:
            raw_key = api_key
        else:
            raw_key = (
                os.environ.get("XAI_API_KEY", "")
                or os.environ.get("GROK_API_KEY", "")
                or os.environ.get("GROQ_API_KEY", "")
            )
        # Strip accidental whitespace or pasted quotes around secret values
        self.api_key = str(raw_key).strip().strip('"').strip("'").strip()
        self.is_groq = self.api_key.startswith("gsk_")
        if base_url:
            self.base_url = base_url.rstrip("/")
        elif self.is_groq:
            self.base_url = os.environ.get("GROQ_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
        else:
            self.base_url = os.environ.get("XAI_BASE_URL", "https://api.x.ai/v1").rstrip("/")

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
        Calls Groq Cloud (`gsk_...`) or xAI Grok (`xai-...`) API if configured,
        gracefully falling back to Cloudflare Workers AI if unreachable.
        """
        if self.is_configured:
            env_model = os.environ.get("GROK_MODEL", "").strip()
            default_models = GROQ_CHAT_MODELS if self.is_groq else GROK_MODELS
            models = [env_model] + [m for m in default_models if m != env_model] if env_model else list(default_models)
            endpoint = f"{self.base_url}/chat/completions"
            provider_tag = "GROQ" if self.is_groq else "GROK"
            ua = (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                if self.is_groq
                else "ViceDesk-GrokSurvival/1.0"
            )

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
                    "User-Agent": ua,
                }
                req = urllib.request.Request(endpoint, data=payload, headers=headers, method="POST")
                try:
                    with urllib.request.urlopen(req, timeout=25) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                        choices = data.get("choices") or []
                        if choices:
                            msg = choices[0].get("message", {})
                            content = (msg.get("content") or "").strip()
                            if not content and "reasoning" in msg:
                                content = (msg.get("reasoning") or "").strip()
                            if content:
                                logger.info("[%s] Generated growth optimization via model '%s'", provider_tag, model)
                                return content
                except urllib.error.HTTPError as he:
                    err_txt = redact_secrets(he.read().decode("utf-8", errors="ignore"))
                    logger.warning("[%s] Model %s HTTP %s: %s", provider_tag, model, he.code, err_txt[:180])
                    if he.code in (401, 403):
                        break
                except Exception as exc:
                    logger.warning("[%s] Request error on %s: %s", provider_tag, model, redact_secrets(exc)[:180])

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

    def collect(
        self,
        ig_publisher: Any,
        media_limit: int = 5,
        ledger_path: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """
        Collects live account & recent Reels engagement + v21 retention metrics cleanly.
        Caps per-cycle `/insights` calls and aborts immediately on Meta blocks/rate-limits
        so insights collection NEVER triggers spam locks or overwrites metrics with zeros.
        """
        unavailable = {
            "available": False,
            "followers": 0,
            "total_views": 0,
            "total_likes": 0,
            "total_comments": 0,
            "total_shares": 0,
            "total_saves": 0,
            "avg_watch_time_sec": 0.0,
            "creator_scores": {},
            "top_reel": None,
            "worst_reel": None,
            "scored_reels": [],
        }
        if not ig_publisher or getattr(ig_publisher, "dry_run", True) or not getattr(ig_publisher, "access_token", None):
            return unavailable

        token = ig_publisher.access_token
        account_id = ig_publisher.account_id
        base_url = getattr(ig_publisher, "base_url", "https://graph.facebook.com/v19.0")
        media_creator_map = _build_media_creator_map(ledger_path)

        followers: Optional[int] = None
        api_blocked = False
        try:
            acc_data = self._fetch_json(
                f"{base_url}/{account_id}?fields=followers_count,media_count&access_token={token}"
            )
            followers = int(acc_data.get("followers_count") or 0)
        except urllib.error.HTTPError as he:
            err_body = redact_secrets(he.read().decode("utf-8", errors="ignore"))
            logger.warning("[INSIGHTS] Account query HTTP %s: %s", he.code, err_body[:160])
            if any(tok in err_body for tok in ("5258005", "API access blocked", '"code":190', '"code":4', '"code":17')):
                return unavailable
        except Exception as exc:
            logger.debug("[INSIGHTS] Account followers query note: %s", exc)

        reels = []
        try:
            reels = ig_publisher.get_recent_reels(limit=max(1, min(8, media_limit))) or []
        except Exception as exc:
            logger.debug("[INSIGHTS] Recent reels fetch note: %s", exc)

        if followers is None and not reels:
            return unavailable

        total_views = 0
        total_likes = 0
        total_comments = 0
        total_shares = 0
        total_saves = 0
        watch_times_sec: List[float] = []
        scored_reels: List[Dict[str, Any]] = []
        creator_scores: Dict[str, List[float]] = {}

        for r in reels:
            mid = r.get("id")
            likes = int(r.get("like_count") or 0)
            comments = int(r.get("comments_count") or 0)
            views = 0
            reach = 0
            shares = 0
            saves = 0
            avg_watch_sec = 0.0

            # Query at most 2 lightweight batches per reel; stop on first Meta block/rate limit
            if mid and not api_blocked:
                metric_batches = (
                    "views,reach,saved,shares,ig_reels_avg_watch_time",
                    "reach,saved,shares",
                )
                for metric_list in metric_batches:
                    try:
                        ins = self._fetch_json(
                            f"https://graph.facebook.com/v21.0/{mid}/insights?metric={metric_list}&access_token={token}",
                            timeout=8,
                        )
                        for entry in ins.get("data", []):
                            name = entry.get("name", "")
                            vals = entry.get("values") or [{}]
                            raw_val = vals[0].get("value") or 0
                            if name in ("views", "plays"):
                                views = max(views, int(raw_val))
                            elif name == "reach":
                                reach = max(reach, int(raw_val))
                            elif name == "shares":
                                shares = max(shares, int(raw_val))
                            elif name == "saved":
                                saves = max(saves, int(raw_val))
                            elif name == "ig_reels_avg_watch_time":
                                avg_watch_sec = max(avg_watch_sec, round(float(raw_val) / 1000.0, 2))
                        if views > 0 or reach > 0 or shares > 0 or saves > 0 or avg_watch_sec > 0:
                            break
                    except urllib.error.HTTPError as he:
                        err_body = he.read().decode("utf-8", errors="ignore")
                        if any(tok in err_body for tok in ("5258005", "API access blocked", '"code":190', '"code":4', '"code":17')):
                            api_blocked = True
                            break
                    except Exception:
                        continue

            effective_views = views or reach
            total_views += effective_views
            total_likes += likes
            total_comments += comments
            total_shares += shares
            total_saves += saves
            if avg_watch_sec > 0:
                watch_times_sec.append(avg_watch_sec)

            caption = r.get("caption") or ""
            score = (
                effective_views * 0.05
                + likes * 2.0
                + comments * 5.0
                + shares * 8.0
                + saves * 6.0
                + avg_watch_sec * 1.5
            )
            topic = caption.split("\n")[0][:70] if caption else "GTA 6 Gameplay"
            creator_name = media_creator_map.get(str(mid), "")
            if not creator_name:
                m_creator = re.search(r"Streamer:\s*([^\n#]+)", caption)
                if m_creator:
                    creator_name = m_creator.group(1).strip()

            scored_reels.append({
                "id": mid,
                "creator": creator_name or None,
                "topic": topic,
                "timestamp": r.get("timestamp"),
                "views": effective_views,
                "reach": reach,
                "likes": likes,
                "comments": comments,
                "shares": shares,
                "saves": saves,
                "avg_watch_time_sec": avg_watch_sec,
                "score": round(score, 2),
            })

            if creator_name:
                creator_scores.setdefault(creator_name, []).append(score)

        scored_reels.sort(key=lambda x: x["score"], reverse=True)
        creator_avg = {c: round(sum(vals) / len(vals), 2) for c, vals in creator_scores.items() if vals}
        mean_watch = round(sum(watch_times_sec) / len(watch_times_sec), 2) if watch_times_sec else 0.0

        return {
            "available": True,
            "followers": followers,
            "total_views": total_views,
            "total_likes": total_likes,
            "total_comments": total_comments,
            "total_shares": total_shares,
            "total_saves": total_saves,
            "avg_watch_time_sec": mean_watch,
            "creator_scores": creator_avg,
            "top_reel": scored_reels[0] if scored_reels else None,
            "worst_reel": scored_reels[-1] if len(scored_reels) > 1 else None,
            "scored_reels": scored_reels[:10],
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
            "last_niche_analysis_utc": None,
            "niche_insights_summary": {},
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
        atomic_write_json(self.state_path, self.state)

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


def _extract_targeted_hashtags(
    raw_tags: Any,
    creator: str,
    limit: int = 5,
    extra_learned: Optional[List[str]] = None,
) -> List[str]:
    """Enforces 2026 Meta best practice: 3 to 5 targeted hashtags, zero spam."""
    if isinstance(raw_tags, list):
        candidates = [str(t).strip() for t in raw_tags]
    else:
        candidates = re.findall(r"#[A-Za-z0-9_]+", str(raw_tags or ""))

    learned = [str(t).strip() for t in (extra_learned or []) if str(t).strip()]
    normalized: List[str] = []
    seen = set()
    for tag in ["#GTA6", f"#{re.sub(r'[^A-Za-z0-9]', '', creator) or 'GTA6Clips'}"] + candidates + learned + ["#ViceCity", "#GamingReels"]:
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
    Combines Instagram Graph API v21 retention insights, $500 Survival Credit pressure,
    self-modifying pipeline config (`data/evolution_config.json`), 2026 Reels viral rules,
    and xAI Grok LLM optimization. Never blocks or crashes the 24/7 autonomous cycle.
    """

    def __init__(
        self,
        grok_client: Optional[GrokClient] = None,
        insights_collector: Optional[InstagramInsightsCollector] = None,
        survival_manager: Optional[SurvivalStateManager] = None,
        evolution_manager: Optional[EvolutionConfigManager] = None,
        niche_engine: Optional[Any] = None,
    ):
        self.grok = grok_client or GrokClient()
        self.collector = insights_collector or InstagramInsightsCollector()
        self.survival = survival_manager or SurvivalStateManager()
        self.evolution = evolution_manager or EvolutionConfigManager()
        self.niche_engine = niche_engine

    def _get_niche_engine(self) -> Any:
        if self.niche_engine is None:
            from src.analytics.niche_intelligence import NicheIntelligenceEngine
            self.niche_engine = NicheIntelligenceEngine()
        return self.niche_engine

    def build_survival_system_prompt(self) -> str:
        """Builds the explicit live-or-die system directive with active self-tuned & niche-learned parameters."""
        st = self.survival.state
        evo = self.evolution.config
        deltas = st.get("last_deltas", {})
        top_r = st.get("top_reel_pattern")
        worst_r = st.get("worst_reel_pattern")
        niche = st.get("niche_insights_summary") or {}

        top_summary = (
            f"'{top_r.get('topic')}' (views={top_r.get('views')}, likes={top_r.get('likes')}, "
            f"comments={top_r.get('comments')}, shares={top_r.get('shares')}, avg_watch={top_r.get('avg_watch_time_sec', 0)}s)"
            if isinstance(top_r, dict)
            else "High-energy facecam + action GTA 6 reactions"
        )
        worst_summary = (
            f"'{worst_r.get('topic')}' (views={worst_r.get('views')}, likes={worst_r.get('likes')}, avg_watch={worst_r.get('avg_watch_time_sec', 0)}s)"
            if isinstance(worst_r, dict)
            else "Generic dry no-context news summaries"
        )
        winners_bank = ", ".join(evo.get("winning_hooks", [])[:4]) or "None mined yet"
        niche_hooks = ", ".join((niche.get("ig_niche_hooks") or [])[:3]) or "N/A"
        yt_winners = ", ".join((niche.get("yt_top_creators") or [])[:3]) or "IShowSpeed, CarryisLive, Mythpat"
        niche_tags = ", ".join((evo.get("learned_hashtags") or [])[:5]) or "#GTA6, #ViceCity, #GamingReels"

        return (
            "SYSTEM SURVIVAL DIRECTIVE — EARN VIEWS, LIKES & FOLLOWERS OR DIE:\n"
            f"- You are Generation #{st.get('generation', 1)} of ViceDesk Self-Evolving Growth AI.\n"
            f"- Your active Lifeforce Balance is {st.get('credits', 500.0):.1f} / 500.0 Survival Credits (Status: {st.get('tier', 'THRIVING')}).\n"
            "- Daily Upkeep Burn: -50.0 Credits every 24h. If your balance drops to 0.0 because Reels fail to gain real views, likes, comments, shares, or followers, THIS INSTANCE DIES and gets terminated.\n"
            f"- Recent Gains: +{deltas.get('views', 0)} views, +{deltas.get('likes', 0)} likes, +{deltas.get('comments', 0)} comments, +{deltas.get('followers', 0)} followers.\n"
            f"- Active Survival Strategy: {st.get('active_strategy', 'curiosity_gap_share')} | Caption Tone: {evo.get('caption_tone')}\n"
            f"- Current Auto-Tuned Edit Config: duration={evo.get('clip_duration_target_sec')}s, zoom={evo.get('zoom_factor')}x, preset={evo.get('hook_style_preset')}, subtitles={evo.get('subtitles_mode')}\n"
            f"- Winning Own Reel: {top_summary}\n"
            f"- Underperforming Own Reel to Avoid Repeating: {worst_summary}\n"
            f"- Niche Competitors (GTA 6 / Gaming Creators ONLY) Top Hooks: {niche_hooks}\n"
            f"- YouTube Niche Top Performers: {yt_winners} | Proven Niche Tags: {niche_tags}\n"
            f"- Top Mined Hook Structures: {winners_bank}\n\n"
            "2026 INSTAGRAM REELS GROWTH ALGORITHM RULES:\n"
            "1. First 3 Seconds (Hook Banner): 3 to 6 UPPERCASE words max using a Curiosity Gap, POV, or Pattern Interrupt — NEVER dry press-release phrasing like 'X tried to hold up Y'.\n"
            "2. Organic Story Caption: Sound like a real gaming creator/fan reacting ('Bhai yeh end mein kya hua?!' / 'No way he actually tried this 💀'). FORBIDDEN: stiff third-person literal summaries.\n"
            "3. DM Sends / Shares (#1 Signal) + Comment Debate: Spark an immediate tag/share urge AND ask one crisp question people want to argue in comments.\n"
            "4. Hashtag Discipline: Return strictly 3 to 5 targeted niche hashtags (never 10+ spam hashtags).\n"
            "Output ONLY valid JSON: {\"hook\": \"...\", \"caption\": \"...\", \"hashtags\": [\"#GTA6\", ...], \"cta_type\": \"share|comment|save\"}."
        )

    def _propose_evolution_mutations(
        self,
        metrics: Dict[str, Any],
        state: Dict[str, Any],
        niche_context: Optional[Dict[str, Any]] = None,
    ) -> Tuple[Dict[str, Any], str]:
        """
        Asks Grok (with Cloudflare fallback + deterministic heuristic safety net) to observe
        own IG 110% insights, niche IG creator patterns, & YouTube niche insights, and self-modify parameters.
        """
        cur = self.evolution.config
        avg_watch = float(metrics.get("avg_watch_time_sec") or 0.0)
        top_reel = metrics.get("top_reel") or {}
        worst_reel = metrics.get("worst_reel") or {}
        creator_scores = metrics.get("creator_scores") or {}
        niche_ctx = niche_context or {}
        niche_ig = niche_ctx.get("niche_ig") or {}
        yt_niche = niche_ctx.get("yt_niche") or {}

        winners_to_store: List[str] = []
        if isinstance(top_reel, dict) and float(top_reel.get("score") or 0) > 0 and top_reel.get("topic"):
            winners_to_store.append(str(top_reel["topic"])[:70])

        prompt = (
            "Observe own 110% Instagram Reels insights + GTA 6 niche creator competitors + YouTube niche insights and self-edit pipeline parameters to maximize views, watch time, shares, likes & followers:\n"
            f"Survival State: Gen #{state.get('generation')} | Credits={state.get('credits')}/500 ({state.get('tier')}) | Strategy={state.get('active_strategy')}\n"
            f"Account Totals: followers={metrics.get('followers')}, views={metrics.get('total_views')}, likes={metrics.get('total_likes')}, "
            f"comments={metrics.get('total_comments')}, shares={metrics.get('total_shares')}, saves={metrics.get('total_saves')}, avg_watch_sec={avg_watch}\n"
            f"Creator Avg Scores: {json.dumps(creator_scores)}\n"
            f"Best Own Reel: {json.dumps(top_reel)}\n"
            f"Worst Own Reel: {json.dumps(worst_reel)}\n"
            f"IG Niche Creators Benchmark: hooks={json.dumps(niche_ig.get('top_hooks', [])[:3])}, tags={json.dumps(niche_ig.get('top_hashtags', [])[:5])}, cta={json.dumps(niche_ig.get('winning_cta_traits', {}))}\n"
            f"YouTube Niche Benchmark: top_creators={json.dumps(yt_niche.get('top_niche_creators', [])[:4])}, rec_short_dur={yt_niche.get('recommended_short_duration_sec', 0)}s\n"
            f"Current Tunable Config: clip_duration_target_sec={cur['clip_duration_target_sec']} (28..72), "
            f"hook_style_preset={cur['hook_style_preset']} (viral_gold|neon_cyan|neon_green), "
            f"hook_duration_ms={cur['hook_duration_ms']} (3500..7500), "
            f"zoom_factor={cur['zoom_factor']} (1.05..1.24), "
            f"top_facecam_pct={cur['top_facecam_pct']} (0.28..0.34), "
            f"caption_tone={cur['caption_tone']} (hinglish_story_curiosity|duo_share_banter|hot_take_debate).\n\n"
            "Return ONLY valid JSON with bounded edits: "
            "{\"clip_duration_target_sec\": int, \"hook_style_preset\": str, \"hook_duration_ms\": int, "
            "\"zoom_factor\": float, \"caption_tone\": str, \"creator_boosts_delta\": {\"Creator\": int}, \"rationale\": str}."
        )

        raw = self.grok.chat(
            [
                {"role": "system", "content": self.build_survival_system_prompt()},
                {"role": "user", "content": prompt},
            ],
            max_tokens=260,
            temperature=0.45,
        )
        if raw:
            try:
                s_idx = raw.find("{")
                e_idx = raw.rfind("}") + 1
                if s_idx >= 0 and e_idx > s_idx:
                    parsed = json.loads(raw[s_idx:e_idx])
                    if winners_to_store:
                        parsed["winning_hooks"] = winners_to_store
                    reason = str(parsed.get("rationale") or f"ai_adapted_gen_{state.get('generation', 1)}")
                    return parsed, reason
            except Exception as exc:
                logger.debug("[EVOLUTION] AI mutation JSON parse skipped: %s", exc)

        # Deterministic metric-driven self-tuning fallback when AI keys aren't active
        mutations: Dict[str, Any] = {}
        reasons: List[str] = []
        if winners_to_store:
            mutations["winning_hooks"] = winners_to_store

        cur_dur = int(cur.get("clip_duration_target_sec", 48))
        yt_rec_dur = int(yt_niche.get("recommended_short_duration_sec") or 0)
        if avg_watch > 0 and avg_watch < 10.0 and cur_dur > 36:
            mutations["clip_duration_target_sec"] = max(34, cur_dur - 6)
            mutations["zoom_factor"] = min(1.22, float(cur.get("zoom_factor", 1.15)) + 0.03)
            reasons.append(f"low_watch_{avg_watch}s->tighter_pacing")
        elif avg_watch >= 18.0 and cur_dur < 62:
            mutations["clip_duration_target_sec"] = min(64, cur_dur + 4)
            reasons.append(f"strong_watch_{avg_watch}s->allow_payoff")
        elif 28 <= yt_rec_dur <= 64 and abs(yt_rec_dur - cur_dur) >= 6:
            mutations["clip_duration_target_sec"] = int(round((cur_dur + yt_rec_dur) / 2.0))
            reasons.append(f"yt_niche_pacing->{mutations['clip_duration_target_sec']}s")

        if state.get("tier") in ("HUNGRY", "CRITICAL", "REBORN_MUTATION") or int(metrics.get("total_views") or 0) == 0:
            rotate_allowed = True
            hist = cur.get("adaptation_history") or []
            if hist:
                try:
                    last_rot = datetime.fromisoformat(str(hist[-1].get("timestamp_utc", "")).replace("Z", "+00:00"))
                    if (datetime.now(timezone.utc) - last_rot).total_seconds() < 10800 and hist[-1].get("changed"):
                        rotate_allowed = False
                except Exception:
                    pass
            if rotate_allowed:
                next_preset = HOOK_PRESETS[(HOOK_PRESETS.index(cur["hook_style_preset"]) + 1) % len(HOOK_PRESETS)]
                next_tone = CAPTION_TONES[(CAPTION_TONES.index(cur["caption_tone"]) + 1) % len(CAPTION_TONES)]
                mutations["hook_style_preset"] = next_preset
                mutations["caption_tone"] = next_tone
                reasons.append("rotate_hook_preset_and_tone")

        if creator_scores:
            best_c = max(creator_scores.items(), key=lambda kv: kv[1])
            worst_c = min(creator_scores.items(), key=lambda kv: kv[1])
            deltas: Dict[str, int] = {}
            if best_c[1] > 0:
                deltas[best_c[0]] = 2
            if len(creator_scores) > 1 and worst_c[0] != best_c[0] and worst_c[1] <= 0.5:
                deltas[worst_c[0]] = -1
            if deltas:
                mutations["creator_boosts_delta"] = deltas
                reasons.append(f"boost_{best_c[0]}")

        return mutations, (", ".join(reasons) or "steady_state_check")

    def refresh_and_adapt(
        self,
        ig_publisher: Any,
        ledger: Optional[Any] = None,
        min_insights_interval_sec: int = 7200,
        enable_niche_discovery: bool = False,
        publish_health_state: Optional[Dict[str, Any]] = None,
        min_niche_interval_sec: int = 21600,
    ) -> Dict[str, Any]:
        """
        Fetches Graph API v21 insights (throttled every 2h), updates Survival Credits,
        optionally runs cross-platform niche IG + YouTube analysis (throttled every 6h),
        self-tunes config, generates persistent intelligence reports, and boosts winning creators.
        """
        now_utc = datetime.now(timezone.utc)
        last_ins_raw = self.survival.state.get("last_insights_fetch_utc")
        insights_due = True
        if last_ins_raw and min_insights_interval_sec > 0:
            try:
                last_ins_dt = datetime.fromisoformat(str(last_ins_raw).replace("Z", "+00:00"))
                if (now_utc - last_ins_dt).total_seconds() < min_insights_interval_sec:
                    insights_due = False
            except Exception:
                pass

        if insights_due:
            metrics = self.collector.collect(ig_publisher)
            if metrics.get("available"):
                self.survival.state["last_insights_fetch_utc"] = now_utc.isoformat()
        else:
            metrics = {"available": False, "skipped_cooldown": True}

        niche_due = enable_niche_discovery
        if niche_due and min_niche_interval_sec > 0 and self.survival.state.get("last_niche_analysis_utc"):
            try:
                last_niche_dt = datetime.fromisoformat(str(self.survival.state["last_niche_analysis_utc"]).replace("Z", "+00:00"))
                if (now_utc - last_niche_dt).total_seconds() < min_niche_interval_sec:
                    niche_due = False
            except Exception:
                pass

        niche_ig: Dict[str, Any] = {}
        yt_niche: Dict[str, Any] = {}
        own_ig_deep: Dict[str, Any] = {}
        report: Optional[Dict[str, Any]] = None

        if niche_due:
            engine = self._get_niche_engine()
            own_ig_deep = engine.analyze_own_instagram(ig_publisher, metrics)
            niche_ig = engine.analyze_instagram_niche_creators(ig_publisher)
            yt_niche = engine.analyze_youtube_niche_insights(
                queries=self.evolution.config.get("learned_search_queries") or None
            )
            self.survival.state["last_niche_analysis_utc"] = now_utc.isoformat()
            self.survival.state["niche_insights_summary"] = {
                "ig_niche_hooks": niche_ig.get("top_hooks", [])[:4],
                "ig_niche_hashtags": niche_ig.get("top_hashtags", [])[:6],
                "yt_top_creators": yt_niche.get("top_niche_creators", [])[:5],
                "yt_recommended_short_sec": yt_niche.get("recommended_short_duration_sec", 0),
                "own_peak_hours_utc": (own_ig_deep.get("account") or {}).get("peak_active_hours_utc", []),
            }

        state = self.survival.evaluate_cycle(metrics)

        applied_mutations: Dict[str, Any] = {}
        mutation_reason = "steady_state_check"
        if metrics.get("available") or niche_due:
            mutations, mutation_reason = self._propose_evolution_mutations(
                metrics,
                state,
                niche_context={"own_ig": own_ig_deep, "niche_ig": niche_ig, "yt_niche": yt_niche},
            )
            # Merge learned cross-platform niche intelligence directly into evolution_config.json
            if yt_niche.get("top_niche_creators"):
                mutations.setdefault(
                    "learned_search_queries",
                    [f"{c} GTA 6 gameplay reaction" for c in yt_niche["top_niche_creators"][:3]],
                )
            if niche_ig.get("top_hashtags"):
                mutations.setdefault("learned_hashtags", niche_ig["top_hashtags"][:6])
            best_hours = (own_ig_deep.get("account") or {}).get("peak_active_hours_utc")
            if best_hours:
                mutations.setdefault("preferred_posting_hours_utc", best_hours[:4])

            if mutations:
                applied_mutations = mutations
                self.evolution.apply_mutations(mutations, reason=mutation_reason)
            else:
                self.evolution.save()
        else:
            self.evolution.save()

        if niche_due:
            engine = self._get_niche_engine()
            report = engine.synthesize_learning_report(
                own_ig=own_ig_deep or engine.analyze_own_instagram(None, metrics),
                niche_ig=niche_ig,
                yt_niche=yt_niche,
                survival_state=state,
                evolution_config=self.evolution.config,
                publish_health=publish_health_state,
                applied_mutations=applied_mutations,
                mutation_reason=mutation_reason,
            )

        # Apply accumulated creator boosts + Graph API winners to SCHEDULED ledger events
        creator_boosts = dict(self.evolution.config.get("creator_boosts") or {})
        creator_scores = metrics.get("creator_scores") or {}
        if creator_scores:
            best_creator = max(creator_scores.items(), key=lambda kv: kv[1])[0]
            creator_boosts[best_creator] = max(creator_boosts.get(best_creator, 0), 3)

        if ledger is not None and creator_boosts:
            try:
                from src.db.database import get_db_session
                from src.db.models import FirstTimeEvent

                with get_db_session() as session:
                    sched = session.query(FirstTimeEvent).filter_by(status="SCHEDULED").all()
                    for ev in sched:
                        boost = int(creator_boosts.get(ev.creator, 0))
                        if boost:
                            ev.priority = max(10, min(100, int(ev.priority or 50) + boost))
            except Exception as exc:
                logger.debug("[SURVIVAL] Priority adaptation skipped: %s", exc)

        return {
            "metrics": metrics,
            "survival": state,
            "evolution": self.evolution.config,
            "report": report,
        }

    def generate_offline_niche_report(
        self,
        publish_health_state: Optional[Dict[str, Any]] = None,
        run_youtube_discovery: bool = True,
        min_niche_interval_sec: int = 21600,
    ) -> Optional[Dict[str, Any]]:
        """
        Safely updates YouTube niche insights (throttled) and persists the
        self-healing & self-learning report even when Instagram publishing is paused.
        """
        now_utc = datetime.now(timezone.utc)
        yt_due = run_youtube_discovery
        if yt_due and min_niche_interval_sec > 0 and self.survival.state.get("last_niche_analysis_utc"):
            try:
                last_niche_dt = datetime.fromisoformat(str(self.survival.state["last_niche_analysis_utc"]).replace("Z", "+00:00"))
                if (now_utc - last_niche_dt).total_seconds() < min_niche_interval_sec:
                    yt_due = False
            except Exception:
                pass

        engine = self._get_niche_engine()
        yt_niche: Dict[str, Any] = {}
        applied_mutations: Dict[str, Any] = {}
        reason = "platform_paused_health_report"
        if yt_due:
            yt_niche = engine.analyze_youtube_niche_insights(
                queries=self.evolution.config.get("learned_search_queries") or None
            )
            self.survival.state["last_niche_analysis_utc"] = now_utc.isoformat()
            summary = dict(self.survival.state.get("niche_insights_summary") or {})
            if yt_niche.get("top_niche_creators"):
                summary["yt_top_creators"] = yt_niche["top_niche_creators"][:5]
                summary["yt_recommended_short_sec"] = yt_niche.get("recommended_short_duration_sec", 0)
                applied_mutations["learned_search_queries"] = [
                    f"{c} GTA 6 gameplay reaction" for c in yt_niche["top_niche_creators"][:3]
                ]
                reason = "youtube_niche_learning_while_ig_paused"
                self.evolution.apply_mutations(applied_mutations, reason=reason)
            self.survival.state["niche_insights_summary"] = summary
            self.survival.save()

        prior_report: Dict[str, Any] = {}
        if engine.report_json_path.exists():
            try:
                loaded_rep = json.loads(engine.report_json_path.read_text(encoding="utf-8"))
                if isinstance(loaded_rep, dict):
                    prior_report = loaded_rep
            except Exception:
                pass

        return engine.synthesize_learning_report(
            own_ig=prior_report.get("own_instagram") or {"available": False, "creator_scores": {}},
            niche_ig=prior_report.get("niche_instagram") or {"available": False},
            yt_niche=yt_niche or prior_report.get("youtube_niche") or {"available": False},
            survival_state=self.survival.state,
            evolution_config=self.evolution.config,
            publish_health=publish_health_state,
            applied_mutations=applied_mutations,
            mutation_reason=reason,
        )

    @staticmethod
    def _build_human_fallback_copy(
        creator: str,
        headline: str,
        transcript_text: str,
        language_hint: str,
        tone: str,
    ) -> Tuple[str, str]:
        """Generates conversational Hinglish/English hook & caption without robotic news summaries."""
        low_hl = (headline or "").lower()
        snippet = " ".join((transcript_text or "").strip().split()[:14])

        if "gun store" in low_hl or "robs" in low_hl:
            hook = "STORE OWNER PULLED A SHOTGUN 💀" if language_hint != "hi" else "CARRY KE SAATH KYA HUA 💀"
            body = (
                f"{creator} thought this robbery was going to be easy money… wait till the cashier reaches under the counter 😭"
                if language_hint != "hi"
                else f"{creator} lootne gaya tha aur dukaan wale ne ulta hisaab barabar kar diya 💀😂"
            )
        elif "airport" in low_hl or "jet" in low_hl:
            hook = "CAN YOU ACTUALLY STEAL THIS JET?"
            body = f"Vice City Airport security is NO joke — watch {creator} try to clear the runway alive ✈️"
        elif "police" in low_hl or "swat" in low_hl or "cctv" in low_hl or "wanted" in low_hl:
            hook = "DON'T LET THE CAMERAS SEE YOU 🚨"
            body = f"{creator} didn't expect GTA 6 cops to lock onto him this fast — pure panic on the escape 🚨"
        elif "shark" in low_hl or "ocean" in low_hl:
            hook = "WRONG TIME TO SWIM OUT HERE 🦈"
            body = f"Deep water in Vice City hits different when a hammerhead spawns right behind {creator} 🦈"
        elif "supercar" in low_hl or "bridge" in low_hl or "tire" in low_hl or "lowrider" in low_hl:
            hook = "WAIT FOR THAT TOP SPEED CRASH 🏎️"
            body = f"{creator} pushed the physics engine way past 100% until everything went sideways 🏎️💨"
        else:
            hook = f"{creator.upper()} WAS NOT READY FOR THIS"
            body = f"Watch {creator} completely lose control the moment everything pops off in Vice City 😳"

        if snippet and len(snippet) >= 12:
            body += f'\n\n"{snippet}..."'

        if language_hint == "hi":
            cta = "Apne GTA duo ko bhej aur 1-10 rate kar comments mein — aage kiska clip chahiye? 👇"
        elif tone == "hot_take_debate":
            cta = "Genius AI realism or way too chaotic for GTA 6? Argue below & send to your duo 👇"
        else:
            cta = "Send this to the friend you'd trust in a 5-star chase & rate it 1-10 👇"

        tags = _extract_targeted_hashtags([], creator, limit=5)
        return " ".join(hook.split()[:6]), f"{body}\n\n{cta}\n\nStreamer: {creator}\n\n{' '.join(tags)}"

    def optimize_clip_copy(
        self,
        creator: str,
        headline: str,
        viral_hook: Optional[str],
        caption: Optional[str],
        language_hint: str = "en",
        transcript_text: str = "",
        duration_sec: Optional[float] = None,
        lip_sync_verified: bool = False,
    ) -> Tuple[str, str]:
        """
        Uses xAI Grok (under live-or-die survival pressure + real clip transcript)
        to craft an authentic hook banner and conversational Instagram caption + 3-5 hashtags.
        Auto-rewrites dry news summaries and never blocks 24/7 execution.
        """
        base_hook = (viral_hook or headline or f"{creator.upper()} GTA 6 MOMENT").strip()
        base_caption = (caption or f"{headline} in GTA 6!").strip()
        tone = str(self.evolution.config.get("caption_tone", "hinglish_story_curiosity"))

        transcript_excerpt = " ".join((transcript_text or "").split()[:60])
        dur_note = f"{duration_sec:.0f}s" if duration_sec else "45-60s"

        system_prompt = self.build_survival_system_prompt()
        user_prompt = (
            f"Creator: {creator}\n"
            f"Clip Context / Headline: {headline}\n"
            f"Clip Duration: {dur_note} | Lip-Sync Verified: {lip_sync_verified}\n"
            f"Actual Spoken Words in Clip: {transcript_excerpt or 'Action / reaction highlights'}\n"
            f"Language Style: {'Hinglish/Hindi conversational gaming vibe (like CarryMinati/Mythpat comments)' if language_hint == 'hi' else 'Raw, witty English gaming Reels voice'}\n"
            f"Preferred Tone Mode: {tone}\n"
            f"Draft Hook (improve if boring): {base_hook}\n"
            f"Draft Caption (avoid literal news phrasing): {base_caption[:320]}\n\n"
            "Write a super clickable 3-6 word Hook Banner and an engaging, authentic Instagram caption (zero robotic 'X tried to Y' wording) + 3-5 hashtags!"
        )

        raw = self.grok.chat(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            max_tokens=360,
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
                    opt_tags = _extract_targeted_hashtags(
                        parsed.get("hashtags"),
                        creator,
                        limit=5,
                        extra_learned=self.evolution.config.get("learned_hashtags"),
                    )

                    if opt_hook:
                        opt_hook = " ".join(opt_hook.split()[:6])
                    else:
                        opt_hook = base_hook

                    if opt_cap_body:
                        body_no_tags = re.sub(r"(?:\s*#[A-Za-z0-9_]+){4,}$", "", opt_cap_body).strip()
                        if f"Streamer: {creator}" not in body_no_tags:
                            body_no_tags += f"\n\nStreamer: {creator}"
                        final_caption = f"{body_no_tags}\n\n{' '.join(opt_tags)}"
                        rubric = score_hook_and_caption(opt_hook, final_caption)
                        if rubric["score"] >= 60:
                            return opt_hook, final_caption
                        logger.info("[SURVIVAL] Draft scored %d/100 (%s); upgrading to conversational copy.", rubric["score"], rubric["issues"])
            except Exception as exc:
                logger.warning("[SURVIVAL] Grok JSON parse fallback: %s", exc)

        # Evaluate raw draft vs dynamic conversational Hinglish/English upgrade
        tags = _extract_targeted_hashtags([], creator, limit=5, extra_learned=self.evolution.config.get("learned_hashtags"))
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
        candidate_cap = f"{clean_body}\n\n{' '.join(tags)}"

        draft_rubric = score_hook_and_caption(base_hook, candidate_cap)
        if draft_rubric["score"] >= 68 and "dry_literal_news_summary" not in draft_rubric["issues"]:
            return " ".join(base_hook.split()[:6]), candidate_cap

        return self._build_human_fallback_copy(
            creator=creator,
            headline=headline,
            transcript_text=transcript_text,
            language_hint=language_hint,
            tone=tone,
        )
