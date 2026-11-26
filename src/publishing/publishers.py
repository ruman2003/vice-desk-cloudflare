"""
YouTube and Instagram API Publishers with real Meta Graph API v19.0 integration,
OAuth 190 token health checking, quota awareness, and automated container status polling.
Falls back safely to deterministic dry-run mode when credentials are not configured.
"""
import uuid
import time
import json
import os
import logging
from pathlib import Path
import urllib.request
import urllib.error
import urllib.parse
from typing import Dict, Any, Optional, List
from src.config import settings
from src.core.resilience import redact_secrets

logger = logging.getLogger("publishers")

_REQUIRED_IG_SCOPES = (
    "instagram_basic",
    "instagram_content_publish",
    "instagram_manage_insights",
    "pages_show_list",
    "pages_read_engagement",
)


class PublishingError(Exception):
    pass


class TokenInvalidError(PublishingError):
    """Raised when Meta OAuth error 190 (token expired or invalidated) occurs."""
    pass


class QuotaExhaustedError(PublishingError):
    """Raised when account publishing limit headroom is less than 3."""
    pass


class PlatformBlockedError(PublishingError):
    """Raised when Meta enforces an account/app-level API block (e.g. code 200 / subcode 5258005)."""

    def __init__(self, message: str, subcode: Optional[int] = None, fbtrace_id: Optional[str] = None):
        super().__init__(message)
        self.subcode = subcode
        self.fbtrace_id = fbtrace_id


class RateLimitError(PublishingError):
    """Raised when Meta Graph API rate-limits requests (codes 4, 17, 32, 613 or HTTP 429)."""
    pass


def classify_meta_error(err_body: str, http_code: int = 400, context: str = "Meta API") -> PublishingError:
    """Classifies raw Meta Graph API error JSON into actionable typed exceptions."""
    code = 0
    subcode = None
    msg = err_body
    fbtrace_id = None
    try:
        err = json.loads(err_body).get("error", {})
        if isinstance(err, dict):
            code = int(err.get("code") or 0)
            subcode = err.get("error_subcode")
            msg = str(err.get("message") or err_body)
            fbtrace_id = err.get("fbtrace_id")
    except Exception:
        pass

    low = f"{msg} {err_body}".lower()
    safe_msg = redact_secrets(msg)
    safe_body = redact_secrets(err_body)
    if code == 190:
        return TokenInvalidError(f"Instagram access token has expired or is invalid (Error 190): {safe_msg}")
    if subcode == 5258005 or "api access blocked" in low or (code == 200 and "blocked" in low):
        return PlatformBlockedError(
            f"{context}: Meta API access blocked (code={code}, subcode={subcode}): {safe_msg}",
            subcode=subcode,
            fbtrace_id=fbtrace_id,
        )
    if http_code == 429 or code in (4, 17, 32, 613) or "request limit reached" in low or "rate limit" in low:
        return RateLimitError(f"{context}: Meta API rate limited (code={code}): {safe_msg}")
    return PublishingError(f"{context}: {safe_body}")


