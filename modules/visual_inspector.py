"""
modules/visual_inspector.py
===========================
Deterministic, OpenCV/NumPy-based visual plant inspection module.

Performs border-aware background exclusion and connected plant-region
segmentation before detecting dark spots, brown/necrotic-looking patches, or
yellowing strictly inside the plant specimen. Never invents disease diagnoses,
crop names, or fake area percentages.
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


def _segment_plant_region(
    rgb: np.ndarray, hsv: np.ndarray, gray: np.ndarray
) -> Tuple[np.ndarray, bool]:
    """
    Segment the main plant / produce region while excluding bright sky,
    cream/tan walls, studio backdrops, soil borders, and specular highlights.

    Returns ``(plant_mask, segmentation_reliable)``.
    """
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    rh, rw = rgb.shape[:2]
    img_area = float(rh * rw)

    # 1. Explicit non-plant background exclusions
    is_black_bg = (v < 22) & (s < 50)
    is_bright_neutral_bg = ((v >= 205) & (s <= 60)) | ((s <= 26) & (v >= 140))
    is_blue_sky_bg = (h >= 93) & (h <= 156) & (s >= 18)
    # Warm low-saturation cream/tan/beige walls, tables, or dry soil
    is_warm_dull_bg = (s <= 52) & (v >= 145) & ~((h >= 33) & (h <= 92))
    explicit_bg = is_black_bg | is_bright_neutral_bg | is_blue_sky_bg | is_warm_dull_bg

    # 2. Border-connected color similarity & cast-shadow exclusion in LAB space
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    border_mask = np.zeros((rh, rw), dtype=bool)
    pad = max(2, min(6, int(min(rh, rw) * 0.02)))
    border_mask[:pad, :] = True
    border_mask[-pad:, :] = True
    border_mask[:, :pad] = True
    border_mask[:, -pad:] = True

    is_green_foliage = (h >= 32) & (h <= 92) & (s >= 38) & (v >= 28)
    is_saturated_plant = is_green_foliage | (((h <= 14) | (h >= 165)) & (s >= 80) & (v >= 85))
    is_table_shadow = (
        ((s <= 48) & (v <= 85) & ~is_green_foliage)
        | ((h > 92) & (h < 168) & (v <= 95))
    ) & ~is_saturated_plant
    border_bg_samples = lab[border_mask & ~is_green_foliage]

    border_similar = np.zeros((rh, rw), dtype=bool)
    if len(border_bg_samples) >= 20:
        # Sample bright and mid/dark border color medians to handle two-tone backgrounds
        l_vals = border_bg_samples[:, 0]
        med_all = np.median(border_bg_samples, axis=0)
        dist_all = np.linalg.norm(lab - med_all, axis=2)
        border_similar = dist_all < 22.0

        bright_samples = border_bg_samples[l_vals >= 140]
        if len(bright_samples) >= 15:
            med_bright = np.median(bright_samples, axis=0)
            border_similar |= np.linalg.norm(lab - med_bright, axis=2) < 24.0

        # Protect obvious green leaf or saturated produce pixels from border removal
        border_similar &= ~is_saturated_plant

    # Allow dark cast shadows adjacent to border-similar tabletops to be peeled off with background
    bg_or_shadow = border_similar | is_table_shadow
    bg_u8 = bg_or_shadow.astype(np.uint8)
    num_bg_cc, bg_labels = cv2.connectedComponents(bg_u8)
    border_connected_bg = np.zeros((rh, rw), dtype=bool)
    if num_bg_cc > 1:
        touching_ids = np.unique(bg_labels[border_mask])
        for cid in touching_ids:
            if cid != 0:
                border_connected_bg |= (bg_labels == cid)

    candidate_fg = ~(explicit_bg | border_connected_bg)

    # Close small gaps so spots/veins inside a leaf stay connected to the leaf body
    k_close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    fg_closed = cv2.morphologyEx(candidate_fg.astype(np.uint8), cv2.MORPH_CLOSE, k_close)

    # Filter connected components: keep genuine plant/specimen bodies
    num_fg_cc, fg_labels, stats, _ = cv2.connectedComponentsWithStats(fg_closed)
    plant_anchor = is_green_foliage | (((h <= 14) | (h >= 165)) & (s >= 70) & (v >= 75))

    center_mask = np.zeros((rh, rw), dtype=bool)
    center_mask[int(rh * 0.2) : int(rh * 0.8), int(rw * 0.2) : int(rw * 0.8)] = True

    kept_mask = np.zeros((rh, rw), dtype=np.uint8)
    for cid in range(1, num_fg_cc):
        area = float(stats[cid, cv2.CC_STAT_AREA])
        if area < img_area * 0.015:
            continue
        comp = fg_labels == cid
        anchor_ratio = float(np.mean(plant_anchor[comp]))
        center_overlap = float(np.sum(comp & center_mask)) / max(1.0, area)
        if anchor_ratio >= 0.08 or (area >= img_area * 0.08 and center_overlap >= 0.25):
            kept_mask[comp] = 255

    # Fill interior holes (spots/lesions inside the leaf/fruit) via external contours
    filled_mask = np.zeros((rh, rw), dtype=np.uint8)
    ext_contours, _ = cv2.findContours(kept_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if ext_contours:
        cv2.drawContours(filled_mask, ext_contours, -1, 255, thickness=cv2.FILLED)

    plant_mask = filled_mask > 0
    coverage = float(np.mean(plant_mask))
    anchor_in_plant = float(np.mean(plant_anchor[plant_mask])) if np.any(plant_mask) else 0.0
    reliable = (coverage >= 0.04) and (coverage <= 0.985) and (
        anchor_in_plant >= 0.06 or coverage >= 0.08
    )
    return plant_mask, reliable


def inspect_plant_image(image: Image.Image) -> Dict[str, Any]:
    """
    Analyze directly observable visual traits inside the segmented plant region.

    Returns pixel-grounded visual signals, validated affected regions with
    original-image bounding boxes, heuristic plant/part cues, plain-language
    observations, and a qualitative visual severity hint.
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

    # Quality metrics
    mean_brightness = float(np.mean(gray))
    laplacian_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    quality_issues: List[str] = []
    if min(orig_w, orig_h) < 96:
        quality_issues.append("The image resolution is low, so fine surface details may be unclear.")
    if mean_brightness < 32:
        quality_issues.append("The photo is quite dark; brighter, even lighting helps show symptoms clearly.")
    elif mean_brightness > 235:
        quality_issues.append("The photo is overexposed; softer indirect lighting helps preserve surface contrast.")
    if laplacian_var < 8.0:
        quality_issues.append("The photo appears soft or slightly blurred; hold steady and tap to focus.")

    plant_mask, segmentation_reliable = _segment_plant_region(rgb, hsv, gray)
    if min(orig_w, orig_h) < 64 or laplacian_var < 6.0 or mean_brightness < 28:
        segmentation_reliable = False

    if not np.any(plant_mask):
        fg_mask = np.zeros((work_h, work_w), dtype=bool)
        fg_mask[int(work_h * 0.15) : int(work_h * 0.85), int(work_w * 0.15) : int(work_w * 0.85)] = True
    else:
        fg_mask = plant_mask

    fg_count = max(1, int(np.sum(fg_mask)))

    # Erode plant mask firmly to avoid cast-shadow or edge-halo artifacts along the leaf perimeter
    erode_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    interior_mask = cv2.erode(fg_mask.astype(np.uint8) * 255, erode_k, iterations=2) > 0
    if int(np.sum(interior_mask)) < 32:
        interior_mask = fg_mask

    # Color & symptom signals strictly inside plant foreground
    green_mask = fg_mask & (h >= 32) & (h <= 92) & (s >= 30) & (v >= 28)
    yellow_mask = interior_mask & (h >= 18) & (h < 33) & (s >= 54) & (v >= 65) & (v <= 215)
    ripe_red_orange_mask = fg_mask & ((h <= 14) | (h >= 165)) & (s >= 75) & (v >= 95)
    pale_mask = interior_mask & (s < 32) & (v >= 185) & (v <= 242)

    # Dark / brown / necrotic-looking lesions inside the segmented plant interior
    kernel_bh = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (21, 21))
    blackhat = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, kernel_bh)
    is_healthy_green_hue = (h >= 25) & (h <= 92) & (s >= 25)
    is_cool_shadow = (h > 92) & (h < 168)
    local_dark_peak = (blackhat >= 38) & (v < 90) & ~is_healthy_green_hue & ~is_cool_shadow
    brown_dark_hue = (
        ((h <= 25) | (h >= 160))
        & (s >= 42)
        & (v >= 16)
        & (v <= 132)
    )
    very_dark_tissue = (v >= 8) & (v <= 36) & (s >= 32) & ~is_healthy_green_hue & ~is_cool_shadow
    dark_lesion_raw = interior_mask & (brown_dark_hue | very_dark_tissue | local_dark_peak)

    kernel_small = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    lesion_u8 = cv2.morphologyEx(dark_lesion_raw.astype(np.uint8) * 255, cv2.MORPH_OPEN, kernel_small)
    lesion_u8 = cv2.morphologyEx(lesion_u8, cv2.MORPH_CLOSE, kernel_small)
    yellow_u8 = cv2.morphologyEx(yellow_mask.astype(np.uint8) * 255, cv2.MORPH_OPEN, kernel_small)

    green_ratio = float(np.sum(green_mask)) / fg_count
    yellow_ratio = float(np.sum(yellow_u8 > 0)) / fg_count
    dark_lesion_ratio = float(np.sum(lesion_u8 > 0)) / fg_count
    pale_ratio = float(np.sum(pale_mask)) / fg_count
    fruit_tone_ratio = float(np.sum(ripe_red_orange_mask)) / fg_count

    # Extract validated affected regions ONLY when plant segmentation is reliable
    img_area = float(work_w * work_h)
    min_region_area = max(48.0, img_area * 0.0020)
    max_region_area = img_area * 0.45

    regions: List[Dict[str, Any]] = []
    if segmentation_reliable:
        def _collect_regions(mask_u8: np.ndarray, kind: str, label: str, min_area: float) -> None:
            contours, _ = cv2.findContours(mask_u8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            for cnt in contours:
                area = cv2.contourArea(cnt)
                if not (min_area <= area <= max_region_area):
                    continue
                x, y, w_box, h_box = cv2.boundingRect(cnt)
                # Reject very thin shadow/petiole strips unless large
                aspect_ratio = max(w_box, h_box) / max(1, min(w_box, h_box))
                if aspect_ratio > 2.7 and area < img_area * 0.015:
                    continue
                # Ensure the bounding box is genuinely anchored inside the eroded interior plant region
                box_plant_overlap = float(np.mean(interior_mask[y : y + h_box, x : x + w_box]))
                if box_plant_overlap < 0.72:
                    continue
                # Reject green-hued leaf-fold shadows or neutral dark cast shadows falsely picked up as dark lesions
                if kind == "dark_lesion":
                    patch_mask = mask_u8[y : y + h_box, x : x + w_box] > 0
                    if np.any(patch_mask):
                        mean_h = float(np.mean(h[y : y + h_box, x : x + w_box][patch_mask]))
                        mean_s = float(np.mean(s[y : y + h_box, x : x + w_box][patch_mask]))
                        mean_v = float(np.mean(v[y : y + h_box, x : x + w_box][patch_mask]))
                        if 25.0 <= mean_h <= 92.0:
                            continue
                        if mean_s < 30.0 and mean_v < 45.0:
                            continue
                ox1 = max(0, min(orig_w - 1, int(round(x / scale))))
                oy1 = max(0, min(orig_h - 1, int(round(y / scale))))
                ox2 = max(ox1 + 1, min(orig_w, int(round((x + w_box) / scale))))
                oy2 = max(oy1 + 1, min(orig_h, int(round((y + h_box) / scale))))
                regions.append({
                    "kind": kind,
                    "label": label,
                    "bbox_orig": (ox1, oy1, ox2, oy2),
                    "bbox_norm": (ox1 / orig_w, oy1 / orig_h, (ox2 - ox1) / orig_w, (oy2 - oy1) / orig_h),
                    "area_ratio": float(area / fg_count),
                    "plant_overlap": round(box_plant_overlap, 3),
                })

        _collect_regions(lesion_u8, "dark_lesion", "Dark / necrotic-looking area", min_region_area)
        _collect_regions(
            yellow_u8,
            "yellowing",
            "Yellowing / discolored zone",
            max(min_region_area * 2.0, img_area * 0.0045),
        )
        regions.sort(key=lambda r: r["area_ratio"], reverse=True)
        regions = regions[:6]

    lesion_regions = [r for r in regions if r["kind"] == "dark_lesion"]
    yellow_regions = [r for r in regions if r["kind"] == "yellowing"]

    plant_color_coverage = green_ratio + yellow_ratio + fruit_tone_ratio + dark_lesion_ratio
    max_sat = float(np.percentile(s[fg_mask], 95)) / 255.0 if np.any(fg_mask) else 0.0
    likely_plant_photo = (
        min(orig_w, orig_h) >= 64
        and segmentation_reliable
        and (plant_color_coverage >= 0.14 or (max_sat >= 0.14 and laplacian_var >= 8.0))
    )

    if not likely_plant_photo:
        visual_part_clue = "Plant region unclear"
    elif fruit_tone_ratio >= 0.22 and green_ratio >= 0.12:
        visual_part_clue = "Both fruit/produce and foliage appear visible"
    elif fruit_tone_ratio >= 0.25 and green_ratio < 0.12:
        visual_part_clue = "Fruit or colorful produce appears dominant"
    elif green_ratio >= 0.30:
        visual_part_clue = "Green foliage appears dominant"
    else:
        visual_part_clue = "Mixed or non-foliar plant tissue"

    # Build plain-language visual observations strictly from validated plant measurements
    observations: List[str] = []
    if not likely_plant_photo:
        observations.append(
            "The plant subject could not be reliably separated from the background (or image detail is too low); upload a clearer close-up."
        )
    else:
        if lesion_regions:
            if len(lesion_regions) == 1 and lesion_regions[0]["area_ratio"] >= 0.08:
                observations.append(
                    "A prominent dark or brownish lesion-like patch is visible on the plant surface."
                )
            elif len(lesion_regions) >= 3:
                observations.append(
                    f"Multiple dark or brownish spots/lesion-like marks are visible on the plant ({len(lesion_regions)} localized areas highlighted)."
                )
            else:
                observations.append(
                    "Localized dark or brownish surface marks are visible on the plant specimen."
                )
        elif dark_lesion_ratio >= 0.06:
            observations.append(
                "Darkened or brownish surface discoloration is present across parts of the plant specimen."
            )

        if yellow_ratio >= 0.08 or yellow_regions:
            observations.append(
                "Yellowing or chlorotic discoloration is visible on portions of the plant tissue."
            )

        if pale_ratio >= 0.10 and green_ratio >= 0.15:
            observations.append(
                "Pale or whitish surface patches are visible alongside greener tissue."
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
                    "No distinct surface marks or discoloration patterns were detected on the plant."
                )

    has_abnormalities = bool(
        lesion_regions
        or yellow_regions
        or dark_lesion_ratio >= 0.085
        or yellow_ratio >= 0.09
        or pale_ratio >= 0.12
    )

    abnormality_score = dark_lesion_ratio * 1.4 + yellow_ratio * 0.8 + pale_ratio * 0.5
    if not likely_plant_photo:
        visual_severity = None
        severity_reason = None
    elif not has_abnormalities:
        visual_severity = None
        severity_reason = None
    elif dark_lesion_ratio >= 0.18 or abnormality_score >= 0.32 or (len(lesion_regions) >= 4 and dark_lesion_ratio >= 0.10):
        visual_severity = "Extensive visible damage"
        severity_reason = "Extensive dark lesion-like patches or widespread discoloration observed on the plant specimen."
    elif dark_lesion_ratio >= 0.08 or yellow_ratio >= 0.14 or (len(lesion_regions) >= 3 and dark_lesion_ratio >= 0.05):
        visual_severity = "Possible moderate damage"
        severity_reason = "Noticeable localized dark marks or yellowing observed across multiple areas of the plant."
    else:
        visual_severity = "Visible abnormalities detected"
        severity_reason = "Localized surface marks or light discoloration observed on the plant specimen."

    return {
        "image_quality": {
            "width": orig_w,
            "height": orig_h,
            "brightness": round(mean_brightness, 1),
            "sharpness": round(laplacian_var, 1),
            "issues": quality_issues,
            "is_suitable": not quality_issues,
        },
        "segmentation_reliable": segmentation_reliable,
        "plant_coverage": round(float(np.mean(plant_mask)), 3),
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
        "has_abnormalities": has_abnormalities,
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
    Draw clean bounding highlights around validated in-plant affected regions.
    Returns ``None`` if segmentation is unreliable or no reliable regions exist.
    """
    if not inspection.get("segmentation_reliable", False):
        return None

    regions = inspection.get("regions") or []
    if not regions:
        return None

    orig_w, orig_h = image.size
    base = image.convert("RGB").copy()
    scale = 1.0
    if max(base.size) > max_dim:
        scale = max_dim / max(base.size)
        base = base.resize(
            (max(1, int(round(orig_w * scale))), max(1, int(round(orig_h * scale)))),
            Image.Resampling.LANCZOS,
        )

    w, h = base.size
    draw = ImageDraw.Draw(base)
    stroke = max(2, min(4, int(min(w, h) / 150)))

    drawn = 0
    for idx, region in enumerate(regions, start=1):
        bbox_orig = region.get("bbox_orig")
        if bbox_orig and len(bbox_orig) == 4:
            ox1, oy1, ox2, oy2 = bbox_orig
            x1 = max(0, min(w - 1, int(round(ox1 * scale))))
            y1 = max(0, min(h - 1, int(round(oy1 * scale))))
            x2 = max(x1 + 1, min(w - 1, int(round(ox2 * scale))))
            y2 = max(y1 + 1, min(h - 1, int(round(oy2 * scale))))
        else:
            nx, ny, nw, nh = region["bbox_norm"]
            x1 = max(0, int(nx * w))
            y1 = max(0, int(ny * h))
            x2 = min(w - 1, int((nx + nw) * w))
            y2 = min(h - 1, int((ny + nh) * h))

        if x2 <= x1 + 6 or y2 <= y1 + 6:
            continue

        is_lesion = region.get("kind") == "dark_lesion"
        color = (204, 41, 54) if is_lesion else (217, 119, 6)
        tag = f"#{idx} {'Dark mark' if is_lesion else 'Yellowing'}"

        draw.rectangle([x1, y1, x2, y2], outline=color, width=stroke)
        tag_y = max(0, y1 - 18)
        draw.rectangle([x1, tag_y, min(w - 1, x1 + len(tag) * 7 + 8), tag_y + 18], fill=color)
        draw.text((x1 + 4, tag_y + 3), tag, fill=(255, 255, 255))
        drawn += 1

    return base if drawn > 0 else None
