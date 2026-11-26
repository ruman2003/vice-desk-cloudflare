"""
Strict Typed FFmpeg Filtergraph Generator.
Constructs complex FFmpeg filter graphs in pure Python without shell interpolation,
eliminating shell-injection vulnerabilities.
Supports:
- Split layout (Facecam top 30% + Gameplay bottom 70%) with subject-aware gameplay crop and Vice City neon divider
- Blur-Fill layout (16:9 gameplay centered + 25px Gaussian blurred background)
- Center ROI layout (tight 9:16 vertical crop)
- Word-level ASS subtitles with native libass rendering
- EBU R128 Broadcast Audio Loudness Normalization (-13 LUFS, -0.5 dBTP)
- Instagram-optimised H.264 High 4.2, Capped CRF 18, BT.709 color, yuv420p, closed 2s GOP, faststart
"""
from typing import List, Dict, Any, Optional, Tuple
from src.core.contracts import EditPlan


def _clamp_norm_rect(rect: Any, min_size: float = 0.10) -> Optional[Tuple[float, float, float, float]]:
    """Safely clamps normalized {x, y, w, h} crop coordinates to [0.0, 1.0]."""
    if not isinstance(rect, dict) or not all(k in rect for k in ("x", "y", "w", "h")):
        return None
    rx = max(0.0, min(0.95, float(rect["x"])))
    ry = max(0.0, min(0.95, float(rect["y"])))
    rw = max(min_size, min(1.0 - rx, float(rect["w"])))
    rh = max(min_size, min(1.0 - ry, float(rect["h"])))
    return (rx, ry, rw, rh)


def _compute_subject_game_rect(
    params: Optional[Dict[str, Any]],
    canvas_w: int,
    bottom_h: int,
    src_ar: float = 16.0 / 9.0,
) -> Tuple[float, float, float, float]:
    """
    Resolves exact aspect-matched normalized gameplay crop (gx, gy, gw, gh).
    Uses explicit `game_rect` from OpenCV focus detection when present, or falls
    back to centering a 70%-panel aspect box around `(game_cx, game_cy)`.
    """
    explicit = _clamp_norm_rect(params.get("game_rect") if params else None, min_size=0.25)
    if explicit is not None:
        return explicit

    game_cx = float(params.get("game_cx", 0.50)) if params else 0.50
    game_cy = float(params.get("game_cy", 0.54)) if params else 0.54
    slot_ar = canvas_w / float(max(1, bottom_h))
    gh = 0.94
    gw = min(0.75, max(0.32, gh * (slot_ar / src_ar)))
    gx = max(0.0, min(1.0 - gw, game_cx - gw / 2.0))
    gy = max(0.0, min(1.0 - gh, game_cy - gh / 2.0))
    return (gx, gy, gw, gh)


