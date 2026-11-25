"""
Dynamic Gamer Facecam Detector using OpenCV.
Scans multiple frames across the clipped stream interval, rejects center-screen
in-game NPCs, clusters stable peripheral webcam face detections, and computes
an exact aspect-matched normalized crop rectangle for the top 30% Reel panel.
"""
import logging
from pathlib import Path
from typing import Optional, Dict, Any, List, Tuple

import cv2
import numpy as np

logger = logging.getLogger("facecam_detector")

_CASCADE_NAMES = (
    "haarcascade_frontalface_default.xml",
    "haarcascade_frontalface_alt2.xml",
    "haarcascade_profileface.xml",
)


def _resolve_cascade_cls():
    cls = getattr(cv2, "CascadeClassifier", None)
    if cls is None and hasattr(cv2, "objdetect"):
        cls = getattr(cv2.objdetect, "CascadeClassifier", None)
    return cls


def _resolve_haar_dir() -> Path:
    data_mod = getattr(cv2, "data", None)
    haar_path = getattr(data_mod, "haarcascades", None) if data_mod is not None else None
    if haar_path:
        return Path(haar_path)
    return Path(cv2.__file__).resolve().parent / "data"


def _load_cascades() -> List[Any]:
    cascade_cls = _resolve_cascade_cls()
    if cascade_cls is None:
        logger.warning("[FACECAM] OpenCV CascadeClassifier unavailable in cv2=%s", getattr(cv2, "__version__", "unknown"))
        return []
    haar_dir = _resolve_haar_dir()
    cascades = []
    for name in _CASCADE_NAMES:
        xml_path = haar_dir / name
        if not xml_path.exists():
            continue
        c = cascade_cls(str(xml_path))
        if not c.empty():
            cascades.append(c)
    return cascades


