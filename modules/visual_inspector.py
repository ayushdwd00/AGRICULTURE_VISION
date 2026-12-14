"""
modules/visual_inspector.py
===========================
Deterministic, OpenCV/NumPy-based visual plant inspection module.

Provides genuine pixel- and contour-level visual observations for any uploaded
plant photograph (leaves, fruits, vegetables, stems, roots, flowers, seeds, or
whole plants) without inventing disease classifications or fake percentages.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw

__all__ = [
    "inspect_plant_image",
    "annotate_visual_observations",
]


def _compute_foreground_mask(hsv: np.ndarray) -> np.ndarray:
    """
    Separate the plant/produce specimen from plain uniform backgrounds
    (white lab sheets, neutral grey shadows, or deep black studio backdrops).
    """
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    is_black_bg = (v < 24) & (s < 45)
    is_neutral_gray_bg = (s < 24) & ((v > 165) | (v < 95))
    fg = ~(is_black_bg | is_neutral_gray_bg)

    # If the foreground mask is tiny (e.g., pale root/cauliflower on light surface),
    # fall back to the central 80% region so we still inspect the specimen.
    if float(np.mean(fg)) < 0.08:
        mask = np.zeros(hsv.shape[:2], dtype=bool)
        rh, rw = hsv.shape[:2]
        mask[int(rh * 0.1) : int(rh * 0.9), int(rw * 0.1) : int(rw * 0.9)] = True
        return mask
    return fg


def inspect_plant_image(image: Image.Image) -> Dict[str, Any]:
    """
    Analyze directly observable visual traits in a plant/crop photograph.

    Returns pixel-grounded visual signals, detected dark/discolored regions,
    heuristic plant/part visual cues, plain-language observations, and a
    qualitative visual severity hint (only when visible damage cues exist).
    """
    rgb_full = image.convert("RGB")
    orig_w, orig_h = rgb_full.size

    # Work at <= 512px max dimension for consistent, fast CPU inspection
    scale = min(1.0, 512.0 / max(orig_w, orig_h))
    work_w = max(1, int(round(orig_w * scale)))
    work_h = max(1, int(round(orig_h * scale)))
    rgb_img = rgb_full.resize((work_w, work_h), Image.Resampling.LANCZOS)
    rgb = np.asarray(rgb_img)

    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)

    h = hsv[:, :, 0]
    s = hsv[:, :, 1]
    v = hsv[:, :, 2]

    fg_mask = _compute_foreground_mask(hsv)
    fg_count = max(1, int(np.sum(fg_mask)))

    # Quality metrics
    mean_brightness = float(np.mean(gray))
    laplacian_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    quality_issues: List[str] = []
    if min(orig_w, orig_h) < 96:
        quality_issues.append("The image resolution is low, so fine surface details may be unclear.")
    if mean_brightness < 35:
        quality_issues.append("The photo is quite dark; brighter, even lighting helps show symptoms clearly.")
    elif mean_brightness > 235:
        quality_issues.append("The photo is overexposed; softer indirect lighting helps preserve surface contrast.")
    if laplacian_var < 8.0:
        quality_issues.append("The photo appears soft or slightly blurred; hold steady and tap to focus.")

    # Plant color signals inside specimen foreground
    green_mask = fg_mask & (h >= 32) & (h <= 92) & (s >= 30) & (v >= 28)
    yellow_mask = fg_mask & (h >= 18) & (h < 32) & (s >= 42) & (v >= 65)
    ripe_red_orange_mask = fg_mask & ((h <= 14) | (h >= 165)) & (s >= 75) & (v >= 95)
    pale_mask = fg_mask & (s < 35) & (v >= 185)

    # Dark / brown / necrotic-looking lesions:
    # Exclude deep healthy green foliage and bluish/neutral shadows (H 93..157);
    # combine brownish lesion tones, dark non-green/non-blue spots, and sharp local darkness peaks.
    kernel_bh = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (21, 21))
    blackhat = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, kernel_bh)
    is_healthy_dark_green = (h >= 32) & (h <= 92) & (s >= 30) & (v >= 24)
    is_blue_shadow = (h > 92) & (h < 158)
    local_dark_peak = (blackhat >= 38) & (v < 90) & ~is_healthy_dark_green & ~is_blue_shadow
    brown_dark_hue = (
        ((h <= 23) | (h >= 162))
        & (s >= 34)
        & (v >= 16)
        & (v <= 102)
    )
    very_dark_tissue = (v >= 8) & (v <= 38) & (s >= 25) & ~is_healthy_dark_green & ~is_blue_shadow
    dark_lesion_raw = fg_mask & (brown_dark_hue | very_dark_tissue | local_dark_peak)

    # Clean noise speckles from lesion and yellowing masks
    kernel_small = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    lesion_u8 = cv2.morphologyEx(dark_lesion_raw.astype(np.uint8) * 255, cv2.MORPH_OPEN, kernel_small)
    lesion_u8 = cv2.morphologyEx(lesion_u8, cv2.MORPH_CLOSE, kernel_small)
    yellow_u8 = cv2.morphologyEx(yellow_mask.astype(np.uint8) * 255, cv2.MORPH_OPEN, kernel_small)

    green_ratio = float(np.sum(green_mask)) / fg_count
    yellow_ratio = float(np.sum(yellow_u8 > 0)) / fg_count
    dark_lesion_ratio = float(np.sum(lesion_u8 > 0)) / fg_count
    pale_ratio = float(np.sum(pale_mask)) / fg_count
    fruit_tone_ratio = float(np.sum(ripe_red_orange_mask)) / fg_count

    # Extract significant affected regions for localization and annotation
    img_area = float(work_w * work_h)
    min_region_area = max(48.0, img_area * 0.0025)
    max_region_area = img_area * 0.48

    regions: List[Dict[str, Any]] = []
    contours_lesion, _ = cv2.findContours(lesion_u8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for cnt in contours_lesion:
        area = cv2.contourArea(cnt)
        if min_region_area <= area <= max_region_area:
            x, y, w, h_box = cv2.boundingRect(cnt)
            regions.append({
                "kind": "dark_lesion",
                "label": "Dark / necrotic-looking area",
                "bbox_norm": (x / work_w, y / work_h, w / work_w, h_box / work_h),
                "area_ratio": float(area / fg_count),
            })

    contours_yellow, _ = cv2.findContours(yellow_u8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for cnt in contours_yellow:
        area = cv2.contourArea(cnt)
        if max(min_region_area * 2.0, img_area * 0.004) <= area <= max_region_area:
            x, y, w, h_box = cv2.boundingRect(cnt)
            regions.append({
                "kind": "yellowing",
                "label": "Yellowing / discolored zone",
                "bbox_norm": (x / work_w, y / work_h, w / work_w, h_box / work_h),
                "area_ratio": float(area / fg_count),
            })

    # Keep the largest regions up to 6 so annotations stay clean and readable
    regions.sort(key=lambda r: r["area_ratio"], reverse=True)
    regions = regions[:6]

    lesion_regions = [r for r in regions if r["kind"] == "dark_lesion"]
    yellow_regions = [r for r in regions if r["kind"] == "yellowing"]

    # Check if image looks like plant/organic material
    plant_color_coverage = green_ratio + yellow_ratio + fruit_tone_ratio + dark_lesion_ratio
    max_sat = float(np.percentile(s, 95)) / 255.0
    likely_plant_photo = (
        min(orig_w, orig_h) >= 64
        and (plant_color_coverage >= 0.12 or (max_sat >= 0.12 and laplacian_var >= 8.0))
    )

    # Heuristic visual plant-part clue (strictly preliminary, never a classifier)
    if fruit_tone_ratio >= 0.22 and green_ratio >= 0.12:
        visual_part_clue = "Both fruit/produce and foliage appear visible"
    elif fruit_tone_ratio >= 0.25 and green_ratio < 0.12:
        visual_part_clue = "Fruit or colorful produce appears dominant"
    elif green_ratio >= 0.30:
        visual_part_clue = "Green foliage appears dominant"
    else:
        visual_part_clue = "Mixed or non-foliar plant tissue"

    # Build plain-language visual observations strictly from measured signals
    observations: List[str] = []
    if not likely_plant_photo:
        observations.append(
            "Plant material is difficult to distinguish clearly in this image (low color contrast or very small resolution)."
        )
    else:
        if lesion_regions:
            if len(lesion_regions) == 1 and lesion_regions[0]["area_ratio"] >= 0.08:
                observations.append(
                    "A prominent dark or brownish lesion-like patch is visible on the plant surface."
                )
            elif len(lesion_regions) >= 3:
                observations.append(
                    f"Multiple dark or brownish spots/lesion-like marks are visible ({len(lesion_regions)} distinct areas highlighted)."
                )
            else:
                observations.append(
                    "Localized dark or brownish surface marks are visible on the specimen."
                )
        elif dark_lesion_ratio >= 0.06:
            observations.append(
                "Darkened or brownish surface discoloration is present across parts of the specimen."
            )

        if yellow_ratio >= 0.08 or yellow_regions:
            observations.append(
                "Yellowing or chlorotic discoloration is visible on portions of the plant tissue."
            )

        if pale_ratio >= 0.10 and green_ratio >= 0.15:
            observations.append(
                "Pale or whitish/bleached-looking patches are visible alongside greener tissue."
            )

        if not observations:
            if green_ratio >= 0.35:
                observations.append(
                    "Visible foliage appears mostly green and uniform."
                )
            elif fruit_tone_ratio >= 0.30:
                observations.append(
                    "Visible produce surface shows mostly uniform coloration."
                )
            else:
                observations.append(
                    "No distinct surface marks or discoloration patterns were detected in the uploaded image."
                )

    # Qualitative visual severity hint (only when actual abnormality cues are found)
    abnormality_score = dark_lesion_ratio * 1.4 + yellow_ratio * 0.8 + pale_ratio * 0.5
    if not (lesion_regions or yellow_regions or dark_lesion_ratio >= 0.06 or yellow_ratio >= 0.08 or pale_ratio >= 0.10):
        visual_severity = None
        severity_reason = None
    elif dark_lesion_ratio >= 0.18 or abnormality_score >= 0.32 or (len(lesion_regions) >= 4 and dark_lesion_ratio >= 0.10):
        visual_severity = "High"
        severity_reason = "Extensive dark lesion-like patches or widespread discoloration observed in the uploaded image."
    elif dark_lesion_ratio >= 0.08 or yellow_ratio >= 0.14 or (len(lesion_regions) >= 3 and dark_lesion_ratio >= 0.05):
        visual_severity = "Moderate"
        severity_reason = "Noticeable localized dark marks or yellowing observed across multiple areas of the specimen."
    else:
        visual_severity = "Low"
        severity_reason = "Minor localized surface marks or light discoloration observed."

    return {
        "image_quality": {
            "width": orig_w,
            "height": orig_h,
            "brightness": round(mean_brightness, 1),
            "sharpness": round(laplacian_var, 1),
            "issues": quality_issues,
            "is_suitable": not quality_issues,
        },
        "likely_plant_photo": likely_plant_photo,
        "visual_part_clue": visual_part_clue,
        "signals": {
            "green_foliage": round(green_ratio, 3),
            "yellowing": round(yellow_ratio, 3),
            "dark_lesions": round(dark_lesion_ratio, 3),
            "pale_patches": round(pale_ratio, 3),
            "fruit_tones": round(fruit_tone_ratio, 3),
        },
        "regions": regions,
        "lesion_region_count": len(lesion_regions),
        "yellow_region_count": len(yellow_regions),
        "observations": observations,
        "visual_severity": visual_severity,
        "severity_reason": severity_reason,
    }


def annotate_visual_observations(
    image: Image.Image,
    inspection: Dict[str, Any],
    max_dim: int = 720,
) -> Optional[Image.Image]:
    """
    Draw clean bounding highlights around detected dark-lesion or yellowing regions.
    Returns ``None`` when no distinct affected regions were detected.
    """
    regions = inspection.get("regions") or []
    if not regions:
        return None

    base = image.convert("RGB").copy()
    if max(base.size) > max_dim:
        ratio = max_dim / max(base.size)
        base = base.resize(
            (max(1, int(base.width * ratio)), max(1, int(base.height * ratio))),
            Image.Resampling.LANCZOS,
        )

    w, h = base.size
    draw = ImageDraw.Draw(base)
    stroke = max(2, min(4, int(min(w, h) / 140)))

    for idx, region in enumerate(regions, start=1):
        nx, ny, nw, nh = region["bbox_norm"]
        x1 = max(0, int(nx * w))
        y1 = max(0, int(ny * h))
        x2 = min(w - 1, int((nx + nw) * w))
        y2 = min(h - 1, int((ny + nh) * h))
        if x2 <= x1 + 4 or y2 <= y1 + 4:
            continue

        is_lesion = region.get("kind") == "dark_lesion"
        color = (204, 41, 54) if is_lesion else (217, 119, 6)
        tag = f"#{idx} {'Dark mark' if is_lesion else 'Yellowing'}"

        draw.rectangle([x1, y1, x2, y2], outline=color, width=stroke)
        tag_y = max(0, y1 - 18)
        draw.rectangle([x1, tag_y, min(w - 1, x1 + len(tag) * 7 + 8), tag_y + 18], fill=color)
        draw.text((x1 + 4, tag_y + 3), tag, fill=(255, 255, 255))

    return base
