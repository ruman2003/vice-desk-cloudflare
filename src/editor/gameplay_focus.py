"""
Subject-Aware Gameplay Focus Detector using OpenCV.
Detects the main in-game character, active speaker/dialogue partner (multiple NPCs/heroes),
profile gaze direction (where the character is looking), and foreground motion centroid
within the gameplay area while strictly masking out the streamer's webcam overlay.
"""
import logging
from pathlib import Path
from typing import Optional, Dict, Any, List, Tuple

import cv2
import numpy as np

from src.editor.facecam_detector import _resolve_cascade_cls, _resolve_haar_dir

logger = logging.getLogger("gameplay_focus")


def _load_focus_cascades() -> Tuple[List[Any], Optional[Any]]:
    """Loads frontal and profile Haar cascades for character and gaze detection."""
    cascade_cls = _resolve_cascade_cls()
    if cascade_cls is None:
        return [], None

    haar_dir = _resolve_haar_dir()
    frontal: List[Any] = []
    for name in ("haarcascade_frontalface_default.xml", "haarcascade_frontalface_alt2.xml"):
        xml_path = haar_dir / name
        if xml_path.exists():
            c = cascade_cls(str(xml_path))
            if not c.empty():
                frontal.append(c)

    profile = None
    prof_path = haar_dir / "haarcascade_profileface.xml"
    if prof_path.exists():
        p = cascade_cls(str(prof_path))
        if not p.empty():
            profile = p

    return frontal, profile


def _overlaps_cam_or_hud(
    cx: float,
    cy: float,
    cam_rect: Optional[Dict[str, float]],
) -> bool:
    """Rejects points inside the streamer's facecam overlay or extreme HUD/caption borders."""
    if cy < 0.06 or cy > 0.92:
        return True
    if cam_rect and all(k in cam_rect for k in ("x", "y", "w", "h")):
        pad = 0.03
        x0 = float(cam_rect["x"]) - pad
        y0 = float(cam_rect["y"]) - pad
        x1 = float(cam_rect["x"]) + float(cam_rect["w"]) + pad
        y1 = float(cam_rect["y"]) + float(cam_rect["h"]) + pad
        if x0 <= cx <= x1 and y0 <= cy <= y1:
            return True
    return False


def _detect_frame_character_focus(
    frame: np.ndarray,
    frontal_cascades: List[Any],
    profile_cascade: Optional[Any],
    cam_rect: Optional[Dict[str, float]],
) -> Optional[Tuple[float, float, int]]:
    """
    Finds in-game character face(s) and shifts horizontal target slightly along profile gaze.
    If multiple talking/facing characters appear on frame, bridges their midpoint.
    Returns (focus_cx, focus_cy, face_count) in normalized [0, 1] coords, or None.
    """
    h, w = frame.shape[:2]
    if w <= 0 or h <= 0 or (not frontal_cascades and profile_cascade is None):
        return None

    scale = 1.5 if w <= 960 else 1.0
    work = frame if scale == 1.0 else cv2.resize(frame, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_LINEAR)
    gray = cv2.equalizeHist(cv2.cvtColor(work, cv2.COLOR_BGR2GRAY))
    gw, gh = gray.shape[1], gray.shape[0]

    candidates: List[Tuple[float, float, float, float]] = []  # (cx, cy, gaze_dx, weight)

    def _collect(faces: Any, flipped: bool, gaze_dir: float) -> None:
        for (fx, fy, fw, fh) in faces:
            rx = (gw - (fx + fw)) if flipped else fx
            cx = (rx + fw / 2.0) / gw
            cy = (fy + fh / 2.0) / gh
            nw = fw / gw
            if nw < 0.025 or nw > 0.35:
                continue
            if _overlaps_cam_or_hud(cx, cy, cam_rect):
                continue
            candidates.append((cx, cy, gaze_dir, nw))

    for cas in frontal_cascades:
        _collect(cas.detectMultiScale(gray, 1.12, 4, minSize=(32, 32)), False, 0.0)

    if profile_cascade is not None:
        # Unflipped profile cascade detects faces looking toward the left edge
        _collect(profile_cascade.detectMultiScale(gray, 1.12, 4, minSize=(32, 32)), False, -0.07)
        # Flipped pass detects faces looking toward the right edge
        flipped_gray = cv2.flip(gray, 1)
        _collect(profile_cascade.detectMultiScale(flipped_gray, 1.12, 4, minSize=(32, 32)), True, 0.07)

    if not candidates:
        return None

    # Deduplicate overlapping detections across cascades within 0.06 radius
    merged: List[Tuple[float, float, float, float]] = []
    for cx, cy, gaze, nw in sorted(candidates, key=lambda c: c[3], reverse=True):
        if any(abs(cx - mx) < 0.06 and abs(cy - my) < 0.08 for mx, my, _, _ in merged):
            continue
        merged.append((cx, cy, gaze, nw))

    if len(merged) >= 2:
        # Dialogue / two-character interaction: center between primary speakers so both stay framed
        top_two = merged[:2]
        mid_cx = (top_two[0][0] + top_two[1][0]) / 2.0
        mid_cy = (top_two[0][1] + top_two[1][1]) / 2.0
        return (mid_cx, mid_cy, len(merged))

    cx, cy, gaze, _ = merged[0]
    shifted_cx = max(0.15, min(0.85, cx + gaze))
    return (shifted_cx, cy, 1)


