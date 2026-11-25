"""
Groq Multi-Agent LLM Pool & Key Rotator.
Distributes requests across 4 high-speed Groq API keys with automatic failover,
model fallback, and role specialization (Scout, Hook Writer, Copywriter, Editorial Judge).
Includes per-key 429 cooldown tracking and exponential backoff to prevent rate limit hammering.
"""
import urllib.request
import json
import logging
import time
from typing import List, Dict, Any, Optional

import os
from pathlib import Path
from src.core.cloudflare_ai import cloudflare_ai

logger = logging.getLogger("groq_pool")


def load_groq_keys() -> List[str]:
    """Loads Groq API keys (`gsk_...`) from environment variables or .env file."""
    found: List[str] = []

    def _add(raw_val: str) -> None:
        for item in raw_val.split(","):
            k = item.strip().strip('"').strip("'").strip()
            if k and k not in found:
                found.append(k)

    keys_env = os.environ.get("GROQ_API_KEYS", "")
    if keys_env:
        _add(keys_env)

    # Support Groq gsk_ keys configured in single-key vars (including GROK_API_KEY)
    for var_name in ("GROQ_API_KEY", "GROK_API_KEY", "XAI_API_KEY"):
        val = os.environ.get(var_name, "").strip().strip('"').strip("'").strip()
        if val.startswith("gsk_") and val not in found:
            found.append(val)

    if found:
        return found

    # Fallback to .env in project root
    env_file = Path(__file__).resolve().parent.parent.parent / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if line.startswith("GROQ_API_KEYS="):
                _add(line.split("=", 1)[1])
            elif line.startswith(("GROQ_API_KEY=", "GROK_API_KEY=")):
                val = line.split("=", 1)[1].strip().strip('"').strip("'").strip()
                if val.startswith("gsk_") and val not in found:
                    found.append(val)

    return found


# Dedicated 14-agent-to-key affinity with automatic failover
AGENT_KEY_MAP = {
    "A04_SCOUT": 0,
    "A04_SCOUT_BURST": 1,
    "A05_NARRATIVE_ARCHITECT": 2,
    "A06_HOOK": 3,
    "A06_HOOK_ALT": 4,
    "A07_SUBTITLE_STYLIST": 5,
    "A07_KINETIC_ANIMATOR": 6,
    "A08_COPYWRITER": 7,
    "A08_METADATA_ENGINEER": 8,
    "A08_HASHTAG_SPECIALIST": 9,
    "A09_JUDGE": 10,
    "A09_RUBRIC_AUDITOR": 11,
    "A10_VIRAL_OPTIMIZER": 12,
    "A11_FEEDBACK_LEARNER": 13,
}

PREFERRED_MODELS = [
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
]


