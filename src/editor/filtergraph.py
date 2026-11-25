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
- Instagram-optimised H.264 High 4.0, 3.5 Mbps CBR, yuv420p, faststart
"""
from typing import List, Dict, Any, Optional
from src.core.contracts import EditPlan


class FiltergraphGenerator:
    @staticmethod
    def build_render_command(
        source_path: str,
        output_path: str,
        edit_plan: EditPlan,
        ffmpeg_bin: str = "ffmpeg",
        subtitle_filters: Optional[List[str]] = None,
        ass_subtitle_path: Optional[str] = None,
    ) -> List[str]:
        """
        Builds the FFmpeg command list for rendering an EditPlan into vertical 1080x1920 MP4.
        """
        seg = edit_plan.segments[0]
        start_sec = seg.source_start_ms / 1000.0
        duration_sec = (seg.source_end_ms - seg.source_start_ms) / 1000.0

        canvas_w = edit_plan.canvas.width
        canvas_h = edit_plan.canvas.height
        fps = edit_plan.canvas.fps

        # Inspect layout mode from operations
        crop_op = next((op for op in edit_plan.operations if op.type == "crop"), None)
        mode = crop_op.parameters.get("mode", "center_roi") if crop_op else "center_roi"

        filters = []

        if mode in ("split", "split_cam_game"):
            # Split layout: top facecam reaction (30%), bottom gameplay (70%) with Vice City neon divider
            top_h = int(canvas_h * 0.30)
            if top_h % 2 != 0:
                top_h -= 1
            bottom_h = canvas_h - top_h

            cam_rect = crop_op.parameters.get("cam_rect") if crop_op else None
            if isinstance(cam_rect, dict) and all(k in cam_rect for k in ("x", "y", "w", "h")):
                cx = max(0.0, min(0.95, float(cam_rect["x"])))
                cy = max(0.0, min(0.95, float(cam_rect["y"])))
                cw = max(0.10, min(1.0 - cx, float(cam_rect["w"])))
                ch = max(0.10, min(1.0 - cy, float(cam_rect["h"])))
                cam_crop_expr = f"crop=iw*{cw:.4f}:ih*{ch:.4f}:iw*{cx:.4f}:ih*{cy:.4f}"
            else:
                cam_pos = crop_op.parameters.get("cam_position", "top_right") if crop_op else "top_right"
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

            # Subject-aware gameplay crop: GTA6 third-person view places the main character
            # roughly at the lower-center of the 16:9 frame (cx≈0.50, cy≈0.55–0.65).
            # We read game_cx / game_cy hints written by NarrativeBoundaryEngine + VisualDetector
            # when available; fallback is 75%-wide centre crop biased toward cy=0.60 (excludes
            # top HUD bar and keeps the character and their immediate action prominent).
            game_cx: float = float(crop_op.parameters.get("game_cx", 0.5)) if crop_op else 0.5
            game_cy: float = float(crop_op.parameters.get("game_cy", 0.60)) if crop_op else 0.60
            # Clamp so the 75%-wide strip never overshoots frame edges
            game_cx = max(0.375, min(0.625, game_cx))
            game_cy = max(0.30, min(0.70, game_cy))
            # Vertical offset within the scaled strip: shift down by (game_cy - 0.35)*bottom_h
            # so the character stays centred rather than being cut off at the top
            game_vert_offset = max(0, int((game_cy - 0.35) * bottom_h))
            if game_vert_offset % 2 != 0:
                game_vert_offset -= 1

            game_crop_expr = (
                f"crop=iw*0.75:ih:iw*{game_cx - 0.375:.4f}:0,"
                f"scale={canvas_w}:{bottom_h + game_vert_offset * 2}:force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop={canvas_w}:{bottom_h}:0:{game_vert_offset}"
            )

            split_graph = (
                f"[0:v]split=2[in_cam][in_game];"
                f"[in_cam]{cam_crop_expr},scale={canvas_w}:{top_h}:force_original_aspect_ratio=increase:flags=lanczos,crop={canvas_w}:{top_h},unsharp=5:5:0.45:3:3:0.0[top_cam];"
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
                f"[v_bg_in]scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=increase,"
                f"crop={canvas_w}:{canvas_h},boxblur=15:3,eq=brightness=-0.25[v_bg];"
                f"[v_fg_in]scale={canvas_w}:{fg_h}[v_fg];"
                f"[v_bg][v_fg]overlay=(W-w)/2:(H-h)/2[v_base]"
            )
            filters.append(blur_graph)
            last_v = "v_base"

        else:
            # Centered 9:16 vertical crop with aspect-ratio-safe scale and center crop
            crop_graph = (
                f"[0:v]scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=increase,"
                f"crop={canvas_w}:{canvas_h}:(in_w-{canvas_w})/2:(in_h-{canvas_h})/2[v_base]"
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

        # Audio loudness normalization to high-energy standard (-13 LUFS, -0.5 dBTP) with 1.35x dialogue punch
        audio_filter = "volume=1.35,loudnorm=I=-13:TP=-0.5:LRA=9"

        complex_filter = ";".join(filters)

        cmd = [
            ffmpeg_bin,
            "-y",  # Overwrite output
            "-threads", "2",  # Restrict threads to prevent cloud container OOM SIGKILL
            "-ss", f"{start_sec:.3f}",
            "-t", f"{duration_sec:.3f}",
            "-i", source_path,
            "-filter_complex", complex_filter,
            "-map", f"[{last_v}]",
            "-map", "0:a?",
            "-af", audio_filter,
            # Instagram-optimised H.264 encoding (High profile, CBR, yuv420p, faststart)
            # Instagram re-encodes all uploads but their pipeline preserves quality
            # best when we provide: H.264 High 4.0, yuv420p, 3.5 Mbps CBR, 60fps,
            # mov faststart (progressive download), AAC-LC 192k 48kHz.
            "-c:v", "libx264",
            "-profile:v", "high",
            "-level", "4.0",
            "-threads:v", "2",
            "-x264-params", "threads=2:lookahead_threads=1",
            "-preset", "veryfast",
            "-pix_fmt", "yuv420p",
            "-b:v", "3500k",
            "-maxrate", "3500k",
            "-bufsize", "7000k",
            "-g", str(int(fps)),        # 1 keyframe per second for Instagram seekability
            "-keyint_min", str(int(fps // 2)),
            "-sc_threshold", "0",
            "-r", str(int(fps)),
            "-c:a", "aac",
            "-b:a", "192k",
            "-ar", "48000",
            "-movflags", "+faststart",
            output_path,
        ]

        return cmd
