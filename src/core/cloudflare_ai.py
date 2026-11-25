"""
Cloudflare Workers AI Client.
Provides 100% serverless GPU inference powered by Cloudflare's 10,000 free Neurons/day:
- Audio Transcription via @cf/openai/whisper
- Viral Copywriting & Hook Generation via @cf/meta/llama-3.1-8b-instruct
Includes automatic fallback to Groq or local heuristics if credentials are absent.
"""
import os
import json
import logging
import urllib.request
import urllib.error
from pathlib import Path
from typing import List, Dict, Any, Optional

logger = logging.getLogger("cloudflare_ai")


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
                elif text:
                    # Parse approximate timestamps if words array is not directly populated
                    tokens = text.split()
                    est_duration_ms = max(2000, int(duration_ms or 40000))
                    step_ms = est_duration_ms // max(1, len(tokens))
                    for idx, token in enumerate(tokens):
                        words.append({
                            "word": token,
                            "start_ms": idx * step_ms,
                            "end_ms": (idx + 1) * step_ms,
                        })

                logger.info(
                    "[CloudflareAI] Transcribed audio with Workers AI Whisper: %d words. Snippet: '%s'",
                    len(words),
                    text[:60],
                )
                return {"text": text, "words": words}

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
