"""
Cloudflare Workers AI Client.
Provides 100% serverless GPU inference powered by Cloudflare's 10,000 free Neurons/day:
- Audio Transcription via @cf/openai/whisper
- Viral Copywriting & Hook Generation via @cf/meta/llama-3.1-8b-instruct
Includes automatic fallback to Groq or local heuristics if credentials are absent.
"""
import os
import re
import json
import logging
import urllib.request
import urllib.error
from pathlib import Path
from typing import List, Dict, Any, Optional

logger = logging.getLogger("cloudflare_ai")


def _parse_vtt_timestamp_ms(ts: str) -> Optional[int]:
    """Parses WebVTT timestamp (HH:MM:SS.mmm or MM:SS.mmm) into milliseconds."""
    parts = ts.strip().replace(",", ".").split(":")
    try:
        if len(parts) == 3:
            hrs, mins, secs = int(parts[0]), int(parts[1]), float(parts[2])
        elif len(parts) == 2:
            hrs, mins, secs = 0, int(parts[0]), float(parts[1])
        else:
            return None
        return max(0, int(round((hrs * 3600 + mins * 60 + secs) * 1000)))
    except (TypeError, ValueError):
        return None


def _parse_vtt_to_words(vtt_text: str) -> List[Dict[str, Any]]:
    """
    Converts Cloudflare Whisper WebVTT cues into speech-locked word timings.
    Rejects overly long or abnormal-rate cues so subtitles never drift across silent footage.
    """
    if not vtt_text or "-->" not in vtt_text:
        return []

    words: List[Dict[str, Any]] = []
    blocks = re.split(r"\r?\n\s*\r?\n", vtt_text.strip())
    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        ts_idx = next((i for i, ln in enumerate(lines) if "-->" in ln), None)
        if ts_idx is None:
            continue
        ts_line = lines[ts_idx]
        m = re.match(r"([0-9:.]+)\s*-->\s*([0-9:.]+)", ts_line)
        if not m:
            continue
        start_ms = _parse_vtt_timestamp_ms(m.group(1))
        end_ms = _parse_vtt_timestamp_ms(m.group(2))
        if start_ms is None or end_ms is None or end_ms <= start_ms:
            continue

        cue_dur_ms = end_ms - start_ms
        # Reject huge cues > 7.5s where Whisper merges silences into speech
        if cue_dur_ms > 7500:
            continue

        cue_text = " ".join(lines[ts_idx + 1 :]).strip()
        cue_text = re.sub(r"<[^>]+>", "", cue_text).strip()
        tokens = [t for t in cue_text.split() if t]
        if not tokens:
            continue

        wps = len(tokens) / max(0.2, cue_dur_ms / 1000.0)
        if wps < 0.55 or wps > 7.5:
            continue

        total_chars = sum(max(1, len(t)) for t in tokens)
        cursor_ms = float(start_ms)
        for tok in tokens:
            share = max(1, len(tok)) / float(total_chars)
            w_dur = max(90.0, cue_dur_ms * share)
            w_start = int(round(cursor_ms))
            w_end = min(end_ms, max(w_start + 90, int(round(cursor_ms + w_dur))))
            words.append({"word": tok, "start_ms": w_start, "end_ms": w_end})
            cursor_ms += w_dur

    return words


