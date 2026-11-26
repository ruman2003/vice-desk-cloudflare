"""
End-to-End Tests for Leak-Proof Resilience, System User Asset Discovery,
110% Instagram Insights, Niche Competitor Learning, YouTube Heatmap/Insights,
and Self-Learning Report Generation.
"""
import io
import json
import os
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.analytics.grok_survival_optimizer import (
    EvolutionConfigManager,
    GrokClient,
    GrokSurvivalGrowthAdvisor,
    InstagramInsightsCollector,
    SurvivalStateManager,
)
from src.analytics.niche_intelligence import (
    NicheIntelligenceEngine,
    extract_heatmap_peak_sec,
    is_niche_relevant,
)
from src.core.resilience import (
    atomic_write_json,
    cleanup_stale_workspace_files,
    redact_secrets,
    token_fingerprint,
)
from src.publishing.publish_health import PublishHealthManager
from src.publishing.publishers import InstagramPublisher
from scripts.run_autonomous_cycle import _preflight_meta_gate


def test_secret_redaction_and_atomic_write_and_cleanup(tmp_path):
    raw = (
        "Failed GET https://graph.facebook.com/v19.0/123?access_token=EAABsecret999999999999 "
        "Bearer gsk_1234567890abcdef http://myuser:mypassword@84.247.60.125:6095"
    )
    redacted = redact_secrets(raw)
    assert "EAABsecret999999999999" not in redacted
    assert "gsk_1234567890abcdef" not in redacted
    assert "mypassword" not in redacted
    assert "[REDACTED]" in redacted

    target = tmp_path / "state.json"
    atomic_write_json(target, {"ok": True, "count": 3})
    assert json.loads(target.read_text(encoding="utf-8")) == {"ok": True, "count": 3}
    assert not any(p.name.endswith(".tmp") for p in tmp_path.iterdir())

    # Stale temp file reaper removes transient media/cookies without touching python/json state
    (tmp_path / "data" / "temp").mkdir(parents=True)
    (tmp_path / "data" / "rendered").mkdir(parents=True)
    stale_cookie = tmp_path / "data" / "temp" / "cookies_abcd1234.txt"
    stale_mp4 = tmp_path / "data" / "rendered" / "render-11112222.mp4"
    keep_json = tmp_path / "data" / "rendered" / "notes.json"
    stale_cookie.write_text("cookie", encoding="utf-8")
    stale_mp4.write_bytes(b"0" * 1024)
    keep_json.write_text("{}", encoding="utf-8")
    old_ts = (datetime.now(timezone.utc) - timedelta(hours=3)).timestamp()
    os.utime(stale_cookie, (old_ts, old_ts))
    os.utime(stale_mp4, (old_ts, old_ts))

    removed = cleanup_stale_workspace_files(tmp_path, max_age_minutes=60)
    assert removed == 2
    assert not stale_cookie.exists()
    assert not stale_mp4.exists()
    assert keep_json.exists()


def test_token_rotation_auto_clears_publish_health_cooldown(tmp_path):
    health = PublishHealthManager(health_path=tmp_path / "publish_health.json")
    health.record_pause(
        "PAUSED_META_BLOCKED",
        "Blocked access_token=EAABsecret9999999999999",
        error_code=200,
        error_subcode=5258005,
        current_token="old_token_value",
    )
    assert "EAABsecret" not in (health.state["last_error"] or "")
    assert health.state["token_fingerprint"] == token_fingerprint("old_token_value")

    # Same token remains cooled off
    can_same, _ = health.can_attempt_probe(current_token="old_token_value")
    assert can_same is False

    # Rotated new System User token bypasses stale cooldown immediately
    can_new, reason = health.can_attempt_probe(current_token="new_system_user_token")
    assert can_new is True
    assert reason == "token_rotated_probe_now"


def test_system_user_asset_discovery_and_missing_permissions_diagnosis(tmp_path):
    ig = InstagramPublisher(access_token="sys_tok", account_id="17841467596649798", dry_run=False)

    # 1. Auto-discovers IG asset via System User business portfolio when direct ID + /me/accounts return empty
    def fake_urlopen_discover(req, timeout=12):
        url = req.full_url
        resp = MagicMock()
        resp.__enter__.return_value = resp
        if "/17841467596649798?" in url:
            raise urllib.error.HTTPError(
                url, 400, "Bad", {}, io.BytesIO(b'{"error":{"message":"Unsupported get request","code":100}}')
            )
        if "/me?" in url:
            resp.read.return_value = json.dumps({"id": "61597067606267", "name": "gta 6"}).encode()
            return resp
        if "/me/accounts" in url or "/assigned_pages" in url:
            resp.read.return_value = json.dumps({"data": []}).encode()
            return resp
        if "assigned_instagram_accounts" in url:
            resp.read.return_value = json.dumps({
                "data": [{"id": "17841467596649798", "username": "hritiksingh_8", "name": "Hritik"}]
            }).encode()
            return resp
        raise RuntimeError(f"Unexpected url {url}")

    with patch("urllib.request.urlopen", side_effect=fake_urlopen_discover):
        res = ig.verify_credentials()
    assert res["valid"] is True
    assert res["status"] == "CONNECTED"
    assert res["username"] == "hritiksingh_8"

    # 2. Missing assets / scopes cleanly sets valid=False and records PAUSED_MISSING_PERMISSIONS
    def fake_urlopen_missing(req, timeout=12):
        url = req.full_url
        resp = MagicMock()
        resp.__enter__.return_value = resp
        if "/17841467596649798?" in url:
            raise urllib.error.HTTPError(
                url, 400, "Bad", {}, io.BytesIO(b'{"error":{"message":"Unsupported get request","code":100}}')
            )
        if "/me?" in url:
            resp.read.return_value = json.dumps({"id": "61597067606267", "name": "gta 6"}).encode()
            return resp
        if "me/permissions" in url:
            resp.read.return_value = json.dumps({
                "data": [
                    {"permission": "instagram_basic", "status": "granted"},
                    {"permission": "pages_show_list", "status": "declined"},
                ]
            }).encode()
            return resp
        resp.read.return_value = json.dumps({"data": []}).encode()
        return resp

    with patch("urllib.request.urlopen", side_effect=fake_urlopen_missing):
        res_miss = ig.verify_credentials()
    assert res_miss["valid"] is False
    assert res_miss["status"] == "MISSING_ASSET_PERMISSIONS"
    assert "instagram_content_publish" in res_miss["missing_permissions"]

    health = PublishHealthManager(health_path=tmp_path / "ph.json")
    pause = _preflight_meta_gate(ig, health, {"ig_health": res_miss})
    assert pause == "PAUSED_MISSING_PERMISSIONS"


