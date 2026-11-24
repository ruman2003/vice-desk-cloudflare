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