class CloudflareWorkersAI:
    def __init__(
        self,
        account_id: Optional[str] = None,
        api_token: Optional[str] = None,
    ):
        self.account_id = account_id or os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
        self.api_token = api_token or os.environ.get("CLOUDFLARE_API_TOKEN", "")
        self.base_url = "https://api.cloudflare.com/client/v4/accounts"

    @property
    def is_configured(self) -> bool:
        return bool(self.account_id and self.api_token)

    def transcribe_audio(
        self,
        audio_path: str,
        model: str = "@cf/openai/whisper",
        duration_ms: int = 40000,
    ) -> Dict[str, Any]:
        """
        Transcribes audio file using Cloudflare Workers AI Whisper.
        Consumes ~41-50 Neurons per audio minute (100% free under daily 10,000 allowance).
        Returns dict with "text" and "words" (word, start_ms, end_ms).
        """
        if not self.is_configured:
            logger.debug("[CloudflareAI] Account ID or API Token missing; skipping Workers AI Whisper.")
            return {"text": "", "words": []}

        p = Path(audio_path)
        if not p.exists() or p.stat().st_size < 500:
            return {"text": "", "words": []}

        url = f"{self.base_url}/{self.account_id}/ai/run/{model}"
        headers = {
            "Authorization": f"Bearer {self.api_token}",
            "Content-Type": "application/octet-stream",
            "User-Agent": "ViceDesk/2.0 (Cloudflare Zero-Cost Engine)",
        }

        try:
            audio_bytes = p.read_bytes()
            req = urllib.request.Request(url, data=audio_bytes, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                result = data.get("result", {})
                text = result.get("text", "").strip()
                raw_words = result.get("words", [])
                vtt_text = result.get("vtt", "")
                timestamp_source = "none"

                words = []
                if raw_words:
                    for w in raw_words:
                        w_text = w.get("word", "").strip()
                        if w_text:
                            start_ms = max(0, int(w.get("start", 0.0) * 1000))
                            end_ms = max(start_ms + 100, int(w.get("end", 0.0) * 1000))
                            words.append({
                                "word": w_text,
                                "start_ms": start_ms,
                                "end_ms": end_ms,
                            })
                    if words:
                        timestamp_source = "word"
                elif vtt_text:
                    # Parse real Whisper WebVTT speech cues; NEVER guess uniform word pacing across silent video
                    words = _parse_vtt_to_words(vtt_text)
                    if words:
                        timestamp_source = "vtt"

                logger.info(
                    "[CloudflareAI] Transcribed audio with Workers AI Whisper: %d aligned words (source=%s). Snippet: '%s'",
                    len(words),
                    timestamp_source,
                    text[:60],
                )
                return {"text": text, "words": words, "timestamp_source": timestamp_source}

        except urllib.error.HTTPError as he:
            err_body = he.read().decode("utf-8", errors="ignore")
            logger.warning("[CloudflareAI] Whisper error HTTP %s: %s", he.code, err_body[:200])
        except Exception as e:
            logger.warning("[CloudflareAI] Whisper unexpected error: %s", str(e)[:200])

        return {"text": "", "words": []}

    def generate_chat(
        self,
        messages: List[Dict[str, str]],
        model: str = "@cf/meta/llama-3.1-8b-instruct",
        max_tokens: int = 250,
        temperature: float = 0.7,
    ) -> str:
        """
        Executes text generation on Cloudflare Workers AI (Llama 3.1 8B).
        Consumes ~50 Neurons per viral hook query.
        """
        if not self.is_configured:
            logger.debug("[CloudflareAI] Account ID or API Token missing; skipping Workers AI Chat.")
            return ""

        url = f"{self.base_url}/{self.account_id}/ai/run/{model}"
        headers = {
            "Authorization": f"Bearer {self.api_token}",
            "Content-Type": "application/json",
            "User-Agent": "ViceDesk/2.0 (Cloudflare Zero-Cost Engine)",
        }
        payload = json.dumps({
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }).encode("utf-8")

        try:
            req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                raw_res = data.get("result", {})
                if isinstance(raw_res, dict):
                    res_content = raw_res.get("response", "")
                elif isinstance(raw_res, list):
                    res_content = json.dumps(raw_res, ensure_ascii=False)
                else:
                    res_content = str(raw_res)
                if isinstance(res_content, (list, dict)):
                    res_content = json.dumps(res_content, ensure_ascii=False)
                return str(res_content).strip()

        except urllib.error.HTTPError as he:
            err_body = he.read().decode("utf-8", errors="ignore")
            logger.warning("[CloudflareAI] Llama-3.1 HTTP %s: %s", he.code, err_body[:200])
        except Exception as e:
            logger.warning("[CloudflareAI] Llama-3.1 unexpected error: %s", str(e)[:200])

        return ""


# Global singleton instance
cloudflare_ai = CloudflareWorkersAI()