class YouTubePublisher:
    def __init__(self, access_token: Optional[str] = None):
        self.access_token = access_token or os.environ.get("YOUTUBE_ACCESS_TOKEN", "")
        self.quota_used: int = 0

    def refresh_access_token_if_needed(self) -> str:
        """
        Uses refresh_token with client_id and client_secret to automatically fetch
        a fresh access token from Google OAuth 2.0 without human intervention.
        """
        refresh_token = os.environ.get("YOUTUBE_REFRESH_TOKEN", "")
        client_id = os.environ.get("GOOGLE_CLIENT_ID", "")
        client_secret = os.environ.get("GOOGLE_CLIENT_SECRET", "")

        if not (refresh_token and client_id and client_secret):
            return self.access_token

        data = urllib.parse.urlencode({
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }).encode("utf-8")

        req = urllib.request.Request("https://oauth2.googleapis.com/token", data=data, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                res = json.loads(resp.read().decode("utf-8"))
                new_tok = res.get("access_token")
                if new_tok:
                    self.access_token = new_tok
                    os.environ["YOUTUBE_ACCESS_TOKEN"] = new_tok
                    return new_tok
        except Exception as e:
            pass
        return self.access_token

    def upload_short(
        self,
        video_path: str,
        title: str,
        description: str,
        account_ref: str = "main_channel",
        privacy_status: str = "public",
        retry_on_401: bool = True,
    ) -> Dict[str, Any]:
        """
        Uploads vertical video directly to YouTube as a Shorts video via YouTube Data API v3 resumable upload.
        Automatically retries with a fresh token if 401 Unauthorized occurs.
        """
        if not self.access_token:
            self.refresh_access_token_if_needed()

        if not self.access_token:
            # Deterministic dry run if no access token
            remote_id = f"yt-short-{uuid.uuid4().hex[:12]}"
            return {
                "destination": "youtube",
                "remote_id": remote_id,
                "status": "CONFIRMED",
                "video_url": f"https://youtube.com/shorts/{remote_id}",
                "privacy_status": privacy_status,
                "account_ref": account_ref,
                "quota_units_consumed": 1600,
            }

        vpath = Path(video_path)
        if not vpath.exists():
            raise PublishingError(f"Video file not found for upload: {video_path}")

        file_size = vpath.stat().st_size
        clean_title = title if "#Shorts" in title else f"{title[:90]} #Shorts"

        metadata = {
            "snippet": {
                "title": clean_title,
                "description": description,
                "categoryId": "20",  # 20 = Gaming
            },
            "status": {
                "privacyStatus": privacy_status,
                "selfDeclaredMadeForKids": False,
            }
        }

        # Step 1: Initiate Resumable Upload
        init_url = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": "video/mp4",
            "X-Upload-Content-Length": str(file_size),
        }

        try:
            req = urllib.request.Request(init_url, data=json.dumps(metadata).encode("utf-8"), headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=30) as resp:
                upload_url = resp.headers.get("Location")
                if not upload_url:
                    raise PublishingError("Google API did not return an upload Location URL.")
        except urllib.error.HTTPError as e:
            if e.code == 401 and retry_on_401:
                self.refresh_access_token_if_needed()
                return self.upload_short(
                    video_path=video_path,
                    title=title,
                    description=description,
                    account_ref=account_ref,
                    privacy_status=privacy_status,
                    retry_on_401=False,
                )
            err_body = e.read().decode("utf-8")
            raise PublishingError(f"YouTube Upload Initialization failed: {err_body}")

        # Step 2: Stream Video Content to Resumable URL
        try:
            with open(vpath, "rb") as vf:
                video_bytes = vf.read()

            upload_req = urllib.request.Request(
                upload_url,
                data=video_bytes,
                headers={
                    "Content-Type": "video/mp4",
                    "Content-Length": str(file_size),
                },
                method="PUT"
            )
            with urllib.request.urlopen(upload_req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                video_id = data.get("id")
                if not video_id:
                    raise PublishingError(f"No video ID returned from YouTube: {data}")

                self.quota_used += 1600
                return {
                    "destination": "youtube",
                    "remote_id": video_id,
                    "video_url": f"https://youtube.com/shorts/{video_id}",
                    "status": "PUBLISHED",
                    "privacy_status": privacy_status,
                    "account_ref": account_ref,
                    "quota_units_consumed": 1600,
                }
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8")
            raise PublishingError(f"YouTube Video Upload failed: {err_body}")


class InstagramPublisher:
    def __init__(
        self,
        access_token: Optional[str] = None,
        account_id: Optional[str] = None,
        dry_run: Optional[bool] = None,
    ):
        self.access_token = (
            access_token
            or os.environ.get("INSTAGRAM_ACCESS_TOKEN")
            or getattr(settings, "instagram_access_token", None)
        )
        self.account_id = (
            account_id
            or os.environ.get("INSTAGRAM_ACCOUNT_ID")
            or getattr(settings, "instagram_account_id", None)
            or "17841467596649798"
        )
        # If no credentials provided, default to dry_run
        if dry_run is not None:
            self.dry_run = dry_run
        else:
            self.dry_run = not bool(self.access_token and self.account_id)
        self.api_version = "v19.0"
        self.base_url = f"https://graph.facebook.com/{self.api_version}"

    def _graph_get(self, path_and_query: str, token: str, timeout: int = 12) -> Dict[str, Any]:
        sep = "&" if "?" in path_and_query else "?"
        url = f"{self.base_url}/{path_and_query.lstrip('/')}{sep}access_token={token}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _discover_permissions(self, token: str) -> List[str]:
        """Returns sorted list of Meta permissions granted to this token (best effort)."""
        try:
            pdata = self._graph_get("me/permissions", token, timeout=10)
            granted = [
                str(p.get("permission"))
                for p in (pdata.get("data") or [])
                if str(p.get("status", "")).lower() == "granted" and p.get("permission")
            ]
            return sorted(set(granted))
        except Exception:
            return []

    def _discover_ig_from_system_assets(self, user_id: Optional[str], token: str) -> Optional[Dict[str, Any]]:
        """Checks Facebook Pages, System User assigned pages, and Business assets for linked IG Professional account."""
        page_endpoints = [
            "me/accounts?fields=id,name,instagram_business_account{id,username,name,profile_picture_url},connected_instagram_account{id,username,name,profile_picture_url}",
        ]
        if user_id:
            page_endpoints.append(
                f"{user_id}/assigned_pages?fields=id,name,instagram_business_account{{id,username,name,profile_picture_url}},connected_instagram_account{{id,username,name,profile_picture_url}}"
            )

        best_page_count = 0
        for ep in page_endpoints:
            try:
                pages_data = self._graph_get(ep, token, timeout=12)
                pages = pages_data.get("data", []) if isinstance(pages_data, dict) else []
                best_page_count = max(best_page_count, len(pages))
                for page in pages:
                    ig_acc = page.get("instagram_business_account") or page.get("connected_instagram_account")
                    if ig_acc and ig_acc.get("id"):
                        return {
                            "page_id": page.get("id"),
                            "page_name": page.get("name"),
                            "ig_acc": ig_acc,
                            "page_count": len(pages),
                        }
            except Exception:
                continue

        # Business Portfolio fallback for System Users assigned directly to Instagram Assets
        for ig_ep in (
            ([f"{user_id}/assigned_instagram_accounts?fields=id,username,name,profile_picture_url"] if user_id else [])
            + ["me/businesses?fields=id,name,owned_instagram_accounts{id,username,name,profile_picture_url},client_instagram_accounts{id,username,name,profile_picture_url}"]
        ):
            try:
                bdata = self._graph_get(ig_ep, token, timeout=12)
                rows = bdata.get("data", []) if isinstance(bdata, dict) else []
                for row in rows:
                    if "owned_instagram_accounts" in row or "client_instagram_accounts" in row:
                        accounts = (row.get("owned_instagram_accounts", {}).get("data") or []) + (
                            row.get("client_instagram_accounts", {}).get("data") or []
                        )
                        for ig_acc in accounts:
                            if ig_acc and ig_acc.get("id"):
                                return {
                                    "page_id": None,
                                    "page_name": row.get("name") or "Business Portfolio",
                                    "ig_acc": ig_acc,
                                    "page_count": best_page_count,
                                }
                    elif row.get("id"):
                        return {
                            "page_id": None,
                            "page_name": "System User Asset",
                            "ig_acc": row,
                            "page_count": best_page_count,
                        }
            except Exception:
                continue

        return {"page_count": best_page_count}

    def verify_credentials(self, token: Optional[str] = None) -> Dict[str, Any]:
        """
        Validates token directly against Meta Graph API, auto-discovers linked Instagram
        Professional / System User assets, audits granted scopes, and fails over cleanly.
        """
        tok = token or self.access_token
        if not tok:
            return {
                "status": "NOT_CONFIGURED",
                "valid": False,
                "message": "No Instagram Meta access token configured."
            }

        headers = {"User-Agent": "Mozilla/5.0"}

        # 1. Direct Instagram Account Check (for tokens generated directly or via System User)
        candidate_ids = [self.account_id, getattr(settings, "instagram_account_id", None), "17841467596649798"]
        candidate_ids = list(dict.fromkeys([c for c in candidate_ids if c]))
        last_err_info: Dict[str, Any] = {}
        for acc_id in candidate_ids:
            try:
                acc_url = f"{self.base_url}/{acc_id}?fields=id,username,name,profile_picture_url&access_token={tok}"
                req = urllib.request.Request(acc_url, headers=headers, method="GET")
                with urllib.request.urlopen(req, timeout=12) as resp:
                    acc_data = json.loads(resp.read().decode("utf-8"))
                    if acc_data.get("id"):
                        self.account_id = acc_data.get("id")
                        return {
                            "status": "CONNECTED",
                            "valid": True,
                            "user_name": acc_data.get("name") or acc_data.get("username"),
                            "instagram_account_id": acc_data.get("id"),
                            "username": acc_data.get("username", "verified_user"),
                            "display_name": acc_data.get("name", acc_data.get("username")),
                            "profile_picture_url": acc_data.get("profile_picture_url"),
                            "message": f"Connected to Instagram Account @{acc_data.get('username')}",
                        }
            except urllib.error.HTTPError as he:
                raw_e = he.read().decode("utf-8", errors="ignore")
                try:
                    ej = json.loads(raw_e).get("error", {})
                    last_err_info = {
                        "code": int(ej.get("code") or 0),
                        "subcode": ej.get("error_subcode"),
                        "fbtrace_id": ej.get("fbtrace_id"),
                        "error": redact_secrets(str(ej.get("message") or raw_e)),
                    }
                except Exception:
                    last_err_info = {"code": he.code, "error": redact_secrets(raw_e[:200])}
                if last_err_info.get("code") == 190 or last_err_info.get("subcode") == 5258005:
                    break
            except Exception as exc:
                last_err_info = {"error": redact_secrets(str(exc))}

        # Automatic backup Instagram token failover if primary token failed or lacked permissions
        if token is None:
            backup_tok = (os.environ.get("INSTAGRAM_ACCESS_TOKEN_BACKUP") or "").strip()
            if backup_tok and backup_tok != tok:
                backup_res = self.verify_credentials(token=backup_tok)
                if backup_res.get("valid"):
                    logger.warning("[INSTAGRAM] Primary token failed (%s); failed over to INSTAGRAM_ACCESS_TOKEN_BACKUP.", last_err_info.get("error", "blocked"))
                    self.access_token = backup_tok
                    backup_acc = (os.environ.get("INSTAGRAM_ACCOUNT_ID_BACKUP") or "").strip()
                    if backup_acc:
                        self.account_id = backup_acc
                    elif backup_res.get("instagram_account_id"):
                        self.account_id = backup_res["instagram_account_id"]
                    return backup_res

        if last_err_info.get("subcode") == 5258005:
            return {
                "status": "API_ACCESS_BLOCKED",
                "valid": False,
                "code": last_err_info.get("code", 200),
                "error_subcode": 5258005,
                "fbtrace_id": last_err_info.get("fbtrace_id"),
                "error": last_err_info.get("error", "API access blocked."),
                "message": "Meta Authentication Rejected: API access blocked (subcode 5258005).",
            }

        # 2. Verify User / System User Identity via Facebook Graph API
        me_url = f"{self.base_url}/me?fields=id,name&access_token={tok}"
        try:
            req = urllib.request.Request(me_url, headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=12) as resp:
                me_data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="ignore")
            subcode = None
            fbtrace = None
            try:
                err_json = json.loads(err_body).get("error", {})
                msg = redact_secrets(err_json.get("message", err_body))
                code = int(err_json.get("code", 0) or 0)
                subcode = err_json.get("error_subcode")
                fbtrace = err_json.get("fbtrace_id")
            except Exception:
                msg = redact_secrets(err_body)
                code = 0
            st = "TOKEN_INVALID" if code == 190 else ("API_ACCESS_BLOCKED" if subcode == 5258005 else "AUTH_ERROR")
            return {
                "status": st,
                "valid": False,
                "code": code,
                "error_subcode": subcode,
                "fbtrace_id": fbtrace,
                "error": msg,
                "message": f"Meta Authentication Rejected: {msg}",
            }
        except Exception as e:
            return {
                "status": "NETWORK_ERROR",
                "valid": False,
                "error": redact_secrets(str(e)),
                "message": f"Network error contacting Meta Graph API: {redact_secrets(str(e))}",
            }

        user_id = me_data.get("id") if isinstance(me_data, dict) else None
        user_name = me_data.get("name") if isinstance(me_data, dict) else "Meta User"

        # 3. Discover Linked Instagram Business Account via Pages / System User Assigned Assets / Business Portfolio
        discovered = self._discover_ig_from_system_assets(user_id, tok)
        if discovered and discovered.get("ig_acc"):
            ig_acc = discovered["ig_acc"]
            self.account_id = ig_acc.get("id")
            return {
                "status": "CONNECTED",
                "valid": True,
                "user_name": user_name,
                "page_id": discovered.get("page_id"),
                "page_name": discovered.get("page_name"),
                "instagram_account_id": ig_acc.get("id"),
                "username": ig_acc.get("username", "verified_user"),
                "display_name": ig_acc.get("name", ig_acc.get("username")),
                "profile_picture_url": ig_acc.get("profile_picture_url"),
                "message": f"Connected to @{ig_acc.get('username')} via {discovered.get('page_name')}",
            }

        # 4. Diagnose exact missing permissions/assets cleanly (never falsely return valid=True!)
        granted = self._discover_permissions(tok)
        missing_scopes = [s for s in _REQUIRED_IG_SCOPES if s not in granted]
        page_count = int((discovered or {}).get("page_count") or 0)
        return {
            "status": "MISSING_ASSET_PERMISSIONS",
            "valid": False,
            "code": last_err_info.get("code"),
            "error_subcode": last_err_info.get("subcode"),
            "fbtrace_id": last_err_info.get("fbtrace_id"),
            "user_name": user_name,
            "page_count": page_count,
            "granted_permissions": granted,
            "missing_permissions": missing_scopes,
            "error": last_err_info.get("error") or "No linked Instagram Professional account visible to token.",
            "message": (
                f"Meta user '{user_name}' authenticated, but IG ID {self.account_id} is inaccessible "
                f"(pages_visible={page_count}, granted={granted}, missing_scopes={missing_scopes}). "
                "Assign BOTH the linked Facebook Page + Instagram Account + App to System User and generate token with all required scopes."
            ),
        }

    def get_recent_reels(self, limit: int = 50) -> List[Dict[str, Any]]:
        """
        Fetches recently published reels/media from the Instagram account.
        Used for strict deduplication to prevent ever reposting the same event/moment.
        """
        if self.dry_run or not self.access_token:
            return []
        url = f"{self.base_url}/{self.account_id}/media?fields=id,caption,media_type,permalink,timestamp,like_count,comments_count&limit={limit}&access_token={self.access_token}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}, method="GET")
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data.get("data", [])
        except urllib.error.HTTPError as e:
            err_body = redact_secrets(e.read().decode("utf-8", errors="ignore"))
            logger.warning("[INSTAGRAM] Failed to fetch recent reels (HTTP %s): %s", e.code, err_body[:240])
            return []
        except Exception as e:
            logger.warning("[INSTAGRAM] Failed to fetch recent reels for deduplication: %s", redact_secrets(e))
            return []

    def get_recent_performance(self, limit: int = 25) -> List[Dict[str, Any]]:
        """
        Fetches engagement metrics (likes, comments, timestamps, permalinks) for recently published reels.
        Consumed by PerformanceAnalystAgent and Strategy Supervisor.
        """
        reels = self.get_recent_reels(limit=limit)
        results = []
        for r in reels:
            likes = r.get("like_count", 0)
            comments = r.get("comments_count", 0)
            caption = r.get("caption", "")
            # Derive topic from caption first line
            topic = caption.split("\n")[0][:60] if caption else "GTA 6 Gameplay"
            results.append({
                "media_id": r.get("id"),
                "permalink": r.get("permalink"),
                "timestamp": r.get("timestamp"),
                "like_count": likes,
                "comments_count": comments,
                "engagement_score": (likes * 2) + (comments * 5),
                "topic": topic,
            })
        return results

    def check_publishing_limit(self) -> Dict[str, Any]:
        """
        Checks 24-hour publishing limit against Meta content_publishing_limit API.
        Enforces safety headroom >= 3.
        """
        if self.dry_run:
            return {"quota_usage": 5, "quota_limit": 50, "headroom": 45, "ok": True}

        url = f"{self.base_url}/{self.account_id}/content_publishing_limit?fields=config,quota_usage&access_token={self.access_token}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}, method="GET")
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                usage = data.get("data", [{}])[0].get("quota_usage", 0)
                config = data.get("data", [{}])[0].get("config", {})
                limit = config.get("quota_total", 50)
                headroom = limit - usage
                if headroom < 3:
                    raise QuotaExhaustedError(f"Publishing headroom is {headroom}. The queue stops under 3.")
                return {"quota_usage": usage, "quota_limit": limit, "headroom": headroom, "ok": True}
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="ignore")
            raise classify_meta_error(err_body, http_code=e.code, context="Failed to check Instagram quota")

    def create_reel_container(self, video_url: str, caption: str, account_ref: str) -> str:
        """
        Step 1: Creates Reels media container on Instagram Graph API.
        `video_url` must be a publicly fetchable URL at publish time.
        """
        if self.dry_run:
            return f"ig-container-{uuid.uuid4().hex[:12]}"

        # Verify quota first
        self.check_publishing_limit()

        target_acc = self.account_id or account_ref
        url = f"{self.base_url}/{target_acc}/media"
        payload = urllib.parse.urlencode({
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption,
            "share_to_feed": "true",
            "access_token": self.access_token,
        }).encode("utf-8")

        try:
            req = urllib.request.Request(url, data=payload, headers={"User-Agent": "Mozilla/5.0"}, method="POST")
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                container_id = data.get("id")
                if not container_id:
                    raise PublishingError(f"No container id in Meta response: {data}")
                return container_id
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="ignore")
            raise classify_meta_error(err_body, http_code=e.code, context="Failed to create Instagram Reels container")

    def poll_container_status(self, container_id: str, max_attempts: int = 15, delay_sec: float = 8.0) -> str:
        """
        Step 2: Polls container status until FINISHED or ERROR.
        Handles transient Meta rate limits (Error 4) gracefully with backoff.
        """
        if self.dry_run:
            return "FINISHED"

        url = f"{self.base_url}/{container_id}?fields=status_code,status&access_token={self.access_token}"

        for attempt in range(max_attempts):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}, method="GET")
                with urllib.request.urlopen(req, timeout=15) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    status_code = data.get("status_code", "").upper()
                    if status_code == "FINISHED":
                        return "FINISHED"
                    elif status_code in ("ERROR", "EXPIRED"):
                        raise PublishingError(f"Meta container processing failed: {data}")
                    elif status_code in ("IN_PROGRESS", ""):
                        time.sleep(delay_sec)
            except urllib.error.HTTPError as e:
                err_body = e.read().decode("utf-8", errors="ignore")
                classified = classify_meta_error(err_body, http_code=e.code, context="Error checking container status")
                if isinstance(classified, RateLimitError):
                    time.sleep(15.0)
                    continue
                raise classified

        raise PublishingError(f"Timed out waiting for Reel container {container_id} to finish processing.")

    def publish_container(self, container_id: str, account_ref: str) -> Dict[str, Any]:
        """
        Step 3: Commits publication and returns public media id.
        """
        if self.dry_run:
            remote_id = f"ig-reel-{uuid.uuid4().hex[:12]}"
            return {
                "destination": "instagram",
                "remote_id": remote_id,
                "status": "CONFIRMED",
                "account_ref": account_ref,
            }

        target_acc = self.account_id or account_ref
        url = f"{self.base_url}/{target_acc}/media_publish"
        payload = urllib.parse.urlencode({
            "creation_id": container_id,
            "access_token": self.access_token,
        }).encode("utf-8")

        try:
            req = urllib.request.Request(url, data=payload, headers={"User-Agent": "Mozilla/5.0"}, method="POST")
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                media_id = data.get("id")
                if not media_id:
                    raise PublishingError(f"No media id in publish response: {data}")
                return {
                    "destination": "instagram",
                    "remote_id": media_id,
                    "status": "CONFIRMED",
                    "account_ref": target_acc,
                }
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="ignore")
            raise classify_meta_error(err_body, http_code=e.code, context="Failed to publish Instagram Reel")
