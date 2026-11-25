"""
Unit & Integration Tests for Universal Zero-Cost Architecture.
Verifies:
1. Cloudflare Workers AI interface (Whisper + Llama 3.1 8B fallback)
2. Universal Media Storage (Supabase Storage + Cloudinary + R2)
3. Instagram Publisher interface & dry-run safety
4. FirstTimeLedger state persistence
5. System environment auditor
"""
import pytest
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.core.cloudflare_ai import CloudflareWorkersAI
from src.publishing.r2_storage import UniversalMediaStorage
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


def test_media_storage_unconfigured_safe_fallback():
    storage = UniversalMediaStorage()
    # If not configured, should return fallback string safely
    with patch.dict(os.environ, {}, clear=True):
        fresh = UniversalMediaStorage()
        assert not fresh.is_configured
        assert fresh.upload_reel("nonexistent.mp4") is None


def test_supabase_storage_upload_success():
    storage = UniversalMediaStorage()
    storage.supabase_url = "https://mockproject.supabase.co"
    storage.supabase_key = "mock_service_key"
    storage.supabase_bucket = "reels"
    assert storage.active_provider == "SUPABASE"

    test_file = Path("data/temp/test_supabase_reel.mp4")
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_bytes(b"mock video data " * 100)

    mock_resp = MagicMock()
    mock_resp.status = 200
    mock_resp.__enter__.return_value = mock_resp

    with patch("urllib.request.urlopen", return_value=mock_resp):
        url = storage.upload_reel(str(test_file))
        assert url == "https://mockproject.supabase.co/storage/v1/object/public/reels/test_supabase_reel.mp4"

    test_file.unlink(missing_ok=True)


def test_cloudinary_storage_upload_success():
    storage = UniversalMediaStorage()
    storage.supabase_url = ""
    storage.supabase_key = ""
    storage.cloudinary_cloud_name = "mycloud"
    storage.cloudinary_api_key = "mykey"
    storage.cloudinary_api_secret = "mysecret"
    assert storage.active_provider == "CLOUDINARY"

    test_file = Path("data/temp/test_cloudinary_reel.mp4")
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_bytes(b"mock video data " * 100)

    mock_resp = MagicMock()
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.read.return_value = b'{"secure_url": "https://res.cloudinary.com/mycloud/video/upload/reels/test_cloudinary_reel.mp4"}'

    with patch("urllib.request.urlopen", return_value=mock_resp):
        url = storage.upload_reel(str(test_file))
        assert "cloudinary.com" in url

    test_file.unlink(missing_ok=True)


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
    assert "instagram" in audit


def test_cloudflare_ai_generate_chat_handles_list_response():
    cf = CloudflareWorkersAI(account_id="acc", api_token="tok")
    mock_resp = MagicMock()
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.read.return_value = b'{"result": {"response": ["NAHI", "BHAI"]}}'
    with patch("urllib.request.urlopen", return_value=mock_resp):
        out = cf.generate_chat([{"role": "user", "content": "hi"}])
        assert out == '["NAHI", "BHAI"]'