def _compute_motion_centroid(
    prev_gray: np.ndarray,
    curr_gray: np.ndarray,
    cam_rect: Optional[Dict[str, float]],
) -> Optional[Tuple[float, float]]:
    """Computes normalized active-motion centroid outside cam_rect and HUD edges."""
    diff = cv2.absdiff(prev_gray, curr_gray).astype(np.float32)
    h, w = diff.shape
    mask = np.ones((h, w), dtype=np.float32)

    # Mask top/bottom HUD & ticker strips
    mask[: max(1, int(h * 0.08)), :] = 0.0
    mask[min(h, int(h * 0.90)) :, :] = 0.0

    # Mask streamer facecam rectangle
    if cam_rect and all(k in cam_rect for k in ("x", "y", "w", "h")):
        pad = 0.03
        x0 = max(0, int((float(cam_rect["x"]) - pad) * w))
        y0 = max(0, int((float(cam_rect["y"]) - pad) * h))
        x1 = min(w, int((float(cam_rect["x"]) + float(cam_rect["w"]) + pad) * w))
        y1 = min(h, int((float(cam_rect["y"]) + float(cam_rect["h"]) + pad) * h))
        if x1 > x0 and y1 > y0:
            mask[y0:y1, x0:x1] = 0.0

    diff *= mask
    _, thresh = cv2.threshold(diff, 18.0, 255.0, cv2.THRESH_TOZERO)
    total = float(thresh.sum())
    if total < 5000.0:
        return None

    ys, xs = np.mgrid[0:h, 0:w]
    cx = float((xs * thresh).sum() / total) / w
    cy = float((ys * thresh).sum() / total) / h
    return (max(0.20, min(0.80, cx)), max(0.20, min(0.78, cy)))


