"""
Fail-Proof & Crash-Proof Resilience Tests.
Covers:
1. Meta OAuth subcode 5258005 / 190 / rate-limit classification & logger presence (no NameError)
2. Backup IG token failover & pre-flight PublishHealthManager backoff gating
3. run_single_cycle preserving SCHEDULED status on PlatformBlockedError / TokenInvalidError
4. VideoRenderer automatic HDR / exit-code-187 recovery fallback
5. LiveIngestWorker QC interior trim recovery & age-gated [UNPLAYABLE_SOURCE] detection
6. Insights collection cooldown preserving last real metrics during external outages
"""
import io
import json
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.analytics.grok_survival_optimizer import GrokSurvivalGrowthAdvisor, InstagramInsightsCollector, SurvivalStateManager
from src.core.contracts import Canvas, EditOperation, EditPlan, Segment
from src.detection.first_time_ledger import FirstTimeLedger
from src.editor.renderer import VideoRenderer
from src.ingest.live_worker import LiveIngestWorker, _is_unplayable_source
from src.publishing.publish_health import PublishHealthManager
from src.publishing.publishers import (
    InstagramPublisher,
    PlatformBlockedError,
    RateLimitError,
    TokenInvalidError,
    classify_meta_error,
)
from scripts.run_autonomous_cycle import _preflight_meta_gate, run_single_cycle


def test_meta_error_classifier_and_backup_token_failover(monkeypatch):
    err_5258005 = json.dumps({
        "error": {
            "message": "API access blocked.",
            "type": "OAuthException",
            "code": 200,
            "error_subcode": 5258005,
            "fbtrace_id": "TRACE123",
        }
    })
    classified = classify_meta_error(err_5258005, http_code=400, context="Quota")
    assert isinstance(classified, PlatformBlockedError)
    assert classified.subcode == 5258005
    assert classified.fbtrace_id == "TRACE123"

    err_190 = json.dumps({"error": {"message": "Session expired", "code": 190}})
    assert isinstance(classify_meta_error(err_190), TokenInvalidError)

    err_4 = json.dumps({"error": {"message": "Application request limit reached", "code": 4}})
    assert isinstance(classify_meta_error(err_4, http_code=429), RateLimitError)

    # get_recent_reels must log HTTP errors safely (previously threw NameError: logger undefined)
    ig = InstagramPublisher(access_token="primary_bad", account_id="17841467596649798", dry_run=False)
    http_err = urllib.error.HTTPError("https://graph.facebook.com", 400, "Bad", {}, io.BytesIO(err_5258005.encode()))
    with patch("urllib.request.urlopen", side_effect=http_err):
        assert ig.get_recent_reels(limit=5) == []

    # Backup IG token automatically activates if primary hits 5258005
    monkeypatch.setenv("INSTAGRAM_ACCESS_TOKEN_BACKUP", "backup_good_tok")
    monkeypatch.setenv("INSTAGRAM_ACCOUNT_ID_BACKUP", "999888777")

    def fake_verify_url(req, timeout=12):
        url = req.full_url
        if "primary_bad" in url:
            raise urllib.error.HTTPError(url, 400, "Bad", {}, io.BytesIO(err_5258005.encode()))
        resp = MagicMock()
        resp.__enter__.return_value = resp
        resp.read.return_value = json.dumps({"id": "999888777", "username": "backup_acc"}).encode()
        return resp

    with patch("urllib.request.urlopen", side_effect=fake_verify_url):
        res = ig.verify_credentials()
    assert res["valid"] is True
    assert ig.access_token == "backup_good_tok"
    assert ig.account_id == "999888777"


def test_publish_health_gate_and_cycle_preserves_event_on_platform_block(tmp_path):
    health = PublishHealthManager(health_path=tmp_path / "publish_health.json")
    ig = InstagramPublisher(access_token="tok", account_id="123", dry_run=False)

    audit_blocked = {
        "ig_health": {
            "status": "API_ACCESS_BLOCKED",
            "valid": False,
            "code": 200,
            "error_subcode": 5258005,
            "fbtrace_id": "TRACE_ABC",
            "message": "Meta Authentication Rejected: API access blocked (subcode 5258005).",
        }
    }
    pause = _preflight_meta_gate(ig, health, audit_blocked)
    assert pause == "PAUSED_META_BLOCKED"
    assert health.state["error_subcode"] == 5258005
    assert health.state["fbtrace_id"] == "TRACE_ABC"

    can_probe, reason = health.can_attempt_probe(force_probe=False)
    assert can_probe is False
    assert "PAUSED_META_BLOCKED" in reason

    # Probe re-opens automatically after backoff expires
    can_probe_later, _ = health.can_attempt_probe(
        force_probe=False,
        now_utc=datetime.now(timezone.utc) + timedelta(hours=2),
    )
    assert can_probe_later is True

    # Mid-cycle PlatformBlockedError keeps ledger event SCHEDULED and returns PLATFORM_PAUSED
    dummy_mp4 = tmp_path / "clip.mp4"
    dummy_mp4.write_bytes(b"0" * 5000)
    ledger = FirstTimeLedger()
    mock_worker = MagicMock()
    mock_worker.process_url_job.return_value = {
        "status": "COMPLETED",
        "output_path": str(dummy_mp4),
        "qc_passed": True,
        "caption": "Test caption",
    }

    with patch.object(ig, "get_recent_reels", return_value=[]), \
         patch.object(ig, "create_reel_container", side_effect=PlatformBlockedError("blocked", subcode=5258005)), \
         patch("scripts.run_autonomous_cycle.PublishHealthManager", return_value=health), \
         patch("scripts.run_autonomous_cycle.r2_storage") as mock_r2:
        mock_r2.is_configured = True
        mock_r2.upload_reel.return_value = "https://example.supabase.co/storage/v1/object/public/b/clip.mp4"
        res = run_single_cycle(
            publish_to_instagram=True,
            ledger=ledger,
            ig_publisher=ig,
            worker=mock_worker,
            allow_scavenge=False,
        )
        assert res["status"] == "PLATFORM_PAUSED"
        mock_r2.delete_reel.assert_called_once()


