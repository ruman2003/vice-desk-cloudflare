"""
FFmpeg Rendering Engine.
Executes media composition jobs, monitors rendering progress,
enforces timeouts, and validates the output file.
"""
import copy
import logging
import subprocess
import threading
from pathlib import Path
from typing import Dict, Any, Optional, List
from src.config import settings
from src.core.contracts import EditPlan
from src.editor.filtergraph import FiltergraphGenerator
from src.ingest.probe import MediaProbe, MediaProbeError

logger = logging.getLogger("renderer")


class RenderError(Exception):
    pass


# Global rendering semaphore: allows exactly 1 FFmpeg render process across all threads
# Prevents cloud container Out-Of-Memory (OOM) SIGKILL (exit code -9)
_RENDER_GLOBAL_SEMAPHORE = threading.Semaphore(1)


class VideoRenderer:
    def __init__(self, probe: Optional[MediaProbe] = None, ffmpeg_bin: Optional[str] = None):
        self.probe = probe or MediaProbe()
        self.ffmpeg_bin = ffmpeg_bin or settings.ffmpeg_binary

    @staticmethod
    def _strip_side_data_into_temp(source_path: str, start_sec: float, duration_sec: float, temp_path: Path, ffmpeg_bin: str) -> bool:
        """
        Pre-remuxes/sanitizes corrupt Opus/HDR mastering-display side-data packets into clean SDR yuv420p
        when primary render hits FFmpeg exit code 187.
        """
        cmd = [
            ffmpeg_bin,
            "-y",
            "-threads", "2",
            "-fflags", "+discardcorrupt+genpts",
            "-err_detect", "ignore_err",
            "-ss", f"{start_sec:.3f}",
            "-t", f"{duration_sec:.3f}",
            "-i", source_path,
            "-vf", "format=yuv420p",
            "-af", "aresample=async=1:first_pts=0",
            "-map_metadata", "-1",
            "-dn", "-sn",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            str(temp_path),
        ]
        try:
            with _RENDER_GLOBAL_SEMAPHORE:
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
            return res.returncode == 0 and temp_path.exists() and temp_path.stat().st_size > 10_000
        except Exception:
            return False

    def render_clip(
        self,
        source_path: str,
        output_path: str,
        edit_plan: EditPlan,
        subtitle_filters: Optional[List[str]] = None,
        ass_subtitle_path: Optional[str] = None,
        timeout_sec: int = 360,
    ) -> Dict[str, Any]:
        """
        Executes FFmpeg rendering of the specified EditPlan with automatic recovery
        for corrupt Opus/HDR side-data streams before failing.
        Returns rendered media metadata including sha256.
        """
        out_file = Path(output_path)
        out_file.parent.mkdir(parents=True, exist_ok=True)

        cmd = FiltergraphGenerator.build_render_command(
            source_path=source_path,
            output_path=str(out_file.resolve()),
            edit_plan=edit_plan,
            ffmpeg_bin=self.ffmpeg_bin,
            subtitle_filters=subtitle_filters,
            ass_subtitle_path=ass_subtitle_path,
        )

        last_err: Optional[str] = None
        render_ok = False
        try:
            with _RENDER_GLOBAL_SEMAPHORE:
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_sec)
            if res.returncode == 0 and out_file.exists() and out_file.stat().st_size > 0:
                render_ok = True
            else:
                last_err = f"FFmpeg failed with exit code {res.returncode}: {res.stderr}"
        except subprocess.TimeoutExpired:
            raise RenderError(f"Rendering timed out after {timeout_sec} seconds")
        except Exception as e:
            last_err = f"Rendering execution failed: {e}"

        # Fail-proof recovery path: sanitize corrupt packets/HDR side-data or fall back cleanly to blur_fill
        if not render_ok:
            logger.warning("[RENDERER] Primary render failed (%s); running HDR/corrupt-packet recovery.", (last_err or "")[-220:])
            clean_temp = out_file.with_name(f"_clean_{out_file.stem}.mp4")
            try:
                seg = edit_plan.segments[0]
                s_sec = seg.source_start_ms / 1000.0
                d_sec = max(5.0, (seg.source_end_ms - seg.source_start_ms) / 1000.0)
                sanitized_src = source_path
                plan_to_run = edit_plan

                if self._strip_side_data_into_temp(source_path, s_sec, d_sec, clean_temp, self.ffmpeg_bin):
                    sanitized_src = str(clean_temp)
                    plan_to_run = copy.deepcopy(edit_plan)
                    plan_to_run.segments[0].source_start_ms = 0
                    plan_to_run.segments[0].source_end_ms = int(d_sec * 1000)

                retry_cmd = FiltergraphGenerator.build_render_command(
                    source_path=sanitized_src,
                    output_path=str(out_file.resolve()),
                    edit_plan=plan_to_run,
                    ffmpeg_bin=self.ffmpeg_bin,
                    subtitle_filters=subtitle_filters,
                    ass_subtitle_path=ass_subtitle_path,
                    sanitize_mode=True,
                )
                with _RENDER_GLOBAL_SEMAPHORE:
                    res2 = subprocess.run(retry_cmd, capture_output=True, text=True, timeout=timeout_sec)
                if res2.returncode == 0 and out_file.exists() and out_file.stat().st_size > 0:
                    render_ok = True
                else:
                    last_err = f"FFmpeg recovery failed with exit code {res2.returncode}: {res2.stderr}"
                    # Final blur_fill structural recovery if split expression failed
                    blur_plan = copy.deepcopy(plan_to_run)
                    for op in blur_plan.operations:
                        if op.type == "crop":
                            op.parameters = {"mode": "blur_fill"}
                    blur_cmd = FiltergraphGenerator.build_render_command(
                        source_path=sanitized_src,
                        output_path=str(out_file.resolve()),
                        edit_plan=blur_plan,
                        ffmpeg_bin=self.ffmpeg_bin,
                        subtitle_filters=subtitle_filters,
                        ass_subtitle_path=ass_subtitle_path,
                        sanitize_mode=True,
                    )
                    with _RENDER_GLOBAL_SEMAPHORE:
                        res3 = subprocess.run(blur_cmd, capture_output=True, text=True, timeout=timeout_sec)
                    if res3.returncode == 0 and out_file.exists() and out_file.stat().st_size > 0:
                        render_ok = True
            except subprocess.TimeoutExpired:
                out_file.unlink(missing_ok=True)
                raise RenderError(f"Rendering timed out after {timeout_sec} seconds during recovery")
            finally:
                clean_temp.unlink(missing_ok=True)

        if not render_ok or not out_file.exists() or out_file.stat().st_size == 0:
            out_file.unlink(missing_ok=True)
            raise RenderError(last_err or "Render output file was not created or is empty")

        # Probe output media to verify dimensions, duration, and codecs
        probe_meta = self.probe.probe(str(out_file))
        sha256 = self.probe.compute_sha256(str(out_file))

        return {
            "output_path": str(out_file.resolve()),
            "sha256": sha256,
            "width": probe_meta["width"],
            "height": probe_meta["height"],
            "fps": probe_meta["fps"],
            "duration_ms": probe_meta["duration_ms"],
            "size_bytes": probe_meta["size_bytes"],
            "video_codec": probe_meta["video_codec"],
            "audio_codec": probe_meta["audio_codec"],
            "has_audio": probe_meta["has_audio"],
        }