def detect_gameplay_focus(
    video_path: str,
    start_ms: Optional[int] = None,
    end_ms: Optional[int] = None,
    cam_rect: Optional[Dict[str, float]] = None,
    bottom_aspect_ratio: float = 1080.0 / 1344.0,
) -> Dict[str, Any]:
    """
    Analyzes gameplay frames across [start_ms, end_ms] to locate the main character,
    dialogue partners, gaze direction, and foreground action.
    Returns an aspect-matched normalized crop rect {"x", "y", "w", "h", "cx", "cy", "focus_source"}.
    """
    default_src_ar = 16.0 / 9.0
    fallback_gh = 0.94
    fallback_gw = min(0.72, fallback_gh * (bottom_aspect_ratio / default_src_ar))
    fallback_rect: Dict[str, Any] = {
        "x": round(0.50 - fallback_gw / 2.0, 4),
        "y": round(max(0.0, min(1.0 - fallback_gh, 0.54 - fallback_gh / 2.0)), 4),
        "w": round(fallback_gw, 4),
        "h": round(fallback_gh, 4),
        "cx": 0.50,
        "cy": 0.54,
        "focus_source": "third_person_prior",
    }

    path = Path(video_path)
    if not path.exists():
        return fallback_rect

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return fallback_rect

    face_hits: List[Tuple[float, float, int]] = []
    motion_hits: List[Tuple[float, float]] = []
    w = 1920
    h = 1080

    try:
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1920)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1080)
        if total_frames <= 0 or w <= 0 or h <= 0:
            return fallback_rect

        start_frame = 0
        end_frame = total_frames - 1
        if start_ms is not None and end_ms is not None and end_ms > start_ms:
            sf = max(0, int((start_ms / 1000.0) * fps))
            ef = min(total_frames - 1, int((end_ms / 1000.0) * fps))
            if ef > sf:
                start_frame, end_frame = sf, ef

        span = max(1, end_frame - start_frame)
        ratios = (0.08, 0.18, 0.28, 0.38, 0.48, 0.58, 0.68, 0.78, 0.88)
        indices = sorted({start_frame + int(span * r) for r in ratios})

        frontal_cascades, profile_cascade = _load_focus_cascades()
        prev_small: Optional[np.ndarray] = None

        for fi in indices:
            cap.set(cv2.CAP_PROP_POS_FRAMES, fi)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue

            f_res = _detect_frame_character_focus(frame, frontal_cascades, profile_cascade, cam_rect)
            if f_res is not None:
                face_hits.append(f_res)

            small_gray = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (320, 180))
            if prev_small is not None:
                mot = _compute_motion_centroid(prev_small, small_gray, cam_rect)
                if mot is not None:
                    motion_hits.append(mot)
            prev_small = small_gray
    finally:
        cap.release()

    src_ar = (w / float(h)) if h > 0 else default_src_ar
    has_character_faces = len(face_hits) >= 2
    has_dialogue = any(hit[2] >= 2 for hit in face_hits)

    if has_character_faces:
        fcx = float(np.median([x[0] for x in face_hits]))
        fcy = float(np.median([x[1] for x in face_hits]))
        if motion_hits:
            mcx = float(np.median([m[0] for m in motion_hits]))
            mcy = float(np.median([m[1] for m in motion_hits]))
            focus_cx = 0.72 * fcx + 0.28 * mcx
            focus_cy = 0.72 * fcy + 0.28 * mcy
        else:
            focus_cx, focus_cy = fcx, fcy
        focus_source = "character_dialogue_gaze" if has_dialogue else "character_face_gaze"
        box_h = 0.86 if has_dialogue else 0.90
    elif motion_hits:
        mcx = float(np.median([m[0] for m in motion_hits]))
        mcy = float(np.median([m[1] for m in motion_hits]))
        # Anchor GTA third-person subject lower-center while following real action focus
        focus_cx = 0.65 * mcx + 0.35 * 0.50
        focus_cy = 0.65 * mcy + 0.35 * 0.54
        focus_source = "motion_action_subject"
        box_h = 0.94
    else:
        return fallback_rect

    box_w = min(0.72, max(0.32, box_h * (bottom_aspect_ratio / src_ar)))
    bx = max(0.0, min(1.0 - box_w, focus_cx - box_w / 2.0))
    by = max(0.0, min(1.0 - box_h, focus_cy - box_h / 2.0))

    rect: Dict[str, Any] = {
        "x": round(bx, 4),
        "y": round(by, 4),
        "w": round(box_w, 4),
        "h": round(box_h, 4),
        "cx": round(focus_cx, 3),
        "cy": round(focus_cy, 3),
        "focus_source": focus_source,
    }
    logger.info(
        "[GAMEPLAY_FOCUS] Focus (%s) cx=%.2f cy=%.2f -> crop (x=%.3f, y=%.3f, w=%.3f, h=%.3f)",
        focus_source, focus_cx, focus_cy, rect["x"], rect["y"], rect["w"], rect["h"],
    )
    return rect
