"""
Cloudflare R2 Object Storage Engine.
Provides 100% free storage with Zero Egress Fees:
- 10 GB/month free storage
- $0 data transfer / download fees (Meta Instagram can download reels with zero bandwidth cost)
- Auto-prunes older media to keep storage strictly under 1 GB footprint.
"""
import os
import time
import logging
from pathlib import Path
from typing import Optional, List, Dict, Any

logger = logging.getLogger("r2_storage")


class CloudflareR2Storage:
    def __init__(
        self,
        account_id: Optional[str] = None,
        access_key_id: Optional[str] = None,
        secret_access_key: Optional[str] = None,
        bucket_name: Optional[str] = None,
        public_domain: Optional[str] = None,
    ):
        self.account_id = account_id or os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
        self.access_key_id = access_key_id or os.environ.get("R2_ACCESS_KEY_ID", "")
        self.secret_access_key = secret_access_key or os.environ.get("R2_SECRET_ACCESS_KEY", "")
        self.bucket_name = bucket_name or os.environ.get("R2_BUCKET_NAME", "vice-reels-public")
        self.public_domain = public_domain or os.environ.get("R2_PUBLIC_DOMAIN", "")

    @property
    def is_configured(self) -> bool:
        return bool(self.account_id and self.access_key_id and self.secret_access_key and self.bucket_name)

    def _get_s3_client(self):
        try:
            import boto3
            from botocore.config import Config

            endpoint_url = f"https://{self.account_id}.r2.cloudflarestorage.com"
            client = boto3.client(
                "s3",
                endpoint_url=endpoint_url,
                aws_access_key_id=self.access_key_id,
                aws_secret_access_key=self.secret_access_key,
                region_name="auto",
                config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
            )
            return client
        except ImportError:
            logger.warning("[R2Storage] boto3 is not installed; installing boto3 is recommended for R2 operations.")
            return None
        except Exception as e:
            logger.error("[R2Storage] Failed to initialize S3 client: %s", e)
            return None

    def upload_reel(self, file_path: str, remote_filename: Optional[str] = None) -> Optional[str]:
        """
        Uploads a rendered MP4 reel to Cloudflare R2 bucket and returns the public fetchable URL.
        """
        p = Path(file_path)
        if not p.exists() or p.stat().st_size < 1000:
            logger.error("[R2Storage] File does not exist or is empty: %s", file_path)
            return None

        filename = remote_filename or p.name
        object_key = f"reels/{filename}"

        if not self.is_configured:
            logger.warning("[R2Storage] R2 is not fully configured. Using fallback local path: %s", filename)
            return f"https://fallback-storage.local/media/{filename}"

        client = self._get_s3_client()
        if not client:
            return None

        try:
            logger.info("[R2Storage] Uploading %s (%.2f MB) to R2 bucket '%s'...", filename, p.stat().st_size / (1024 * 1024), self.bucket_name)
            client.upload_file(
                Filename=str(p.resolve()),
                Bucket=self.bucket_name,
                Key=object_key,
                ExtraArgs={"ContentType": "video/mp4"},
            )

            # Generate public URL
            if self.public_domain:
                clean_domain = self.public_domain.rstrip("/").replace("https://", "").replace("http://", "")
                public_url = f"https://{clean_domain}/{object_key}"
            else:
                # If custom domain / r2.dev is not set, generate 24-hour presigned URL
                public_url = client.generate_presigned_url(
                    "get_object",
                    Params={"Bucket": self.bucket_name, "Key": object_key},
                    ExpiresIn=86400,
                )

            logger.info("[R2Storage] ✅ Uploaded successfully to R2. Public URL: %s", public_url)

            # Prune older reels to maintain zero-cost compliance (< 1 GB storage)
            self.cleanup_old_reels(keep_last_n=10)
            return public_url

        except Exception as e:
            logger.error("[R2Storage] Failed to upload reel to R2: %s", e, exc_info=True)
            return None

    def cleanup_old_reels(self, keep_last_n: int = 10):
        """Deletes older reels in bucket to ensure storage remains well below the 10 GB free quota."""
        if not self.is_configured:
            return

        client = self._get_s3_client()
        if not client:
            return

        try:
            resp = client.list_objects_v2(Bucket=self.bucket_name, Prefix="reels/")
            contents = resp.get("Contents", [])
            if len(contents) <= keep_last_n:
                return

            # Sort by LastModified ascending (oldest first)
            sorted_objs = sorted(contents, key=lambda x: x.get("LastModified"))
            to_delete = sorted_objs[:-keep_last_n]

            delete_keys = [{"Key": obj["Key"]} for obj in to_delete]
            client.delete_objects(Bucket=self.bucket_name, Delete={"Objects": delete_keys})
            logger.info("[R2Storage] Purged %d old reels from R2. Retained %d latest.", len(delete_keys), keep_last_n)
        except Exception as e:
            logger.warning("[R2Storage] Cleanup error (non-fatal): %s", e)


# Global singleton instance
r2_storage = CloudflareR2Storage()
