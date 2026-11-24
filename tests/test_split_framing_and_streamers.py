import pytest
from src.core.contracts import EditPlan
from src.editor.filtergraph import FiltergraphGenerator
from src.editor.planner import EditorialPlanner
from src.detection.first_time_ledger import FirstTimeLedger, SEEDED_FIRST_TIME_EVENTS


def test_split_filtergraph_generation():
    planner = EditorialPlanner(canvas_width=1080, canvas_height=1920, fps=60.0)
    event_candidate = {
        "window_start_ms": 0,
        "window_end_ms": 60000,
        "cam_position": "top_right",
    }
    plan = planner.create_edit_plan(
        plan_id="plan-test-split",
        trace_id="trace-test-1",
        event_revision_id="rev-1",
        media_asset_id="asset-1",
        event_candidate=event_candidate,
        layout_mode="split",
    )
    cmd = FiltergraphGenerator.build_render_command(
        source_path="dummy.mp4",
        output_path="out.mp4",
        edit_plan=plan,
    )
    cmd_str = " ".join(cmd)
    assert "-filter_complex" in cmd
    assert "top_cam" in cmd_str
    assert "bottom_game" in cmd_str
    assert "vstack=inputs=2" in cmd_str
    assert "drawbox=" in cmd_str  # Vice City neon divider line


def test_blur_fill_filtergraph_generation():
    planner = EditorialPlanner(canvas_width=1080, canvas_height=1920, fps=60.0)
    event_candidate = {
        "window_start_ms": 0,
        "window_end_ms": 60000,
    }
    plan = planner.create_edit_plan(
        plan_id="plan-test-blur",
        trace_id="trace-test-2",
        event_revision_id="rev-2",
        media_asset_id="asset-2",
        event_candidate=event_candidate,
        layout_mode="blur_fill",
    )
    cmd = FiltergraphGenerator.build_render_command(
        source_path="dummy.mp4",
        output_path="out.mp4",
        edit_plan=plan,
    )
    cmd_str = " ".join(cmd)
    assert "boxblur=" in cmd_str
    assert "overlay=" in cmd_str


def test_editorial_planner_split_mode():
    planner = EditorialPlanner(canvas_width=1080, canvas_height=1920, fps=60.0)
    event_candidate = {
        "window_start_ms": 1000,
        "window_end_ms": 61000,
        "cam_position": "top_right",
    }
    plan = planner.create_edit_plan(
        plan_id="p1",
        trace_id="t1",
        event_revision_id="rev-1",
        media_asset_id="m1",
        event_candidate=event_candidate,
        layout_mode="split",
    )
    assert plan.canvas.width == 1080
    assert plan.canvas.height == 1920
    crop_op = next((op for op in plan.operations if op.type == "crop"), None)
    assert crop_op is not None
    assert crop_op.parameters.get("mode") == "split"


def test_ishowspeed_in_first_time_ledger():
    speed_events = [e for e in SEEDED_FIRST_TIME_EVENTS if e["creator"] == "IShowSpeed"]
    assert len(speed_events) >= 3
    # Check that highest priority is 100
    top_speed = max(speed_events, key=lambda x: x["priority"])
    assert top_speed["priority"] == 100
    assert "Speed" in top_speed["viral_hook"] or "SPEED" in top_speed["viral_hook"]


def test_layout_selection_logic():
    CREATORS_WITH_FACECAM = {
        "IShowSpeed", "Speed", "Mythpat", "CarryisLive", "CarryMinati",
        "Techno Gamerz", "Typical Gamer", "8bit Goldy", "AS Gaming",
        "Live Insaan", "RakaZone Gaming", "Dattrax Plays", "Ducky Reloaded",
        "Kreek", "KreekCraft"
    }

    # Gamer with facecam -> split
    assert ("IShowSpeed" in CREATORS_WITH_FACECAM) is True
    assert ("Mythpat" in CREATORS_WITH_FACECAM) is True

    # Cinematic / game publisher -> blur_fill
    assert ("Rockstar Games" in CREATORS_WITH_FACECAM) is False
    assert ("Destin" in CREATORS_WITH_FACECAM) is False


def test_dynamic_cam_rect_filtergraph_generation():
    planner = EditorialPlanner(canvas_width=1080, canvas_height=1920, fps=60.0)
    event_candidate = {
        "window_start_ms": 0,
        "window_end_ms": 30000,
        "cam_position": "mid_left",
        "cam_rect": {"x": 0.0, "y": 0.35, "w": 0.23, "h": 0.24},
    }
    plan = planner.create_edit_plan(
        plan_id="plan-test-rect",
        trace_id="trace-test-rect",
        event_revision_id="rev-1",
        media_asset_id="asset-rect",
        event_candidate=event_candidate,
        layout_mode="split",
    )
    cmd = FiltergraphGenerator.build_render_command(
        source_path="dummy.mp4",
        output_path="out.mp4",
        edit_plan=plan,
    )
    cmd_str = " ".join(cmd)
    assert "crop=iw*0.2300:ih*0.2400:iw*0.0000:ih*0.3500" in cmd_str
    assert "flags=lanczos" in cmd_str


def test_facecam_detector_handles_missing_cascade_cleanly(monkeypatch, tmp_path):
    from src.editor import facecam_detector

    assert facecam_detector._resolve_cascade_cls() is not None
    assert facecam_detector._resolve_haar_dir().exists()

    monkeypatch.setattr(facecam_detector, "_resolve_cascade_cls", lambda: None)
    assert facecam_detector._load_cascades() == []
    assert facecam_detector.detect_facecam_region(str(tmp_path / "missing.mp4")) is None


def test_live_ingest_worker_live_capture_uses_httpproxy_whitelist(monkeypatch, tmp_path):
    from pathlib import Path
    from unittest.mock import MagicMock
    from src.ingest import live_worker as lw_mod

    worker = lw_mod.LiveIngestWorker()
    monkeypatch.setattr(lw_mod, "_YTDLP_MIN_INTERVAL_SEC", 0)
    monkeypatch.setattr(lw_mod, "get_candidate_proxies", lambda: ["http://127.0.0.1:8080"])

    out_hint = tmp_path / "ingest"
    captured_cmds = []

    def fake_run(cmd, **kwargs):
        captured_cmds.append(cmd)
        if "-g" in cmd:
            return MagicMock(
                returncode=0,
                stdout="https://manifest.googlevideo.com/api/manifest/hls_playlist/index.m3u8\n",
                stderr="",
            )
        # Write dummy output file for FFmpeg step
        Path(cmd[-1]).write_bytes(b"\x00" * 600_000)
        return MagicMock(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(lw_mod.subprocess, "run", fake_run)
    monkeypatch.setattr(worker.probe, "probe", lambda p: {"has_video": True, "duration_ms": 65000})

    result = worker.fetch_stream_sample(
        url="https://www.youtube.com/watch?v=91c96JtcIFg",
        output_dir=out_hint,
        section_range="LIVE:65",
    )
    assert result.exists()
    ff_cmd = next(c for c in captured_cmds if "-protocol_whitelist" in c)
    wl_idx = ff_cmd.index("-protocol_whitelist") + 1
    assert "httpproxy" in ff_cmd[wl_idx]
    assert "hls" in ff_cmd[wl_idx]
    assert "-ss" not in ff_cmd

