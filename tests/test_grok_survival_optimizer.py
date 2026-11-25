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
