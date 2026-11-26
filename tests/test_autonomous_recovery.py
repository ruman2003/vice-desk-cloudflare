"""
Regression tests for autonomous ledger persistence, dedup, QC enforcement, and fallback paths.
"""
from unittest.mock import MagicMock, patch
from src.core.groq_pool import GroqPool
from src.detection.first_time_ledger import FirstTimeLedger, SEEDED_FIRST_TIME_EVENTS
from src.detection.stream_scout_agent import StreamScoutAgent
from src.publishing.publishers import InstagramPublisher, QuotaExhaustedError
from scripts.run_autonomous_cycle import is_already_on_instagram, run_single_cycle


def test_groq_pool_metadata_accepts_context_notes():
    pool = GroqPool(keys=[])
    meta = pool.generate_reels_metadata(
        creator_name="IShowSpeed",
        game="GTA 6",
        hook="SPEED BARKS AT SWAT",
        context_notes="oh my god five stars already",
    )
    assert "caption" in meta and "title" in meta


def test_first_time_ledger_preserves_failed_status_and_state_roundtrip(tmp_path):
    import uuid
    from src.db.database import get_db_session
    from src.db.models import FirstTimeEvent

    ledger = FirstTimeLedger()
    events = ledger.get_all_events()
    first = events[0]
    ledger.update_event_status(first["id"], "FAILED")

    # Re-instantiating ledger must NOT reset FAILED back to priority-1 SCHEDULED
    ledger_reloaded = FirstTimeLedger()
    reloaded = next(e for e in ledger_reloaded.get_all_events() if e["headline"] == first["headline"])
    assert reloaded["status"] == "FAILED"

    # Inject a discovered event, verify state export/import roundtrip, and clean up
    uniq = uuid.uuid4().hex[:6]
    disc_headline = f"IShowSpeed Custom Scavenged Clip {uniq}"
    disc_id = ledger_reloaded.register_discovered_event({
        "creator": "IShowSpeed",
        "headline": disc_headline,
        "stream_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "stream_timestamp_offset": f"00:10:{int(uniq[:2], 16) % 50:02d}_{uniq}",
        "section_range": "*00:10:00-00:11:05",
        "viral_hook": "SPEED CUSTOM MOMENT",
        "priority": 45,
        "status": "PUBLISHED",
    })
    assert disc_id is not None
    state_file = tmp_path / "ledger_state.json"
    count = ledger_reloaded.export_state(state_file)
    assert count >= 1
    data = state_file.read_text(encoding="utf-8")
    assert disc_headline in data

    # Delete discovered event from DB, then verify import_state restores it
    with get_db_session() as session:
        session.query(FirstTimeEvent).filter_by(id=disc_id).delete()
    assert ledger_reloaded.import_state(state_file) >= 1
    restored = next((e for e in ledger_reloaded.get_all_events() if e["headline"] == disc_headline), None)
    assert restored is not None and restored["status"] == "PUBLISHED"
    with get_db_session() as session:
        session.query(FirstTimeEvent).filter_by(headline=disc_headline).delete()
        session.query(FirstTimeEvent).filter_by(id=first["id"]).update({"status": "SCHEDULED"})


def test_instagram_dedup_catches_existing_and_allows_new():
    ig = InstagramPublisher(access_token="tok", account_id="123", dry_run=False)
    sample_reels = [
        {"caption": "LIVE INSAAN GTA 6 FIRST REACTION\nNischay bhai couldn't believe his eyes\n#GTA6"},
        {"caption": "GTA 6 TIRE BLOWOUT PHYSICS\nTypical Gamer tests wheel damage\n#GTA6"},
    ]
    with patch.object(ig, "get_recent_reels", return_value=sample_reels):
        assert is_already_on_instagram(
            ig,
            "GTA 6 TIRE BLOWOUT",
            "Typical Gamer First Car Tire Detachment Physics",
            "Typical Gamer",
            force_refresh=True,
        ) is True
        assert is_already_on_instagram(
            ig,
            "SPEED 5-STAR CHASE",
            "IShowSpeed Gets 5 Stars In 30 Seconds In Vice City & Barks At SWAT",
            "IShowSpeed",
            force_refresh=True,
        ) is False


def test_stream_scout_uses_cloudflare_ai_when_no_groq_keys():
    with patch("src.detection.stream_scout_agent.cloudflare_ai") as mock_cf:
        mock_cf.is_configured = True
        mock_cf.generate_chat.return_value = '{"hook":"TEST"}'
        agent = StreamScoutAgent()
        agent.keys = []
        res = agent.call_scout_brain([{"role": "user", "content": "hi"}])
        assert res == '{"hook":"TEST"}'