class FiltergraphGenerator:
    @staticmethod
    def build_render_command(
        source_path: str,
        output_path: str,
        edit_plan: EditPlan,
        ffmpeg_bin: str = "ffmpeg",
        subtitle_filters: Optional[List[str]] = None,
        ass_subtitle_path: Optional[str] = None,
        sanitize_mode: bool = False,
    ) -> List[str]:
        """
        Builds the FFmpeg command list for rendering an EditPlan into vertical 1080x1920 MP4.
        When `sanitize_mode=True`, forces strict 8-bit yuv420p conversion and strips corrupt
        HDR mastering-display / Opus side-data frames that trigger FFmpeg exit code 187.
        """
        seg = edit_plan.segments[0]
        start_sec = seg.source_start_ms / 1000.0
        duration_sec = (seg.source_end_ms - seg.source_start_ms) / 1000.0

        canvas_w = edit_plan.canvas.width
        canvas_h = edit_plan.canvas.height
        fps = edit_plan.canvas.fps

        # Inspect layout mode from operations
        crop_op = next((op for op in edit_plan.operations if op.type == "crop"), None)
        crop_params = crop_op.parameters if crop_op else {}
        mode = crop_params.get("mode", "center_roi")

        filters = []

        if mode in ("split", "split_cam_game"):
            # Split layout: top facecam reaction (30% = 576px), bottom gameplay (70% = 1344px)
            top_pct = float(crop_params.get("top_facecam_pct", 0.30))
            top_pct = max(0.25, min(0.40, top_pct))
            top_h = int(canvas_h * top_pct)
            if top_h % 2 != 0:
                top_h -= 1
            bottom_h = canvas_h - top_h

            cam_bounds = _clamp_norm_rect(crop_params.get("cam_rect"), min_size=0.10)
            if cam_bounds is not None:
                cx, cy, cw, ch = cam_bounds
                cam_crop_expr = f"crop=iw*{cw:.4f}:ih*{ch:.4f}:iw*{cx:.4f}:ih*{cy:.4f}"
            else:
                cam_pos = crop_params.get("cam_position", "top_right")
                if cam_pos == "top_left":
                    cam_crop_expr = "crop=iw*0.30:ih*0.36:0:0"
                elif cam_pos == "mid_left":
                    cam_crop_expr = "crop=iw*0.24:ih*0.30:0:ih*0.36"
                elif cam_pos == "bottom_left":
                    cam_crop_expr = "crop=iw*0.36:ih*0.42:0:ih*0.50"
                elif cam_pos == "bottom_right":
                    cam_crop_expr = "crop=iw*0.36:ih*0.42:iw*0.64:ih*0.50"
                elif cam_pos == "center":
                    cam_crop_expr = "crop=iw*0.48:ih*0.48:(iw-iw*0.48)/2:0"
                else:  # top_right fallback (e.g. IShowSpeed, Live Insaan)
                    cam_crop_expr = "crop=iw*0.30:ih*0.36:iw*0.70:0"

            gx, gy, gw, gh = _compute_subject_game_rect(crop_params, canvas_w, bottom_h)
            game_crop_expr = (
                f"crop=iw*{gw:.4f}:ih*{gh:.4f}:iw*{gx:.4f}:ih*{gy:.4f},"
                f"scale={canvas_w}:{bottom_h}:force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop={canvas_w}:{bottom_h}:(in_w-{canvas_w})/2:(in_h-{bottom_h})/2,"
                f"unsharp=5:5:0.35:3:3:0.0"
            )

            split_graph = (
                f"[0:v]split=2[in_cam][in_game];"
                f"[in_cam]{cam_crop_expr},scale={canvas_w}:{top_h}:force_original_aspect_ratio=increase:flags=lanczos,crop={canvas_w}:{top_h}:(in_w-{canvas_w})/2:(in_h-{top_h})/2,unsharp=5:5:0.45:3:3:0.0[top_cam];"
                f"[in_game]{game_crop_expr}[bottom_game];"
                f"[top_cam][bottom_game]vstack=inputs=2,drawbox=y={top_h-2}:color=0xFF007F@0.85:width=iw:height=4:t=fill[v_base]"
            )
            filters.append(split_graph)
            last_v = "v_base"

        elif mode == "blur_fill":
            # 16:9 gameplay centered + Gaussian blurred background (memory-efficient zero-leak)
            fg_h = int(canvas_w * 9 / 16)
            if fg_h % 2 != 0:
                fg_h += 1
            blur_graph = (
                f"[0:v]split=2[v_bg_in][v_fg_in];"
                f"[v_bg_in]scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop={canvas_w}:{canvas_h},boxblur=15:3,eq=brightness=-0.25[v_bg];"
                f"[v_fg_in]scale={canvas_w}:{fg_h}:flags=lanczos,unsharp=5:5:0.35:3:3:0.0[v_fg];"
                f"[v_bg][v_fg]overlay=(W-w)/2:(H-h)/2[v_base]"
            )
            filters.append(blur_graph)
            last_v = "v_base"

        else:
            # Centered 9:16 vertical crop with aspect-ratio-safe scale and center crop
            crop_graph = (
                f"[0:v]scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop={canvas_w}:{canvas_h}:(in_w-{canvas_w})/2:(in_h-{canvas_h})/2,"
                f"unsharp=5:5:0.35:3:3:0.0[v_base]"
            )
            filters.append(crop_graph)
            last_v = "v_base"

        # Apply native libass subtitles if provided
        if ass_subtitle_path:
            safe_ass = ass_subtitle_path.replace("\\", "/").replace(":", "\\:")
            filters.append(f"[{last_v}]ass='{safe_ass}'[v_ass]")
            last_v = "v_ass"
        elif subtitle_filters:
            # Fallback legacy drawtext filters
            sub_chain = ",".join(subtitle_filters)
            filters.append(f"[{last_v}]{sub_chain}[v_subs]")
            last_v = "v_subs"

        if sanitize_mode:
            # Normalize HDR10/10-bit pixel streams & reset SAR before x264 so mastering side-data can't fail
            filters.append(f"[{last_v}]format=yuv420p,setsar=1[v_safe]")
            last_v = "v_safe"

        # Audio loudness normalization to high-energy standard (-13 LUFS, -0.5 dBTP) with 1.35x dialogue punch
        audio_filter = (
            "aresample=async=1:first_pts=0,volume=1.35,loudnorm=I=-13:TP=-0.5:LRA=9"
            if sanitize_mode
            else "volume=1.35,loudnorm=I=-13:TP=-0.5:LRA=9"
        )

        complex_filter = ";".join(filters)

        # Capped CRF-18 quality ceiling tuned per duration so reels achieve maximum visual fidelity
        # while staying safely under Supabase's 50 MB upload cap and Meta Graph API limits.
        safe_dur = max(10.0, float(duration_sec or 60.0))
        maxrate_k = max(5500, min(12000, int((43.0 * 8192.0) / safe_dur)))
        bufsize_k = maxrate_k * 2
        gop_frames = max(30, int(fps * 2))
        keyint_min = max(15, int(fps))

        cmd = [
            ffmpeg_bin,
            "-y",  # Overwrite output
            "-threads", "2",  # Restrict threads to prevent cloud container OOM SIGKILL
            "-fflags", "+discardcorrupt+genpts",
            "-err_detect", "ignore_err",
            "-ss", f"{start_sec:.3f}",
            "-t", f"{duration_sec:.3f}",
            "-i", source_path,
            "-filter_complex", complex_filter,
            "-map", f"[{last_v}]",
            "-map", "0:a?",
            "-map_metadata", "-1",
            "-dn",
            "-sn",
            "-max_muxing_queue_size", "1024",
            "-af", audio_filter,
            # Instagram Reels optimal spec: H.264 High Level 4.2 (1080p60), BT.709 yuv420p, closed 2s GOP, faststart
            "-c:v", "libx264",
            "-profile:v", "high",
            "-level", "4.2",
            "-threads:v", "2",
            "-x264-params", "threads=2:lookahead_threads=1",
            "-preset", "fast",
            "-crf", "18",
            "-maxrate", f"{maxrate_k}k",
            "-bufsize", f"{bufsize_k}k",
            "-g", str(gop_frames),
            "-keyint_min", str(keyint_min),
            "-sc_threshold", "0",
            "-bf", "2",
            "-r", str(int(fps)),
            "-pix_fmt", "yuv420p",
            "-colorspace", "bt709",
            "-color_primaries", "bt709",
            "-color_trc", "bt709",
            "-color_range", "tv",
            "-c:a", "aac",
            "-b:a", "192k",
            "-ar", "48000",
            "-movflags", "+faststart",
            output_path,
        ]

        return cmd
