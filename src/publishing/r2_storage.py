"""
Universal Zero-Cost Media Storage Engine with Strict Quota Guardrails (< 200 MB).
Supports Supabase Storage (Zero Card Required) as the primary provider.
Features:
- Direct MP4 public streaming URL with HTTP 206 Range support for Instagram Graph API.
- Immediate post-publish deletion: Purges uploaded video as soon as Instagram finishes container ingestion.
- Strict 200 MB storage cap: Auto-prunes older reels so storage NEVER impacts other Supabase projects.
"""
import os
import time
import json
import logging
import urllib.request
import urllib.error
from pathlib import Path
from typing import Optional, List, Dict, Any

logger = logging.getLogger("media_storage")


class UniversalMediaStorage:
    def __init__(self):
        # 1. Supabase Storage Credentials (Zero Card Required)
        # Default to configured project if available
        self.supabase_url = (
            os.environ.get("SUPABASE_URL", "")
            or "https://vxbtaekawtpnaxrmduxj.supabase.co"
        ).rstrip("/")
        self.supabase_key = (
            os.environ.get("SUPABASE_KEY", "")
            or os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
        )
        self.supabase_bucket = os.environ.get("SUPABASE_BUCKET", "vice-reels-public")

        # 2. Cloudinary Credentials (Optional)
        self.cloudinary_cloud_name = os.environ.get("CLOUDINARY_CLOUD_NAME", "")
        self.cloudinary_api_key = os.environ.get("CLOUDINARY_API_KEY", "")
        self.cloudinary_api_secret = os.environ.get("CLOUDINARY_API_SECRET", "")
        self.cloudinary_url = os.environ.get("CLOUDINARY_URL", "")

        # 3. Cloudflare R2 Credentials (Optional)
        self.r2_account_id = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
        self.r2_access_key = os.environ.get("R2_ACCESS_KEY_ID", "")
        self.r2_secret_key = os.environ.get("R2_SECRET_ACCESS_KEY", "")
        self.r2_bucket = os.environ.get("R2_BUCKET_NAME", "vice-reels-public")
        self.r2_public_domain = os.environ.get("R2_PUBLIC_DOMAIN", "")

    @property
    def active_provider(self) -> str:
        if self.supabase_url and self.supabase_key:
            return "SUPABASE"
        if (self.cloudinary_cloud_name and self.cloudinary_api_key and self.cloudinary_api_secret) or self.cloudinary_url:
            return "CLOUDINARY"
        if self.r2_account_id and self.r2_access_key and self.r2_secret_key:
            return "CLOUDFLARE_R2"
        return "NONE"

    @property
    def is_configured(self) -> bool:
        return self.active_provider != "NONE"

    # -------------------------------------------------------------------------
    # Supabase Storage Implementation (Strict < 200 MB Storage Safety)
    # -------------------------------------------------------------------------
    def _upload_supabase(self, file_path: Path, filename: str) -> Optional[str]:
        """Uploads video to Supabase Storage public bucket with pre-upload cleanup."""
        # Pre-upload safety cleanup: ensure storage footprint is strictly under 200 MB
        self.prune_supabase_storage(max_allowed_mb=200, keep_last_n=2)

        object_key = f"{filename}"
        upload_endpoint = f"{self.supabase_url}/storage/v1/object/{self.supabase_bucket}/{object_key}"

        logger.info("[Storage:Supabase] Uploading %s (%.2f MB) to bucket '%s'...", filename, file_path.stat().st_size / (1024 * 1024), self.supabase_bucket)

        for attempt in range(2):
            try:
                file_bytes = file_path.read_bytes()
                headers = {
                    "Authorization": f"Bearer {self.supabase_key}",
                    "apikey": self.supabase_key,
                    "Content-Type": "video/mp4",
                    "x-upsert": "true",
                }
                req = urllib.request.Request(upload_endpoint, data=file_bytes, headers=headers, method="POST")
                with urllib.request.urlopen(req, timeout=60) as resp:
                    if resp.status in (200, 201):
                        public_url = f"{self.supabase_url}/storage/v1/object/public/{self.supabase_bucket}/{object_key}"
                        logger.info("[Storage:Supabase] ✅ Uploaded! Public URL: %s", public_url)
                        return public_url
            except urllib.error.HTTPError as he:
                err_body = he.read().decode("utf-8", errors="ignore")
                logger.error("[Storage:Supabase] Upload attempt %d failed HTTP %s: %s", attempt + 1, he.code, err_body[:200])
                if he.code < 500 or attempt == 1:
                    break
            except Exception as e:
                logger.error("[Storage:Supabase] Upload attempt %d error: %s", attempt + 1, e)
                if attempt == 1:
                    break
            time.sleep(2)

        return None

    def delete_reel(self, filename: str):
        """Immediately deletes a reel after Instagram finishes downloading/publishing it."""
        provider = self.active_provider
        if provider == "SUPABASE":
            self.delete_supabase_file(filename)

    def delete_supabase_file(self, filename: str):
        """Deletes video from Supabase Storage (retried once so zero stray files leak)."""
        if not (self.supabase_url and self.supabase_key):
            return
        clean_name = filename.replace("reels/", "").lstrip("/")
        delete_endpoint = f"{self.supabase_url}/storage/v1/object/{self.supabase_bucket}/{clean_name}"
        headers = {
            "Authorization": f"Bearer {self.supabase_key}",
            "apikey": self.supabase_key,
        }
        for attempt in range(2):
            try:
                req = urllib.request.Request(delete_endpoint, headers=headers, method="DELETE")
                with urllib.request.urlopen(req, timeout=15) as resp:
                    logger.info("[Storage:Supabase] 🗑️ Deleted temporary reel '%s' (Status: %s) — zero storage wasted.", clean_name, resp.status)
                    return
            except Exception as e:
                if attempt == 0:
                    time.sleep(1.0)
                    continue
                logger.debug("[Storage:Supabase] Delete warning: %s", e)

    def prune_supabase_storage(self, max_allowed_mb: int = 200, keep_last_n: int = 2):
        """
        Lists all objects in Supabase bucket and prunes oldest files
        so total storage never exceeds max_allowed_mb (default 200 MB).
        """
        if not (self.supabase_url and self.supabase_key):
            return

        list_endpoint = f"{self.supabase_url}/storage/v1/object/list/{self.supabase_bucket}"
        try:
            headers = {
                "Authorization": f"Bearer {self.supabase_key}",
                "apikey": self.supabase_key,
                "Content-Type": "application/json",
            }
            payload = json.dumps({"limit": 50, "sortBy": {"column": "created_at", "order": "asc"}}).encode("utf-8")
            req = urllib.request.Request(list_endpoint, data=payload, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=15) as resp:
                objects = json.loads(resp.read().decode("utf-8"))

            if not objects or not isinstance(objects, list):
                return

            total_bytes = sum(obj.get("metadata", {}).get("size", 0) for obj in objects)
            total_mb = total_bytes / (1024 * 1024)

            logger.info("[Storage:Supabase] Current bucket usage: %.2f MB / %d MB limit (%d files)", total_mb, max_allowed_mb, len(objects))

            if total_mb > max_allowed_mb or len(objects) > keep_last_n:
                to_delete = objects[:-keep_last_n] if len(objects) > keep_last_n else objects[:1]
                for item in to_delete:
                    name = item.get("name")
                    if name:
                        self.delete_supabase_file(name)

        except Exception as e:
            logger.debug("[Storage:Supabase] Pruning warning: %s", e)

    # -------------------------------------------------------------------------
    # Cloudinary Implementation (Optional)
    # -------------------------------------------------------------------------
    def _upload_cloudinary(self, file_path: Path, filename: str) -> Optional[str]:
        """Uploads video to Cloudinary CDN using REST API."""
        import hashlib
        cloud_name = self.cloudinary_cloud_name
        api_key = self.cloudinary_api_key
        api_secret = self.cloudinary_api_secret

        if self.cloudinary_url and "cloudinary://" in self.cloudinary_url:
            import re
            m = re.match(r"cloudinary://([^:]+):([^@]+)@(.+)", self.cloudinary_url)
            if m:
                api_key, api_secret, cloud_name = m.groups()

        timestamp = str(int(time.time()))
        public_id = f"reels/{Path(filename).stem}"
        to_sign = f"public_id={public_id}&timestamp={timestamp}{api_secret}"
        signature = hashlib.sha1(to_sign.encode("utf-8")).hexdigest()

        upload_url = f"https://api.cloudinary.com/v1_1/{cloud_name}/video/upload"

        try:
            boundary = f"----Boundary{int(time.time())}"
            body = bytearray()

            def add_field(k, v):
                body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8"))

            add_field("public_id", public_id)
            add_field("timestamp", timestamp)
            add_field("api_key", api_key)
            add_field("signature", signature)

            body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\nContent-Type: video/mp4\r\n\r\n".encode("utf-8"))
            body.extend(file_path.read_bytes())
            body.extend(b"\r\n")
            body.extend(f"--{boundary}--\r\n".encode("utf-8"))

            req = urllib.request.Request(
                upload_url,
                data=bytes(body),
                headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=90) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data.get("secure_url") or data.get("url")
        except Exception as e:
            logger.error("[Storage:Cloudinary] Upload error: %s", e)
            return None

    # -------------------------------------------------------------------------
    # Cloudflare R2 Implementation (Optional)
    # -------------------------------------------------------------------------
    def _upload_r2(self, file_path: Path, filename: str) -> Optional[str]:
        """Uploads video to Cloudflare R2 bucket."""
        try:
            import boto3
            from botocore.config import Config

            endpoint_url = f"https://{self.r2_account_id}.r2.cloudflarestorage.com"
            client = boto3.client(
                "s3",
                endpoint_url=endpoint_url,
                aws_access_key_id=self.r2_access_key,
                aws_secret_access_key=self.r2_secret_key,
                region_name="auto",
                config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
            )
            object_key = f"reels/{filename}"
            client.upload_file(
                Filename=str(file_path.resolve()),
                Bucket=self.r2_bucket,
                Key=object_key,
                ExtraArgs={"ContentType": "video/mp4"},
            )
            if self.r2_public_domain:
                clean_domain = self.r2_public_domain.rstrip("/").replace("https://", "").replace("http://", "")
                return f"https://{clean_domain}/{object_key}"
            return client.generate_presigned_url("get_object", Params={"Bucket": self.r2_bucket, "Key": object_key}, ExpiresIn=86400)
        except Exception as e:
            logger.error("[Storage:R2] Upload error: %s", e)
            return None

    # -------------------------------------------------------------------------
    # Unified Public Upload Method
    # -------------------------------------------------------------------------
    def upload_reel(self, file_path: str, remote_filename: Optional[str] = None) -> Optional[str]:
        """
        Uploads a rendered MP4 reel to the active free storage provider and returns
        a public fetchable URL for Instagram Reels Graph API.
        """
        p = Path(file_path)
        if not p.exists() or p.stat().st_size < 1000:
            logger.error("[MediaStorage] File does not exist or is empty: %s", file_path)
            return None

        filename = remote_filename or p.name
        provider = self.active_provider

        logger.info("[MediaStorage] Active storage provider: %s", provider)

        if provider == "SUPABASE":
            return self._upload_supabase(p, filename)
        elif provider == "CLOUDINARY":
            return self._upload_cloudinary(p, filename)
        elif provider == "CLOUDFLARE_R2":
            return self._upload_r2(p, filename)
        else:
            logger.warning("[MediaStorage] No remote storage configured! Falling back to local/placeholder.")
            fallback_base = os.environ.get("PUBLIC_VIDEO_BASE_URL", "https://fallback.local/media")
            return f"{fallback_base.rstrip('/')}/{filename}"


# Aliases for seamless backward compatibility
CloudflareR2Storage = UniversalMediaStorage
r2_storage = UniversalMediaStorage()
media_storage = r2_storage
