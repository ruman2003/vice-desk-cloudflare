"""
Tests for Grok Survival-Mode Growth Optimizer & 2026 Instagram Reels Engine.
"""
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from src.analytics.grok_survival_optimizer import (
    GrokClient,
    GrokSurvivalGrowthAdvisor,
    InstagramInsightsCollector,
    SurvivalStateManager,
    _extract_targeted_hashtags,
)


def test_survival_credit_economy_rewards_and_respawns_on_death(tmp_path):
    state_file = tmp_path / "survival_state.json"
    mgr = SurvivalStateManager(state_path=state_file)
    t0 = datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc)

    # 1. Baseline checkpoint establishes metrics cleanly
    s1 = mgr.evaluate_cycle(
        {
            "available": True,
            "followers": 100,
            "total_views": 1000,
            "total_likes": 50,
            "total_comments": 5,
            "total_shares": 2,
            "total_saves": 4,
        },
        now_utc=t0,
    )
    assert s1["generation"] == 1
    assert s1["credits"] == 498.0  # nominal 2-credit heartbeat burn

    # 2. 24h later with 0 growth -> loses 50 daily burn credits -> HUNGRY/lower tier
    t1 = t0 + timedelta(hours=24)
    s2 = mgr.evaluate_cycle(
        {
            "available": True,
            "followers": 100,
            "total_views": 1000,
            "total_likes": 50,
            "total_comments": 5,
            "total_shares": 2,
            "total_saves": 4,
        },
        now_utc=t1,
    )
    assert s2["credits"] == 448.0

    # 3. 24h later with real growth (+5 followers, +2000 views, +40 likes, +10 shares) -> recovers to cap 500
    t2 = t1 + timedelta(hours=24)
    s3 = mgr.evaluate_cycle(
        {
            "available": True,
            "followers": 105,
            "total_views": 3000,
            "total_likes": 90,
            "total_comments": 10,
            "total_shares": 12,
            "total_saves": 9,
        },
        now_utc=t2,
    )
    assert s3["credits"] == 500.0
    assert s3["tier"] == "THRIVING"

    # 4. Drop credits near zero & starve 24h -> triggers death postmortem, mutation & respawn (never halts 24/7 loop)
    mgr.state["credits"] = 30.0
    t3 = t2 + timedelta(hours=24)
    s4 = mgr.evaluate_cycle(
        {
            "available": True,
            "followers": 105,
            "total_views": 3000,
            "total_likes": 90,
            "total_comments": 10,
            "total_shares": 12,
            "total_saves": 9,
        },
        now_utc=t3,
    )
    assert s4["generation"] == 2
    assert s4["total_deaths"] == 1
    assert s4["credits"] == 500.0
    assert s4["tier"] == "REBORN_MUTATION"
    assert s4["active_strategy"] != "curiosity_gap_share"


def test_grok_client_posts_survival_prompt_and_parses_json(tmp_path):
    state_file = tmp_path / "survival_state.json"
    mgr = SurvivalStateManager(state_path=state_file)
    mgr.state["credits"] = 140.0
    mgr.state["tier"] = "CRITICAL"

    captured = {}

    def fake_urlopen(req, timeout=25):
        captured["url"] = req.full_url
        captured["auth"] = req.get_header("Authorization")
        captured["body"] = json.loads(req.data.decode("utf-8"))
        resp = MagicMock()
        resp.__enter__.return_value = resp
        resp.read.return_value = json.dumps({
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "hook": "WAIT FOR SPEED'S FACE",
                        "caption": "Send this to your GTA duo right now! Would you survive 5 stars here?",
                        "hashtags": ["#GTA6", "#IShowSpeed", "#ViceCity", "#GamingReels"],
                        "cta_type": "share",
                    })
                }
            }]
        }).encode("utf-8")
        return resp

    grok = GrokClient(api_key="xai-test-key")
    advisor = GrokSurvivalGrowthAdvisor(
        grok_client=grok,
        survival_manager=mgr,
    )
    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        hook, caption = advisor.optimize_clip_copy(
            creator="IShowSpeed",
            headline="IShowSpeed 5-Star Escape",
            viral_hook="SPEED POLICE CHASE",
            caption="Old caption",
            language_hint="en",
        )

    assert captured["url"] == "https://api.x.ai/v1/chat/completions"
    assert captured["auth"] == "Bearer xai-test-key"
    sys_msg = captured["body"]["messages"][0]["content"]
    assert "140.0 / 500.0" in sys_msg
    assert "DIES" in sys_msg
    assert hook == "WAIT FOR SPEED'S FACE"
    assert "Send this to your GTA duo" in caption
    assert "Streamer: IShowSpeed" in caption
    assert 3 <= len([t for t in caption.split() if t.startswith("#")]) <= 5


