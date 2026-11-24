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

    with patch.object(ig, "get_recent_reels", return_value=[]), \
         patch.object(ig, "create_reel_container", side_effect=QuotaExhaustedError("cap hit")), \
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
