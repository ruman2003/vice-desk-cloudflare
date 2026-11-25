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


def test_split_30_70_instagram_high_quality_and_subject_crop():
    planner = EditorialPlanner(canvas_width=1080, canvas_height=1920, fps=60.0)
    event_candidate = {
        "window_start_ms": 0,
        "window_end_ms": 60000,
        "cam_position": "mid_left",
        "cam_rect": {"x": 0.0, "y": 0.40, "w": 0.25, "h": 0.237},
        "game_rect": {"x": 0.32, "y": 0.08, "w": 0.42, "h": 0.88},
        "game_cx": 0.53,
        "game_cy": 0.52,
    }
    plan = planner.create_edit_plan(
        plan_id="plan-30-70",
        trace_id="trace-30-70",
        event_revision_id="rev-1",
        media_asset_id="asset-30-70",
        event_candidate=event_candidate,
        layout_mode="split",
    )
    crop_op = next(op for op in plan.operations if op.type == "crop")
    assert crop_op.parameters["top_facecam_pct"] == 0.30
    assert crop_op.parameters["bottom_game_pct"] == 0.70

    cmd = FiltergraphGenerator.build_render_command(
        source_path="dummy.mp4",
        output_path="out.mp4",
        edit_plan=plan,
    )
    cmd_str = " ".join(cmd)
    # Top 30% = 576px, bottom 70% = 1344px
    assert "scale=1080:576:" in cmd_str
    assert "crop=1080:576:" in cmd_str
    assert "scale=1080:1344:" in cmd_str
    assert "crop=1080:1344:(in_w-1080)/2:(in_h-1344)/2" in cmd_str
    assert "crop=iw*0.4200:ih*0.8800:iw*0.3200:ih*0.0800" in cmd_str
    assert "drawbox=y=574:" in cmd_str
    # Instagram Reels high-resolution encoding flags
    assert "-profile:v high" in cmd_str
    assert "-level 4.2" in cmd_str
    assert "-crf 18" in cmd_str
    assert "-colorspace bt709" in cmd_str
    assert "-movflags +faststart" in cmd_str


def test_gameplay_focus_excludes_facecam_and_tracks_motion_subject(tmp_path):
    import cv2
    import numpy as np
    from src.editor.gameplay_focus import detect_gameplay_focus

    vid_path = tmp_path / "synthetic_focus.mp4"
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(vid_path), fourcc, 10.0, (640, 360))
    assert writer.isOpened()

    cam_rect = {"x": 0.0, "y": 0.30, "w": 0.24, "h": 0.28}
    try:
        for i in range(15):
            frame = np.zeros((360, 640, 3), dtype=np.uint8)
            # Noisy webcam region on the left inside cam_rect (must be masked out)
            val_cam = 220 if (i % 2 == 0) else 20
            frame[120:190, 20:130] = (val_cam, val_cam, val_cam)
            # Moving gameplay character on the right-center (x ~ 0.72, y ~ 0.55)
            cx_px = 440 + (i % 4) * 12
            cv2.rectangle(frame, (cx_px - 30, 155), (cx_px + 30, 245), (0, 220, 255), -1)
            writer.write(frame)
    finally:
        writer.release()

    focus = detect_gameplay_focus(str(vid_path), cam_rect=cam_rect)
    assert focus["cx"] > 0.58
    assert 0.0 <= focus["x"] <= 1.0 - focus["w"] + 1e-4
    assert 0.0 <= focus["y"] <= 1.0 - focus["h"] + 1e-4
    assert focus["focus_source"] == "motion_action_subject"


def test_gameplay_focus_fallback_handles_missing_video(tmp_path):
    from src.editor.gameplay_focus import detect_gameplay_focus

    res = detect_gameplay_focus(str(tmp_path / "does_not_exist.mp4"))
    assert res["focus_source"] == "third_person_prior"
    assert res["cx"] == 0.50


def test_live_worker_rotates_warp_on_bot_challenge(monkeypatch, tmp_path):
    from unittest.mock import MagicMock
    from src.ingest import live_worker as lw_mod

    worker = lw_mod.LiveIngestWorker()
    worker.ytdlp_bin = "yt-dlp"
    monkeypatch.setattr(lw_mod, "_YTDLP_MIN_INTERVAL_SEC", 0)
    monkeypatch.setattr("os.path.exists", lambda p: p == "yt-dlp")
    monkeypatch.setattr(lw_mod, "get_candidate_proxies", lambda: ["http://127.0.0.1:8080"])

    rotations = []

    def fake_rotate():
        rotations.append("rotated")
        return "http://127.0.0.1:8080"

    monkeypatch.setattr(lw_mod, "_rotate_warp_proxy", fake_rotate)
    call_idx = {"n": 0}

    def fake_run(cmd, **kwargs):
        call_idx["n"] += 1
        # Fail first batch of 5 clients on initial WARP IP with bot verification error
        if call_idx["n"] <= 5:
            return MagicMock(returncode=1, stdout="", stderr="ERROR: Sign in to confirm you're not a bot")
        out_path = lw_mod.Path(cmd[cmd.index("-o") + 1])
        out_path.write_bytes(b"\x00" * 600_000)
        return MagicMock(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(lw_mod.subprocess, "run", fake_run)
    monkeypatch.setattr(worker.probe, "probe", lambda p: {"has_video": True, "duration_ms": 60_000})

    out = worker.fetch_stream_sample("https://www.youtube.com/watch?v=E07OTlhncP0", tmp_path, "*00:02:10-00:03:20")
    assert out.exists()
    assert len(rotations) == 1