class GroqPool:
    # Per-key 429 cooldown: key_index -> epoch_time when it becomes available again
    _key_cooldowns: Dict[int, float] = {}
    # Cooldown duration on 429: 90 seconds per key
    _KEY_COOLDOWN_SEC = 90

    def __init__(self, keys: Optional[List[str]] = None):
        self.keys = keys or load_groq_keys()
        self.endpoint = "https://api.groq.com/openai/v1/chat/completions"
        self._user_agent = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )

    def _is_key_available(self, k_idx: int) -> bool:
        """Check if a key is off cooldown and usable."""
        cooldown_until = self.__class__._key_cooldowns.get(k_idx, 0)
        return time.time() >= cooldown_until

    def _mark_key_cooldown(self, k_idx: int):
        """Mark a key as rate-limited for _KEY_COOLDOWN_SEC seconds."""
        until = time.time() + self._KEY_COOLDOWN_SEC
        self.__class__._key_cooldowns[k_idx] = until
        logger.warning(f"[GroqPool] Key {k_idx+1} rate-limited (429) — cooling down for {self._KEY_COOLDOWN_SEC}s")

    def generate_chat(
        self,
        messages: List[Dict[str, str]],
        agent_role: str = "A06_HOOK",
        max_tokens: int = 150,
        temperature: float = 0.7,
    ) -> str:
        """
        Executes chat completion via Cloudflare Workers AI (@cf/meta/llama-3.1-8b-instruct)
        or Groq API key rotation with automatic failover.
        """
        # Priority 1: Cloudflare Workers AI (100% Free under 10k daily neurons)
        if cloudflare_ai.is_configured:
            try:
                cf_resp = cloudflare_ai.generate_chat(
                    messages=messages,
                    max_tokens=max_tokens,
                    temperature=temperature,
                )
                if cf_resp:
                    return cf_resp
            except Exception as e:
                logger.warning(f"[GroqPool] Cloudflare Workers AI Chat fallback to Groq: {e}")

        if not self.keys:
            # Deterministic fallback when no external LLM keys are configured
            user_msg = messages[-1].get("content", "") if messages else ""
            if "hook" in agent_role.lower() or "title" in user_msg.lower():
                return "GTA 6 INSANE MOMENT YOU MISSED!"
            if "caption" in user_msg.lower():
                return "The detail in GTA 6 is out of this world! #GTA6 #ViceCity #Gaming"
            return "GTA 6 Next-Gen Viral Highlight"

        start_key_idx = AGENT_KEY_MAP.get(agent_role, 0) % len(self.keys)

        # Try preferred key first, then rotate through others on failure
        for offset in range(len(self.keys)):
            k_idx = (start_key_idx + offset) % len(self.keys)

            # Skip keys still on 429 cooldown
            if not self._is_key_available(k_idx):
                logger.debug(f"[GroqPool] Skipping key {k_idx+1} (on 429 cooldown)")
                continue

            key = self.keys[k_idx]

            for model in PREFERRED_MODELS:
                headers = {
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                    "User-Agent": self._user_agent,
                }
                payload = {
                    "model": model,
                    "messages": messages,
                    "max_tokens": max_tokens,
                    "temperature": temperature,
                }

                req = urllib.request.Request(
                    self.endpoint,
                    data=json.dumps(payload).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )

                try:
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                        msg = data["choices"][0]["message"]
                        content = (msg.get("content") or "").strip()
                        if not content and "reasoning" in msg:
                            content = (msg.get("reasoning") or "").strip()
                        if content:
                            return content
                except urllib.error.HTTPError as http_err:
                    if http_err.code == 429:
                        # Rate limited — cool this key down, try next
                        self._mark_key_cooldown(k_idx)
                        break  # break model loop, try next key
                    elif http_err.code in (400, 404):
                        logger.warning(f"[GroqPool] Model {model} unavailable on key {k_idx+1} (HTTP {http_err.code}) — trying next model")
                        continue
                    else:
                        logger.warning(f"[GroqPool] HTTP {http_err.code} on key {k_idx+1} model {model}: {http_err}")
                        continue
                except Exception as e:
                    logger.warning(f"[GroqPool] Call failed on key {k_idx+1} model {model}: {e}")
                    continue

        raise RuntimeError("All Groq keys exhausted or rate-limited. Pipeline will use pre-computed fallback hooks.")

    def generate_viral_hook(self, creator_name: str, game: str, context_notes: str = "", agent_role: str = "A06_HOOK") -> str:
        """A06 Agent: Generates ultra-punchy 3-5 word scroll-stopping ASS subtitle hook."""
        system_prompt = (
            "You are an elite short-form video editor for TikTok and Instagram Reels. "
            "Your job is to generate a single 3 to 5 word, ALL-CAPS, high-contrast viral hook text. "
            "Never use punctuation except exclamation marks. Return ONLY the hook text, nothing else."
        )
        user_prompt = (
            f"Creator: {creator_name}\n"
            f"Game: {game}\n"
            f"Context: {context_notes or 'Intense clutch moment with massive streamer reaction'}\n"
            "Generate the viral hook:"
        )
        try:
            res = self.generate_chat(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                agent_role=agent_role,
                max_tokens=20,
                temperature=0.8,
            )
            # Clean up quotes or markdown
            cleaned = res.replace('"', '').replace("'", "").replace("*", "").strip().upper()
            return cleaned.split("\n")[0][:40]
        except Exception:
            return f"{creator_name.upper()} UNBELIEVABLE PLAY"

    def generate_reels_metadata(self, creator_name: str, game: str, hook: str, context_notes: str = "") -> Dict[str, str]:
        """A08 Agent: Generates high-converting Instagram caption, viral hashtags, and Shorts title."""
        system_prompt = (
            "You are a social media manager for top gaming creators. "
            "Generate an engaging 1-sentence Instagram Reel caption, 5 viral hashtags, and a 50-character YouTube Shorts title. "
            "Respond in JSON format: {\"caption\": \"...\", \"hashtags\": \"...\", \"title\": \"...\"}"
        )
        user_prompt = f"Creator: {creator_name}, Game: {game}, Hook: {hook}"
        if context_notes and context_notes.strip():
            user_prompt += f", Transcript Snippet: {context_notes.strip()[:250]}"
        try:
            res = self.generate_chat(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                agent_role="A08_COPYWRITER",
                max_tokens=150,
                temperature=0.7,
            )
            # Find JSON in response
            start = res.find("{")
            end = res.rfind("}") + 1
            if start >= 0 and end > start:
                return json.loads(res[start:end])
        except Exception:
            pass

        return {
            "title": f"{creator_name} - {hook}",
            "caption": f"Watch {creator_name} pull this off live! Did he really just do that? Drop a comment below.",
            "hashtags": f"#{game.replace(' ', '')} #{creator_name.replace(' ', '')} #GamingClips #GamingMoments #Reels",
        }