def test_grok_growth_advisor_safe_fallback_without_keys(tmp_path):
    mgr = SurvivalStateManager(state_path=tmp_path / "survival_state.json")
    grok = GrokClient(api_key="")
    with patch("src.analytics.grok_survival_optimizer.cloudflare_ai") as mock_cf:
        mock_cf.is_configured = False
        advisor = GrokSurvivalGrowthAdvisor(grok_client=grok, survival_manager=mgr)
        hook, caption = advisor.optimize_clip_copy(
            creator="Mythpat",
            headline="Mythpat Supercar Speed Test",
            viral_hook="MYTHPAT FASTEST SUPERCAR",
            caption="Mythpat drives fast #tag1 #tag2 #tag3 #tag4 #tag5 #tag6 #tag7 #tag8",
            language_hint="hi",
        )
    assert hook == "MYTHPAT FASTEST SUPERCAR"
    assert "Streamer: Mythpat" in caption
    tags = _extract_targeted_hashtags([], "Mythpat", limit=5)
    assert 3 <= len(tags) <= 5
    assert "#GTA6" in caption


def test_insights_collector_parses_account_and_media_metrics():
    collector = InstagramInsightsCollector()
    ig = MagicMock()
    ig.dry_run = False
    ig.access_token = "tok"
    ig.account_id = "17841467596649798"
    ig.base_url = "https://graph.facebook.com/v19.0"
    ig.get_recent_reels.return_value = [
        {"id": "m1", "like_count": 240, "comments_count": 18, "caption": "Speed Clip\nStreamer: IShowSpeed"},
        {"id": "m2", "like_count": 30, "comments_count": 2, "caption": "Other Clip\nStreamer: Destin"},
    ]

    def fake_fetch(url, timeout=12):
        if "fields=followers_count" in url:
            return {"followers_count": 1520, "media_count": 25}
        if "/m1/insights" in url:
            return {"data": [{"name": "views", "values": [{"value": 18500}]}, {"name": "shares", "values": [{"value": 42}]}, {"name": "saved", "values": [{"value": 31}]}]}
        return {"data": [{"name": "views", "values": [{"value": 600}]}]}

    with patch.object(collector, "_fetch_json", side_effect=fake_fetch):
        res = collector.collect(ig)

    assert res["available"] is True
    assert res["followers"] == 1520
    assert res["total_views"] == 19100
    assert res["total_likes"] == 270
    assert res["total_shares"] == 42
    assert res["creator_scores"]["IShowSpeed"] > res["creator_scores"]["Destin"]


def test_cloudflare_vtt_parsing_and_lip_sync_gate(tmp_path):
    from src.core.cloudflare_ai import CloudflareWorkersAI, _parse_vtt_to_words
    from src.editor.transcription import verify_lip_sync_alignment

    # 1. Valid WebVTT cues map cleanly inside cue boundaries
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:02.600\nBhai ye kya ho gaya\n\n00:00:04.000 --> 00:00:05.200\nPolice aa gayi\n"
    vtt_words = _parse_vtt_to_words(vtt)
    assert len(vtt_words) == 8
    assert vtt_words[0]["start_ms"] >= 1000
    assert vtt_words[4]["end_ms"] <= 2700
    ok, reason = verify_lip_sync_alignment(vtt_words, clip_duration_ms=45000, timestamp_source="vtt")
    assert ok is True, reason

    # 2. Cloudflare transcribe without VTT or word timestamps MUST NOT fabricate uniform fake words
    wav = tmp_path / "dummy.wav"
    wav.write_bytes(b"RIFF" + b"\x00" * 600)
    cf = CloudflareWorkersAI(account_id="acc", api_token="tok")
    mock_resp = MagicMock()
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.read.return_value = b'{"result": {"text": "Police aa gayi bro"}}'
    with patch("urllib.request.urlopen", return_value=mock_resp):
        tr = cf.transcribe_audio(str(wav), duration_ms=60000)
    assert tr["text"] == "Police aa gayi bro"
    assert tr["words"] == []
    assert tr["timestamp_source"] == "none"

    # 3. Lip-sync gate rejects slow drifted captions & repetition hallucinations
    drifted = [{"word": w, "start_ms": i * 4000, "end_ms": (i + 1) * 4000} for i, w in enumerate(["a", "b", "c", "d"])]
    bad_ok, bad_reason = verify_lip_sync_alignment(drifted, clip_duration_ms=60000, timestamp_source="vtt")
    assert bad_ok is False

    loop_words = [{"word": "you", "start_ms": i * 300, "end_ms": i * 300 + 250} for i in range(8)]
    loop_ok, loop_reason = verify_lip_sync_alignment(loop_words, clip_duration_ms=10000, timestamp_source="word")
    assert loop_ok is False and "hallucination" in loop_reason