def test_run_single_cycle_handles_quota_exhausted_without_failing_event(tmp_path):
    dummy_mp4 = tmp_path / "out.mp4"
    dummy_mp4.write_bytes(b"0" * 5000)

    ledger = FirstTimeLedger()
    mock_worker = MagicMock()
    mock_worker.process_url_job.return_value = {
        "status": "COMPLETED",
        "output_path": str(dummy_mp4),
        "qc_passed": True,
        "caption": "Test caption",
    }
    ig = InstagramPublisher(access_token="tok", account_id="123", dry_run=False)

    from src.publishing.publish_health import PublishHealthManager

    with patch.object(ig, "get_recent_reels", return_value=[]), \
         patch.object(ig, "create_reel_container", side_effect=QuotaExhaustedError("cap hit")), \
         patch("scripts.run_autonomous_cycle.PublishHealthManager", return_value=PublishHealthManager(health_path=tmp_path / "h.json")), \
         patch("scripts.run_autonomous_cycle.r2_storage") as mock_r2:
        mock_r2.is_configured = True
        mock_r2.upload_reel.return_value = "https://example.supabase.co/storage/v1/object/public/b/out.mp4"
        res = run_single_cycle(
            publish_to_instagram=True,
            ledger=ledger,
            ig_publisher=ig,
            worker=mock_worker,
            allow_scavenge=False,
        )
        assert res["status"] == "QUOTA_PAUSED"
        mock_r2.delete_reel.assert_called_once()


def test_transcription_extracts_valid_wav_audio(sample_video, tmp_path):
    from src.editor.transcription import GroqTranscriptionEngine
    eng = GroqTranscriptionEngine()
    out_wav = tmp_path / "slice.wav"
    ok = eng.extract_audio_slice(sample_video, 0.5, 2.0, str(out_wav))
    assert ok is True
    assert out_wav.exists() and out_wav.stat().st_size > 1000


def test_run_cycle_skips_same_failed_url_on_retry():
    """When one video URL fails ingest, the next attempt in the same session moves to another URL without burning retries."""
    from scripts.run_autonomous_cycle import _pull_next_candidate
    ledger = FirstTimeLedger()
    ig = InstagramPublisher(access_token="", account_id="123", dry_run=True)

    failed_url = "https://www.youtube.com/watch?v=qSyo5d-dVzA"
    ev = _pull_next_candidate(
        ledger,
        ig,
        skipped_keys=set(),
        allow_scavenge=False,
        attempted_ids=set(),
        failed_urls={failed_url},
    )
    assert ev is not None
    assert ev["stream_url"] != failed_url


def test_live_worker_prefers_wireproxy_http_with_android_client(monkeypatch, tmp_path):
    """When wireproxy HTTP bridge (127.0.0.1:8080) is active, yt-dlp runs android first with HTTP_PROXY set."""
    from pathlib import Path
    from src.ingest.live_worker import LiveIngestWorker

    worker = LiveIngestWorker()
    worker.ytdlp_bin = "yt-dlp"
    captured = []

    def fake_run(cmd, **kwargs):
        captured.append((cmd, kwargs.get("env")))
        out_path = Path(cmd[cmd.index("-o") + 1])
        out_path.write_bytes(b"0" * 600_000)

        class Res:
            returncode = 0
            stdout = ""
            stderr = ""

        return Res()

    monkeypatch.setattr("os.path.exists", lambda p: True if p == "yt-dlp" else False)
    monkeypatch.setattr("src.ingest.live_worker.get_candidate_proxies", lambda: ["http://127.0.0.1:8080"])
    monkeypatch.setattr("subprocess.run", fake_run)
    monkeypatch.setattr(worker.probe, "probe", lambda p: {"has_video": True, "duration_ms": 60_000})

    res = worker.fetch_stream_sample("https://www.youtube.com/watch?v=E07OTlhncP0", tmp_path, "*00:02:10-00:03:20")
    assert res.exists()
    cmd0, env0 = captured[0]
    assert "--proxy" in cmd0 and "http://127.0.0.1:8080" in cmd0
    assert any("player_client=android" in a or "player_client=mediaconnect" in a for a in cmd0)
    assert "--js-runtimes" not in cmd0
    assert env0 is not None and env0.get("HTTP_PROXY") == "http://127.0.0.1:8080"


