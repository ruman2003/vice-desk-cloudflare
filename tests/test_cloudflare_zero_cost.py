"""
Unit & Integration Tests for Cloudflare Workers AI & R2 Zero-Cost Architecture.
Verifies:
1. Cloudflare Workers AI interface (Whisper + Llama 3.1 8B fallback)
2. Cloudflare R2 Storage interface (Upload + URL formatting + Retention Cleanup)
3. Instagram Publisher interface & dry-run safety
4. FirstTimeLedger state persistence
5. System environment auditor
"""
import pytest
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.core.cloudflare_ai import CloudflareWorkersAI
from src.publishing.r2_storage import CloudflareR2Storage
from src.publishing.publishers import InstagramPublisher
from src.detection.first_time_ledger import FirstTimeLedger
from scripts.run_autonomous_cycle import audit_system_environment


def test_cloudflare_ai_unconfigured_safe_fallback():
    cf = CloudflareWorkersAI(account_id="", api_token="")
    assert not cf.is_configured
    # Should safely return empty structure without crashing
    res = cf.transcribe_audio("nonexistent.wav")
    assert res == {"text": "", "words": []}

    chat_res = cf.generate_chat([{"role": "user", "content": "hello"}])
    assert chat_res == ""


def test_cloudflare_r2_unconfigured_safe_fallback():
    r2 = CloudflareR2Storage(account_id="", access_key_id="", secret_access_key="", bucket_name="")
    assert not r2.is_configured
    assert r2.upload_reel("nonexistent.mp4") is None


def test_cloudflare_r2_public_url_generation():
    r2 = CloudflareR2Storage(
        account_id="mock_acc",
        access_key_id="mock_key",
        secret_access_key="mock_sec",
        bucket_name="my-bucket",
        public_domain="https://pub-123456.r2.dev",
    )
    assert r2.is_configured

    mock_client = MagicMock()
    with patch.object(r2, "_get_s3_client", return_value=mock_client):
        # Create a dummy test file
        test_file = Path("data/temp/test_reel.mp4")
        test_file.parent.mkdir(parents=True, exist_ok=True)
        test_file.write_bytes(b"mock video data " * 100)

        url = r2.upload_reel(str(test_file))
        assert url == "https://pub-123456.r2.dev/reels/test_reel.mp4"
        mock_client.upload_file.assert_called_once()

        test_file.unlink(missing_ok=True)


def test_cloudflare_r2_cleanup_retention():
    r2 = CloudflareR2Storage(
        account_id="mock_acc",
        access_key_id="mock_key",
        secret_access_key="mock_sec",
        bucket_name="my-bucket",
    )
    mock_client = MagicMock()
    mock_client.list_objects_v2.return_value = {
        "Contents": [
            {"Key": f"reels/old_{i}.mp4", "LastModified": i}
            for i in range(15)
        ]
    }
    with patch.object(r2, "_get_s3_client", return_value=mock_client):
        r2.cleanup_old_reels(keep_last_n=10)
        # 15 items, keep 10 -> deletes 5 oldest
        mock_client.delete_objects.assert_called_once()
        call_args = mock_client.delete_objects.call_args[1]
        deleted_keys = [o["Key"] for o in call_args["Delete"]["Objects"]]
        assert len(deleted_keys) == 5
        assert deleted_keys[0] == "reels/old_0.mp4"


def test_instagram_publisher_dry_run_safety():
    ig = InstagramPublisher(access_token="", account_id="", dry_run=True)
    assert ig.dry_run is True
    cid = ig.create_reel_container("https://example.com/video.mp4", "test caption", "17841467596649798")
    assert cid.startswith("ig-container-")
    status = ig.poll_container_status(cid)
    assert status == "FINISHED"
    pub_res = ig.publish_container(cid, "17841467596649798")
    assert pub_res.get("status") in ("PUBLISHED", "CONFIRMED")


def test_first_time_ledger_persistence():
    ledger = FirstTimeLedger()
    ev = ledger.get_next_scheduled_event()
    assert ev is not None
    assert "headline" in ev
    assert "stream_url" in ev


def test_system_audit_runs_cleanly():
    audit = audit_system_environment()
    assert isinstance(audit, dict)
    assert "cloudflare_ai" in audit
    assert "cloudflare_r2" in audit
    assert "instagram" in audit