def test_evolution_config_self_adaptation_and_anti_dry_copy(tmp_path):
    from src.analytics.grok_survival_optimizer import (
        EvolutionConfigManager,
        score_hook_and_caption,
    )

    # Dry literal press-release caption scores poorly and gets rewritten to conversational copy
    dry_rubric = score_hook_and_caption(
        "CARRYMINATI GUN STORE",
        "CarryMinati tried to hold up an Ammu-Nation style gun store in YCD. #GTA6",
    )
    assert "dry_literal_news_summary" in dry_rubric["issues"]

    evo_file = tmp_path / "evolution_config.json"
    surv_file = tmp_path / "survival_state.json"
    evo = EvolutionConfigManager(config_path=evo_file)
    mgr = SurvivalStateManager(state_path=surv_file)
    grok = GrokClient(api_key="")

    ig = MagicMock()
    ig.dry_run = False
    ig.access_token = "tok"
    ig.account_id = "17841467596649798"
    ig.get_recent_reels.return_value = [
        {"id": "m1", "like_count": 25, "comments_count": 3, "caption": "CarryMinati Clip\nStreamer: CarryisLive"},
        {"id": "m2", "like_count": 0, "comments_count": 0, "caption": "Other Clip\nStreamer: Destin"},
    ]
    collector = InstagramInsightsCollector()

    def fake_fetch(url, timeout=12):
        if "fields=followers_count" in url:
            return {"followers_count": 50, "media_count": 10}
        if "/m1/insights" in url:
            return {
                "data": [
                    {"name": "views", "values": [{"value": 133}]},
                    {"name": "ig_reels_avg_watch_time", "values": [{"value": 6400}]},
                ]
            }
        return {"data": [{"name": "views", "values": [{"value": 10}]}, {"name": "ig_reels_avg_watch_time", "values": [{"value": 3000}]}]}

    with patch.object(collector, "_fetch_json", side_effect=fake_fetch):
        with patch("src.analytics.grok_survival_optimizer.cloudflare_ai") as mock_cf:
            mock_cf.is_configured = False
            advisor = GrokSurvivalGrowthAdvisor(
                grok_client=grok,
                insights_collector=collector,
                survival_manager=mgr,
                evolution_manager=evo,
            )
            res = advisor.refresh_and_adapt(ig)

            # Tightened pacing automatically from low watch time (< 10s -> shortened clip duration & boosted zoom)
            assert res["metrics"]["avg_watch_time_sec"] > 0
            assert evo_file.exists()
            assert res["evolution"]["clip_duration_target_sec"] < 48
            assert res["evolution"]["creator_boosts"]["CarryisLive"] >= 4

            hook, cap = advisor.optimize_clip_copy(
                creator="CarryisLive",
                headline="CarryMinati Robs Gun Store In GTA 6 - Clerk Reacts Realistically",
                viral_hook="CARRYMINATI ROBS GUN STORE",
                caption="CarryMinati tried to hold up an Ammu-Nation gun store in Vice City.",
                language_hint="hi",
                transcript_text="Arre bhai dukaan wale ne shotgun nikaal li bhaago!",
                duration_sec=42.0,
                lip_sync_verified=False,
            )
            assert "tried to hold up" not in cap.lower()
            assert "Streamer: CarryisLive" in cap
            assert 3 <= len([t for t in cap.split() if t.startswith("#")]) <= 5


def test_facecam_detector_rejects_transient_npc_flicker(tmp_path):
    import cv2
    import numpy as np
    from src.editor import facecam_detector

    vid_path = tmp_path / "transient.mp4"
    writer = cv2.VideoWriter(str(vid_path), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (640, 360))
    assert writer.isOpened()
    try:
        for _ in range(15):
            writer.write(np.zeros((360, 640, 3), dtype=np.uint8))
    finally:
        writer.release()

    # Fake only 2 hits (< 4 required frames) -> must reject and return None (blur_fill fallback)
    class FakeCas:
        def __init__(self):
            self.calls = 0

        def detectMultiScale(self, *args, **kwargs):
            self.calls += 1
            if self.calls in (1, 5):
                return [(10, 10, 80, 80)]
            return []

    with patch.object(facecam_detector, "_load_cascades", return_value=[FakeCas()]):
        assert facecam_detector.detect_facecam_region(str(vid_path)) is None


def test_grok_client_and_pool_route_gsk_keys_to_groq(monkeypatch):
    from src.core.groq_pool import load_groq_keys

    monkeypatch.delenv("GROQ_API_KEYS", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setenv("GROK_API_KEY", '"gsk_test_secret_123"')

    keys = load_groq_keys()
    assert keys == ["gsk_test_secret_123"]

    captured = {}

    def fake_urlopen(req, timeout=25):
        captured["url"] = req.full_url
        captured["auth"] = req.get_header("Authorization")
        captured["body"] = json.loads(req.data.decode("utf-8"))
        resp = MagicMock()
        resp.__enter__.return_value = resp
        resp.read.return_value = json.dumps({
            "choices": [{"message": {"content": "{\"hook\":\"WAIT FOR THIS\",\"caption\":\"Real talk!\",\"hashtags\":[\"#GTA6\"]}"}}]
        }).encode("utf-8")
        return resp

    client = GrokClient()
    assert client.is_groq is True
    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        out = client.chat([{"role": "user", "content": "hi"}])

    assert "WAIT FOR THIS" in out
    assert captured["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert captured["auth"] == "Bearer gsk_test_secret_123"
    assert captured["body"]["model"] == "llama-3.3-70b-versatile"