def detect_facecam_region(
    video_path: str,
    start_ms: Optional[int] = None,
    end_ms: Optional[int] = None,
    top_aspect_ratio: float = 1080.0 / 576.0,
) -> Optional[Dict[str, float]]:
    """
    Recognizes where the gamer's facecam sits inside a 16:9 stream clip.
    Returns normalized crop rect {"x", "y", "w", "h", "cx", "cy", "frames"}
    in [0.0, 1.0], or None if no stable peripheral gamer face is found.
    """
    path = Path(video_path)
    if not path.exists():
        return None

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return None

    try:
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        if total_frames <= 0 or w <= 0 or h <= 0:
            return None

        start_frame = 0
        end_frame = total_frames - 1
        if start_ms is not None and end_ms is not None and end_ms > start_ms:
            sf = max(0, int((start_ms / 1000.0) * fps))
            ef = min(total_frames - 1, int((end_ms / 1000.0) * fps))
            if ef > sf:
                start_frame, end_frame = sf, ef

        span = max(1, end_frame - start_frame)
        ratios = (0.05, 0.14, 0.24, 0.34, 0.44, 0.54, 0.64, 0.74, 0.84, 0.93)
        indices = sorted({start_frame + int(span * r) for r in ratios})

        # Peripheral search strips cover OBS webcams (left, right, top corners, bottom cutouts)
        # while avoiding redundant full-frame center searches on 1080p feeds.
        rois: List[Tuple[float, float, float, float]] = [
            (0.00, 0.00, 0.34, 0.82),
            (0.66, 0.00, 1.00, 0.82),
            (0.00, 0.60, 0.45, 0.92),
            (0.55, 0.60, 1.00, 0.92),
        ]

        cascades = _load_cascades()
        if not cascades:
            return None

        hits: List[Tuple[int, float, float, float, float]] = []
        scale = 3.0 if w <= 720 else (2.0 if w <= 1280 else 1.0)

        for fidx, fi in enumerate(indices):
            cap.set(cv2.CAP_PROP_POS_FRAMES, fi)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue

            for x0f, y0f, x1f, y1f in rois:
                rx0, ry0 = int(w * x0f), int(h * y0f)
                rx1, ry1 = int(w * x1f), int(h * y1f)
                if rx1 - rx0 < 16 or ry1 - ry0 < 16:
                    continue
                crop = frame[ry0:ry1, rx0:rx1]
                if scale > 1.0:
                    crop = cv2.resize(
                        crop,
                        (int(crop.shape[1] * scale), int(crop.shape[0] * scale)),
                        interpolation=cv2.INTER_CUBIC,
                    )
                gray = cv2.equalizeHist(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY))
                for cas in cascades:
                    faces = cas.detectMultiScale(gray, 1.08, 4, minSize=(36, 36))
                    for (fx, fy, fw, fh) in faces:
                        cx = (rx0 + (fx + fw / 2.0) / scale) / w
                        cy = (ry0 + (fy + fh / 2.0) / scale) / h
                        nw = (fw / scale) / w
                        nh = (fh / scale) / h
                        # Reject center-screen NPCs and tiny false HUD icons
                        if (0.28 < cx < 0.72 and 0.24 < cy < 0.70) or nw < 0.025 or nw > 0.32:
                            continue
                        hits.append((fidx, cx, cy, nw, nh))
    finally:
        cap.release()

    if not hits:
        return None

    # Spatial clustering so a fixed OBS webcam beats moving in-game NPC silhouettes
    clusters: List[List[Tuple[int, float, float, float, float]]] = []
    for item in hits:
        _, cx, cy, _, _ = item
        placed = False
        for cl in clusters:
            mcx = sum(x[1] for x in cl) / len(cl)
            mcy = sum(x[2] for x in cl) / len(cl)
            if abs(cx - mcx) < 0.055 and abs(cy - mcy) < 0.065:
                cl.append(item)
                placed = True
                break
        if not placed:
            clusters.append([item])

    best = max(clusters, key=lambda cl: (len({x[0] for x in cl}), len(cl)))
    distinct_frames = len({x[0] for x in best})
    if distinct_frames < 4:
        return None

    mcx = float(np.median([x[1] for x in best]))
    mcy = float(np.median([x[2] for x in best]))
    mnw = float(np.median([x[3] for x in best]))
    mnh = float(np.median([x[4] for x in best]))

    # Reject jittery / drifting game-scene detections or faces deep inside gameplay viewport
    std_cx = float(np.std([x[1] for x in best]))
    std_cy = float(np.std([x[2] for x in best]))
    if std_cx > 0.045 or std_cy > 0.055:
        logger.debug("[FACECAM] Rejecting unstable cluster std=(%.3f, %.3f)", std_cx, std_cy)
        return None
    if mnw < 0.032 or (0.24 < mcx < 0.76 and 0.16 < mcy < 0.78):
        logger.debug("[FACECAM] Rejecting non-peripheral or tiny face cx=%.2f cy=%.2f nw=%.3f", mcx, mcy, mnw)
        return None

    # Compute aspect-ratio-matched crop box (~1.70:1 top slot inside 16:9 source -> norm_w/norm_h ≈ 0.958)
    src_ar = w / float(h) if h else (16.0 / 9.0)
    norm_ratio = max(0.75, min(1.25, top_aspect_ratio / src_ar))

    if mnw < 0.08 and (mcx < 0.18 or mcx > 0.82):
        # Corner OBS picture-in-picture box: keep tight around edge distance to avoid gameplay bleed
        edge_dist = mcx if mcx < 0.5 else (1.0 - mcx)
        box_w = max(0.19, min(0.32, max(edge_dist * 2.15, mnw * 3.8)))
    else:
        # Larger overlay or dual-host reaction cutout
        box_w = max(0.22, min(0.42, mnw * 4.1))

    box_h = box_w / norm_ratio
    if box_h > 0.48:
        box_h = 0.48
        box_w = box_h * norm_ratio

    bx = mcx - box_w * 0.5
    if bx < 0.05:
        bx = 0.0
    if bx + box_w > 0.95:
        bx = 1.0 - box_w
    bx = max(0.0, min(1.0 - box_w, bx))

    # Keep top-of-head & shoulders centered cleanly inside top 30% slot
    by = (mcy - mnh * 0.05) - box_h * 0.44
    if by < 0.04:
        by = 0.0
    if by + box_h > 0.92 and mcy < 0.78:
        # Pull slightly clear of bottom caption/ticker bars when streamer sits above ticker
        by = max(0.0, 0.92 - box_h)
    by = max(0.0, min(1.0 - box_h, by))

    rect: Dict[str, Any] = {
        "x": round(bx, 4),
        "y": round(by, 4),
        "w": round(box_w, 4),
        "h": round(box_h, 4),
        "cx": round(mcx, 3),
        "cy": round(mcy, 3),
        "frames": distinct_frames,
    }
    logger.info(
        "[FACECAM] Detected gamer facecam across %d/%d frames at cx=%.2f cy=%.2f -> crop (x=%.3f, y=%.3f, w=%.3f, h=%.3f)",
        distinct_frames, len(indices), mcx, mcy, rect["x"], rect["y"], rect["w"], rect["h"],
    )
    return rect