def test_niche_intelligence_cross_platform_learning_and_report(tmp_path):
    assert is_niche_relevant("IShowSpeed GTA 6 Vice City Airport Chaos") is True
    assert is_niche_relevant("10-minute Vegan Pasta Recipe") is False

    # YouTube heatmap climax locks onto peak value after intro, shifted -8s pre-roll
    peak = extract_heatmap_peak_sec({
        "duration": 600,
        "heatmap": [
            {"start_time": 2.0, "value": 0.99},  # intro skipped
            {"start_time": 120.0, "value": 0.35},
            {"start_time": 248.0, "value": 0.96},
        ],
    })
    assert peak == 240

    engine = NicheIntelligenceEngine(
        report_json_path=tmp_path / "intel.json",
        report_md_path=tmp_path / "intel.md",
        ytdlp_bin="yt-dlp",
    )

    ig = MagicMock(dry_run=False, access_token="tok", account_id="17841467596649798", base_url="https://graph.facebook.com/v19.0")
    ig.get_recent_reels.return_value = [
        {
            "id": "m1",
            "like_count": 120,
            "comments_count": 14,
            "timestamp": "2026-11-26T05:00:00+00:00",
            "caption": "WAIT FOR CARRY'S FACE 💀\nStreamer: CarryisLive\n#GTA6 #CarryMinati",
        }
    ]

    # Mock Business Discovery (includes an off-niche post that MUST be filtered out!)
    def fake_http(url, headers=None, timeout=12):
        if "business_discovery.username(ishowspeed)" in url:
            return {
                "business_discovery": {
                    "username": "ishowspeed",
                    "followers_count": 1000000,
                    "media": {
                        "data": [
                            {
                                "id": "bd1",
                                "caption": "NO WAY GTA 6 POLICE DID THIS 😂 Share with your duo!\n#GTA6 #ViceCity #GamingReels",
                                "like_count": 85000,
                                "comments_count": 1400,
                                "media_product_type": "REELS",
                            },
                            {
                                "id": "bd_off",
                                "caption": "Random shoe unboxing today!",
                                "like_count": 90000,
                                "comments_count": 500,
                                "media_product_type": "REELS",
                            },
                        ]
                    },
                }
            }
        if "/insights?" in url:
            return {
                "data": [
                    {"name": "reach", "total_value": {"value": 4200}},
                    {"name": "profile_views", "total_value": {"value": 150}},
                ]
            }
        return {}

    collector = InstagramInsightsCollector()

    def fake_collector_fetch(url, timeout=12):
        if "fields=followers_count" in url:
            return {"followers_count": 500, "media_count": 20}
        return {
            "data": [
                {"name": "views", "values": [{"value": 9200}]},
                {"name": "shares", "values": [{"value": 55}]},
                {"name": "saved", "values": [{"value": 30}]},
                {"name": "ig_reels_avg_watch_time", "values": [{"value": 14500}]},
            ]
        }

    with patch.object(engine, "_http_get_json", side_effect=fake_http), \
         patch.object(engine, "_ytdlp_search_rich", return_value=[
             {"id": "yt1", "title": "IShowSpeed GTA 6 Shorts Madness", "uploader": "IShowSpeed", "views": 2500000, "likes": 180000, "duration": 42, "like_ratio_pct": 7.2, "url": "https://www.youtube.com/watch?v=yt1"}
         ]), \
         patch.object(engine, "_collect_own_youtube_channel_insights", return_value={"available": False}), \
         patch.object(collector, "_fetch_json", side_effect=fake_collector_fetch), \
         patch("src.analytics.grok_survival_optimizer.cloudflare_ai") as mock_cf:
        mock_cf.is_configured = False
        evo = EvolutionConfigManager(config_path=tmp_path / "evo.json")
        surv = SurvivalStateManager(state_path=tmp_path / "surv.json")
        advisor = GrokSurvivalGrowthAdvisor(
            grok_client=GrokClient(api_key=""),
            insights_collector=collector,
            survival_manager=surv,
            evolution_manager=evo,
            niche_engine=engine,
        )
        res = advisor.refresh_and_adapt(
            ig,
            enable_niche_discovery=True,
            publish_health_state={"status": "HEALTHY"},
        )

    assert res["report"] is not None
    assert (tmp_path / "intel.json").exists()
    assert (tmp_path / "intel.md").exists()
    assert res["report"]["niche_instagram"]["niche_posts_analyzed"] == 1  # Off-niche shoe post filtered!
    assert "#ViceCity" in res["evolution"]["learned_hashtags"]
    assert any("IShowSpeed" in q for q in res["evolution"]["learned_search_queries"])
    sys_prompt = advisor.build_survival_system_prompt()
    assert "Niche Competitors" in sys_prompt
    assert "YouTube Niche Top Performers" in sys_prompt