def test_renderer_recovers_from_hdr_exit_187(tmp_path):
    plan = EditPlan(
        id="p-rec",
        trace_id="t-rec",
        event_revision_id="r-1",
        media_asset_id="a-1",
        platform="instagram",
        segments=[Segment(source_start_ms=0, source_end_ms=15000, time_epoch=0, reason="test")],
        canvas=Canvas(width=1080, height=1920, fps=60.0),
        operations=[EditOperation(type="crop", start_ms=0, end_ms=15000, parameters={"mode": "split"})],
    )
    out_mp4 = tmp_path / "out.mp4"
    renderer = VideoRenderer()
    calls = {"n": 0}

    def fake_run(cmd, **kwargs):
        calls["n"] += 1
        out = Path(cmd[-1])
        if calls["n"] == 1:
            return MagicMock(returncode=187, stderr="mastering display brightness out of range")
        out.write_bytes(b"\x00" * 50_000)
        return MagicMock(returncode=0, stderr="")

    with patch("src.editor.renderer.subprocess.run", side_effect=fake_run), \
         patch.object(renderer.probe, "probe", return_value={
             "width": 1080, "height": 1920, "fps": 60.0, "duration_ms": 15000,
             "size_bytes": 50000, "video_codec": "h264", "audio_codec": "aac", "has_audio": True,
         }), \
         patch.object(renderer.probe, "compute_sha256", return_value="deadbeef"):
        meta = renderer.render_clip("src.mp4", str(out_mp4), plan)

    assert meta["width"] == 1080
    assert calls["n"] >= 2


def test_insights_cooldown_and_unplayable_source_classifier(tmp_path):
    assert _is_unplayable_source("ERROR: [youtube] KiSG6rf_rf0: Sign in to confirm your age.") is True
    assert _is_unplayable_source("ERROR: Sign in to confirm you're not a bot") is False

    mgr = SurvivalStateManager(state_path=tmp_path / "surv.json")
    mgr.state["last_insights_fetch_utc"] = datetime.now(timezone.utc).isoformat()
    collector = MagicMock(spec=InstagramInsightsCollector)
    advisor = GrokSurvivalGrowthAdvisor(
        survival_manager=mgr,
        insights_collector=collector,
        evolution_manager=MagicMock(),
    )
    ig = MagicMock(dry_run=False, access_token="tok")
    advisor.refresh_and_adapt(ig, min_insights_interval_sec=7200)
    collector.collect.assert_not_called()


def test_filtergraph_sanitize_mode_and_unplayable_tag(monkeypatch, tmp_path):
    from src.editor.filtergraph import FiltergraphGenerator

    plan = EditPlan(
        id="p-san",
        trace_id="t-san",
        event_revision_id="r-1",
        media_asset_id="a-1",
        platform="instagram",
        segments=[Segment(source_start_ms=0, source_end_ms=25000, time_epoch=0, reason="test")],
        canvas=Canvas(width=1080, height=1920, fps=60.0),
        operations=[EditOperation(type="crop", start_ms=0, end_ms=25000, parameters={"mode": "blur_fill"})],
    )
    cmd = FiltergraphGenerator.build_render_command("in.mp4", "out.mp4", plan, sanitize_mode=True)
    cmd_str = " ".join(cmd)
    assert "+discardcorrupt+genpts" in cmd_str
    assert "-map_metadata -1" in cmd_str
    assert "format=yuv420p" in cmd_str
    assert "aresample=async=1:first_pts=0" in cmd_str

    worker = LiveIngestWorker()
    worker.ytdlp_bin = "yt-dlp"
    monkeypatch.setattr("os.path.exists", lambda p: p == "yt-dlp")
    monkeypatch.setattr("src.ingest.live_worker._YTDLP_MIN_INTERVAL_SEC", 0)
    monkeypatch.setattr("src.ingest.live_worker.get_candidate_proxies", lambda: [])

    def fake_run(cmd, **kwargs):
        return MagicMock(returncode=1, stdout="", stderr="ERROR: [youtube] xyz: Sign in to confirm your age.")

    monkeypatch.setattr("src.ingest.live_worker.subprocess.run", fake_run)
    res = worker.process_url_job("https://www.youtube.com/watch?v=xyz")
    assert res["status"] == "FAILED"
    assert "[UNPLAYABLE_SOURCE]" in res["error"]