def test_filtergraph_uses_exact_cam_rect_and_mid_left():
    from src.editor.planner import EditorialPlanner
    from src.editor.filtergraph import FiltergraphGenerator

    planner = EditorialPlanner(1080, 1920, 60.0)
    plan_rect = planner.create_edit_plan(
        "p-rect", "t-rect", "r-1", "a-1",
        {"window_start_ms": 0, "window_end_ms": 20000, "cam_rect": {"x": 0.0, "y": 0.443, "w": 0.2, "h": 0.2088}},
        layout_mode="split",
    )
    cmd_str = " ".join(FiltergraphGenerator.build_render_command("in.mp4", "out.mp4", plan_rect))
    assert "crop=iw*0.2000:ih*0.2088:iw*0.0000:ih*0.4430" in cmd_str

    plan_mid = planner.create_edit_plan(
        "p-mid", "t-mid", "r-1", "a-1",
        {"window_start_ms": 0, "window_end_ms": 20000, "cam_position": "mid_left"},
        layout_mode="split",
    )
    cmd_mid_str = " ".join(FiltergraphGenerator.build_render_command("in.mp4", "out.mp4", plan_mid))
    assert "crop=iw*0.24:ih*0.30:0:ih*0.36" in cmd_mid_str


def test_live_worker_switches_split_to_blur_fill_when_no_facecam_detected(sample_video):
    from src.ingest.live_worker import LiveIngestWorker

    worker = LiveIngestWorker()
    with patch("src.editor.facecam_detector.detect_facecam_region", return_value=None):
        res = worker.process_url_job(url=sample_video, creator_name="IShowSpeed", layout_mode="split")
    assert res["status"] == "COMPLETED"
    assert res["qc_passed"] is True


def test_live_worker_captures_active_live_stream_without_seek(monkeypatch, tmp_path):
    from pathlib import Path
    from src.ingest.live_worker import LiveIngestWorker

    worker = LiveIngestWorker()
    worker.ytdlp_bin = "yt-dlp"
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs.get("env")))
        class Res:
            returncode = 0
            stdout = "https://manifest.googlevideo.com/api/manifest/hls_playlist/live\n"
            stderr = ""
        if any("ffmpeg" in str(c) for c in cmd[:1]):
            Path(cmd[-1]).write_bytes(b"0" * 600_000)
        return Res()

    monkeypatch.setattr("os.path.exists", lambda p: True if p == "yt-dlp" else False)
    monkeypatch.setattr("src.ingest.live_worker.get_candidate_proxies", lambda: ["http://127.0.0.1:8080"])
    monkeypatch.setattr("subprocess.run", fake_run)
    monkeypatch.setattr(worker.probe, "probe", lambda p: {"has_video": True, "duration_ms": 65_000})

    out = worker.fetch_stream_sample("https://www.youtube.com/watch?v=91c96JtcIFg", tmp_path, "LIVE:65")
    assert out.exists()
    assert len(calls) == 2
    g_cmd, g_env = calls[0]
    ff_cmd, ff_env = calls[1]
    assert "-g" in g_cmd and "--download-sections" not in g_cmd
    assert "-ss" not in ff_cmd and "-t" in ff_cmd and "65" in ff_cmd
    assert ff_env is not None and ff_env.get("HTTP_PROXY") == "http://127.0.0.1:8080"


def test_youtube_scavenger_ranks_live_and_marathon_high_views(monkeypatch):
    from src.detection.youtube_scavenger import YouTubeScavenger

    scav = YouTubeScavenger(ytdlp_bin="yt-dlp")
    fake_items = [
        {"id": "low1", "url": "https://www.youtube.com/watch?v=low1", "title": "Low View", "uploader": "Guy", "view_count": 5000, "duration": 600, "live_status": "", "is_live": False},
        {"id": "mar1", "url": "https://www.youtube.com/watch?v=mar1", "title": "IShowSpeed 24h Marathon", "uploader": "IShowSpeed", "view_count": 38_000_000, "duration": 85_000, "live_status": "was_live", "is_live": False},
        {"id": "liv1", "url": "https://www.youtube.com/watch?v=liv1", "title": "IShowSpeed LIVE Now", "uploader": "IShowSpeed", "view_count": 900_000, "duration": 0, "live_status": "is_live", "is_live": True},
    ]
    monkeypatch.setattr(scav, "search_topic", lambda q, limit=6: fake_items if "live" in q else [])
    monkeypatch.setattr(scav.scout_agent, "generate_viral_plan_for_stream", lambda **kw: {"hook": "HOOK", "title": "TITLE", "caption": "CAP", "section_offset_sec": 300})
    queued = []
    monkeypatch.setattr(scav.ledger, "register_discovered_event", lambda ev: queued.append(ev) or "id-1")

    res = scav.scavenge_and_queue_viral_moments(max_new_events=3)
    assert len(res) == 3
    assert queued[0]["stream_url"].endswith("liv1") and queued[0]["section_range"] == "LIVE:65"
    assert queued[1]["stream_url"].endswith("mar1")  # >8h VOD no longer dropped!
