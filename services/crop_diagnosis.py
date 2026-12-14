"""
services/crop_diagnosis.py
==========================
Service managing crop disease vision inference, local OpenCV visual inspection,
symptom NLP classification, Grad-CAM heatmaps, explanation synthesis, and
multi-category / multi-plant-part handling with Streamlit resource caching.
"""

from __future__ import annotations

from datetime import datetime
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from PIL import Image

from modules import crop_doctor
from modules.crop_doctor import (
    CROP_CATEGORIES,
    EXTENDED_AGRICULTURAL_CROPS,
    PLANT_PART_OPTIONS,
    VERIFIED_VISION_CROPS,
    detailed_model_setup_status,
)
from modules.symptom_model import predict_symptoms, symptom_model_status
from modules.visual_inspector import annotate_visual_observations, inspect_plant_image
from utils.caching import cached_resource
from utils.config import SAMPLE_IMAGES_DIR
from utils.gemini import (
    GeminiError,
    fallback_diagnosis,
    generate_description,
    generate_visual_observations,
    recommendation_for_image,
)
from utils.helpers import is_healthy_label
from utils.image_processing import (
    check_leaf_suitability,
    resize_thumbnail,
)

logger = logging.getLogger("agrivision.crop_diagnosis")

__all__ = [
    "CROP_CATEGORIES",
    "EXTENDED_AGRICULTURAL_CROPS",
    "PLANT_PART_OPTIONS",
    "VERIFIED_VISION_CROPS",
    "EDUCATIONAL_PATHOLOGY_GUIDES",
    "get_cached_vision_model",
    "check_vision_model_status",
    "get_model_setup_details",
    "get_cached_symptom_status",
    "get_available_sample_images",
    "check_diagnostic_eligibility",
    "run_crop_diagnosis",
    "generate_gradcam_explanation",
]


@cached_resource
def get_cached_vision_model() -> Tuple[Any, List[str], Path]:
    """Cache the PyTorch MobileNetV2 model in memory across Streamlit reruns."""
    return crop_doctor.get_model(prefer_fine_tuned=True)


def check_vision_model_status() -> Tuple[bool, Optional[str]]:
    """
    Check if the vision model is successfully loaded and ready for inference.
    Returns (is_ready, error_message).
    """
    try:
        model, class_names, weights_path = get_cached_vision_model()
        if model is not None and weights_path and weights_path.exists():
            return True, None
        return False, "Model file not found or corrupted."
    except Exception as exc:
        logger.warning("Vision model readiness check failed: %s", exc)
        return False, str(exc)


def get_model_setup_details() -> Dict[str, Any]:
    """Return missing model file diagnostics and setup commands without loading heavy weights."""
    return detailed_model_setup_status()


@cached_resource
def get_cached_symptom_status() -> Dict[str, Any]:
    """Check symptom classification model file status."""
    return symptom_model_status()


def get_available_sample_images() -> List[Dict[str, Any]]:
    """Return available sample leaf images metadata (used by service verification scripts)."""
    samples = []
    if SAMPLE_IMAGES_DIR.exists():
        for p in sorted(SAMPLE_IMAGES_DIR.glob("*.*")):
            if p.suffix.lower() in [".jpg", ".jpeg", ".png", ".webp"]:
                label = p.stem.replace("sample_", "").replace("_", " ").title()
                stem_lower = p.stem.lower()
                crop_name = "Tomato"
                if "pepper" in stem_lower:
                    crop_name = "Pepper (Bell)"
                elif "potato" in stem_lower:
                    crop_name = "Potato"
                elif "apple" in stem_lower:
                    crop_name = "Apple"
                elif "corn" in stem_lower:
                    crop_name = "Corn (Maize)"
                elif "grape" in stem_lower:
                    crop_name = "Grape"

                samples.append({
                    "name": label,
                    "path": p,
                    "filename": p.name,
                    "crop": crop_name,
                    "part": "🍃 Leaf / Foliage",
                })
    return samples


EDUCATIONAL_PATHOLOGY_GUIDES: Dict[Tuple[str, str], Dict[str, Any]] = {
    ("Fruit", "Tomato"): {
        "title": "Tomato Fruit Pathology & Physiological Disorders",
        "common_conditions": [
            "Blossom End Rot: Dark, sunken leathery patch at the blossom end caused by localized calcium deficiency aggravated by uneven watering.",
            "Anthracnose: Circular, sunken water-soaked spots with dark centers on ripening fruit.",
            "Late / Early Blight Fruit Lesions: Firm, dark brownish-black sunken patches often accompanied by foliar spots.",
            "Sunscald: White, papery, blistered areas on fruit surfaces exposed to intense direct sunlight.",
        ],
        "field_actions": [
            "Maintain uniform soil moisture to support steady calcium movement to developing fruit.",
            "Photograph affected fruit and nearby leaves separately in bright indirect light.",
            "Remove severely decaying fruits from the plant to limit secondary rot spread.",
        ],
    },
    ("Fruit", "Apple"): {
        "title": "Apple Fruit Pathology",
        "common_conditions": [
            "Apple Scab: Dark, scabby, olive-black crusty lesions on skin.",
            "Bitter Rot / Black Rot: Brown to black firm or sunken circular fruit lesions.",
        ],
        "field_actions": [
            "Prune canopy gently for air circulation and faster drying after rain.",
            "Remove mummified fruit and fallen diseased debris.",
        ],
    },
    ("Vegetable", "Potato"): {
        "title": "Potato Tuber & Vegetable Pathology",
        "common_conditions": [
            "Late Blight Tuber Rot: Brownish dry granular rot beneath the skin.",
            "Common Scab / Black Scurf: Corky pitted surface lesions or black adhering spots on skin.",
            "Bacterial Soft Rot: Water-soaked softening with foul odor in overly wet conditions.",
        ],
        "field_actions": [
            "Avoid harvesting or storing bruised tubers while wet.",
            "Separate soft or rotting tubers immediately to protect healthy harvest.",
        ],
    },
    ("Whole plant", "General"): {
        "title": "Whole Plant, Stem & Root Guidelines",
        "common_conditions": [
            "Vascular Wilt: Daytime drooping and yellowing that starts on lower or one-sided branches.",
            "Collar / Root Rot: Darkened, soft, or constricted stem base near the soil line.",
            "Nutrient or Water Stress: Uniform paling, slow growth, or leaf edge scorching.",
        ],
        "field_actions": [
            "Check soil moisture and drainage around the root zone before watering again.",
            "Inspect the lower stem near the soil line for dark constriction or soft decay.",
        ],
    },
}


def check_diagnostic_eligibility(
    plant_part: str = "🍃 Leaf / Foliage",
    crop: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Determine whether the selected plant part and crop are within the leaf CNN's
    validated PlantVillage scope.
    """
    part_clean = (plant_part or "").strip()
    is_leaf = "leaf" in part_clean.lower() or "foliage" in part_clean.lower()

    crop_clean = (crop or "").strip()
    is_auto = (
        not crop_clean
        or "auto" in crop_clean.lower()
        or "all" in crop_clean.lower()
    )
    is_supported_crop = is_auto or crop_clean in crop_doctor.VERIFIED_VISION_CROPS

    can_run = is_leaf and is_supported_crop

    lowered = part_clean.lower()
    if "fruit" in lowered:
        category_key = "Fruit"
    elif "vegetable" in lowered or "tuber" in lowered:
        category_key = "Vegetable body"
    elif "field" in lowered:
        category_key = "Field Crop"
    elif "root" in lowered:
        category_key = "Root"
    elif "flower" in lowered:
        category_key = "Flower"
    elif "seedling" in lowered:
        category_key = "Seedling"
    elif "seed" in lowered:
        category_key = "Seed"
    elif "stem" in lowered and "whole" not in lowered:
        category_key = "Stem"
    elif "whole" in lowered or "stem" in lowered:
        category_key = "Whole plant"
    elif "leaf" in lowered or "foliage" in lowered:
        category_key = "Leaf"
    else:
        category_key = "Other"

    return {
        "can_run_cnn": can_run,
        "is_leaf": is_leaf,
        "is_supported_crop": is_supported_crop,
        "category_key": category_key,
        "crop_clean": crop_clean,
        "guide": None,
    }


def _crop_names_match(selected: Optional[str], predicted: Optional[str]) -> bool:
    if not selected or not predicted:
        return True

    def normalize(name: str) -> str:
        return "".join(character for character in name.lower() if character.isalnum())

    aliases = {
        "pepperbell": "bellpepper",
        "orangecitrus": "orange",
        "cornmaize": "maizecorn",
        "grape": "grape",
        "grapes": "grape",
        "citrusorange": "orange",
        "citrus": "orange",
        "maizecorn": "maizecorn",
    }
    return aliases.get(normalize(selected), normalize(selected)) == aliases.get(
        normalize(predicted), normalize(predicted)
    )


def _format_plant_part_label(plant_part: str) -> str:
    clean = (plant_part or "").strip()
    if not clean or clean.lower() == "select plant part":
        return "Not selected"
    if " " in clean and not clean[0].isalnum():
        return clean.split(" ", 1)[-1].strip()
    return clean


def _derive_possible_causes(
    *,
    image_prediction: bool,
    model_confident: bool,
    image_result: Optional[Dict[str, Any]],
    combined: Dict[str, Any],
    inspection: Optional[Dict[str, Any]],
    symptom_result: Optional[Dict[str, Any]],
    symptom_description: Optional[str],
    category_key: str,
    crop_name: Optional[str],
    visual_review: Optional[Dict[str, Any]],
) -> Tuple[List[Dict[str, str]], str]:
    """
    Build ranked, evidence-supported possible causes without inventing unsupported
    diagnoses or presenting every cause as equally likely.
    """
    causes: List[Dict[str, str]] = []
    signals = (inspection or {}).get("signals", {})
    lesion_count = (inspection or {}).get("lesion_region_count", 0)
    yellow_count = (inspection or {}).get("yellow_region_count", 0)
    has_abnormalities = bool((inspection or {}).get("has_abnormalities"))
    has_dark_lesions = lesion_count > 0 or signals.get("dark_lesions", 0.0) >= 0.085
    has_yellowing = yellow_count > 0 or signals.get("yellowing", 0.0) >= 0.09
    has_pale = signals.get("pale_patches", 0.0) >= 0.12

    obs_text_all = " ".join(
        [
            symptom_description or "",
            " ".join((visual_review or {}).get("observations", [])),
        ]
    ).lower()

    if image_prediction and model_confident and image_result:
        label = str(image_result.get("label") or "")
        pretty = str(image_result.get("pretty_label") or label)
        cat = str(image_result.get("category") or "unknown").lower()
        conf = float(image_result.get("confidence") or 0.0)

        if is_healthy_label(label) and not has_abnormalities and not symptom_description:
            return [], (
                "The leaf classifier matched healthy foliage patterns and no dark spots or "
                "discoloration were detected visually."
            )

        if not is_healthy_label(label):
            family_map = {
                "fungal": "Fungal infection",
                "bacterial": "Bacterial infection",
                "viral": "Viral infection",
                "pest": "Pest damage",
            }
            primary_group = family_map.get(cat, "Plant stress or infection")
            causes.append({
                "name": f"{pretty} ({primary_group})",
                "likelihood": "Primary model match",
                "why_it_may_fit": (
                    f"Leaf image patterns closely align with {pretty} in the 38-class leaf model "
                    f"({conf * 100:.1f}% output score). Confirm with other leaves before treatment."
                ),
            })

            if not combined.get("agreement", True) and symptom_result and not symptom_result.get("error"):
                causes.append({
                    "name": f"{symptom_result.get('pretty_label')} (from your description)",
                    "likelihood": "Alternative explanation",
                    "why_it_may_fit": (
                        "Your written symptom description points toward a different stress family than "
                        "the photo alone, so both possibilities should be checked on live plants."
                    ),
                })
            elif conf < 0.85:
                causes.append({
                    "name": "Overlapping foliar spots or environmental stress",
                    "likelihood": "Alternative explanation",
                    "why_it_may_fit": (
                        "Early fungal, bacterial, and moisture-stress marks can look similar in a single "
                        "leaf photograph."
                    ),
                })

            return causes, (
                "These possibilities are derived from the leaf model and your symptom notes; "
                "they are preliminary and not a laboratory-confirmed diagnosis."
            )
        # If CNN predicted healthy but visual inspection/symptoms DID detect abnormalities,
        # continue below to provide honest visual-observation causes rather than returning [].

    mentions_rot_lesion = any(
        w in obs_text_all for w in ("lesion", "sunken", "dark", "necrotic", "brown", "rot", "spot", "blight")
    )
    mentions_foliage_damage = any(
        w in obs_text_all for w in ("foliage", "leaf", "leaves", "yellow", "wilt", "curl", "damaged")
    )

    if category_key in ("Fruit", "Vegetable body") and (has_dark_lesions or mentions_rot_lesion):
        crop_lower = (crop_name or "").lower()
        causes.append({
            "name": "Fungal fruit rot or blight-related lesion",
            "likelihood": "Primary possibility",
            "why_it_may_fit": (
                "Dark, sunken-looking or brownish surface lesions on produce"
                + (" alongside damaged foliage" if mentions_foliage_damage or signals.get("green_foliage", 0.0) >= 0.08 else "")
                + " commonly fit fungal fruit rots or foliar-to-fruit blight spread in humid conditions."
            ),
        })
        if crop_lower in ("tomato", "pepper (bell)", "cucumber", "squash", "") or "sunken" in obs_text_all:
            causes.append({
                "name": "Physiological stress (such as uneven watering or localized calcium stress)",
                "likelihood": "Secondary possibility",
                "why_it_may_fit": (
                    "Dark, sunken, leathery patches on developing fruit—especially near the blossom end—"
                    "can occur without infection when moisture supply fluctuates during fruit growth."
                ),
            })
        causes.append({
            "name": "Bacterial spot or secondary decay after physical/insect injury",
            "likelihood": "Alternative explanation",
            "why_it_may_fit": (
                "Localized surface breaks, insect punctures, or sunscald can darken and invite "
                "secondary bacterial or fungal decay."
            ),
        })
    elif has_dark_lesions or ("spot" in obs_text_all or "lesion" in obs_text_all or "blight" in obs_text_all):
        causes.append({
            "name": "Fungal or bacterial spotting / blight",
            "likelihood": "Primary possibility",
            "why_it_may_fit": (
                "Distinct dark or brownish spots and patches on plant tissue frequently stem from "
                "fungal or bacterial infections, particularly when foliage stays wet."
            ),
        })
        if has_yellowing or mentions_foliage_damage:
            causes.append({
                "name": "Environmental, nutrient, or moisture stress",
                "likelihood": "Secondary possibility",
                "why_it_may_fit": (
                    "Tissue browning paired with yellowing can also reflect root stress, "
                    "irregular watering, or heat/sun scorch."
                ),
            })
    elif has_yellowing or "yellow" in obs_text_all or "pale" in obs_text_all:
        causes.append({
            "name": "Nutrient deficiency or root uptake stress",
            "likelihood": "Primary possibility",
            "why_it_may_fit": (
                "Yellowing or pale tissue without prominent dark lesions often points to limited "
                "nitrogen/magnesium availability or poor root uptake."
            ),
        })
        causes.append({
            "name": "Water stress (overwatering or dry soil)",
            "likelihood": "Secondary possibility",
            "why_it_may_fit": (
                "Waterlogged or overly dry root zones restrict nutrient flow and trigger foliage yellowing."
            ),
        })
        causes.append({
            "name": "Early viral or sap-feeding pest stress",
            "likelihood": "Alternative explanation",
            "why_it_may_fit": (
                "Yellowing with leaf curling or mottling can also indicate whitefly/aphid-borne "
                "viral stress."
            ),
        })
    elif has_pale:
        causes.append({
            "name": "Surface mildew-like growth or sunscald",
            "likelihood": "Primary possibility",
            "why_it_may_fit": (
                "Pale or whitish surface patches can reflect either superficial fungal growth or "
                "sun-bleached tissue after sudden heat exposure."
            ),
        })

    if symptom_result and not symptom_result.get("error") and symptom_result.get("pretty_label"):
        sym_name = str(symptom_result["pretty_label"])
        if not any(sym_name.lower() in c["name"].lower() for c in causes) and sym_name != "Healthy Crop":
            causes.append({
                "name": f"{sym_name} (from symptom description)",
                "likelihood": "Supporting text cue" if causes else "Primary possibility",
                "why_it_may_fit": (
                    f"Matches the traits described in your symptom note "
                    f"({symptom_result.get('advice', 'verify directly in the field')})."
                ),
            })

    if not causes:
        return [], (
            "No distinct spots, lesions, or discoloration patterns were detected in the photo, "
            "and no specific symptoms were described."
        )

    return causes, (
        "These possibilities are based on visible image traits and provided context; they are "
        "preliminary and are not a confirmed disease diagnosis."
    )


def _assess_severity(
    *,
    image_prediction: bool,
    model_confident: bool,
    image_result: Optional[Dict[str, Any]],
    inspection: Optional[Dict[str, Any]],
    symptom_result: Optional[Dict[str, Any]],
    symptom_description: Optional[str],
    has_primary_image: bool,
) -> Dict[str, str]:
    """
    Determine severity consistently across CNN output, detected visual
    abnormalities, image quality, and optional symptom notes.

    Categories:
    - No visible abnormalities detected
    - Visible abnormalities detected
    - Possible moderate damage
    - Extensive visible damage
    - Unable to assess reliably
    """
    has_abnormalities = bool((inspection or {}).get("has_abnormalities"))
    visual_sev = (inspection or {}).get("visual_severity")
    visual_reason = (inspection or {}).get("severity_reason")
    likely_plant = bool((inspection or {}).get("likely_plant_photo", True))
    quality_ok = bool(((inspection or {}).get("image_quality") or {}).get("is_suitable", True))
    seg_ok = bool((inspection or {}).get("segmentation_reliable", True))

    rank = {
        "No visible abnormalities detected": 0,
        "Visible abnormalities detected": 1,
        "Possible moderate damage": 2,
        "Extensive visible damage": 3,
    }
    inv_rank = {v: k for k, v in rank.items()}

    # 1. Visual evidence from OpenCV inspection
    vis_level: Optional[str] = None
    if has_abnormalities and visual_sev:
        vis_level = visual_sev

    # 2. Reliable CNN evidence (only when confidence >= 0.70 and margin >= 0.12)
    cnn_level: Optional[str] = None
    cnn_healthy = False
    if image_prediction and model_confident and image_result:
        if is_healthy_label(str(image_result.get("label") or "")):
            cnn_healthy = True
            cnn_level = "No visible abnormalities detected"
        else:
            raw_sev = str(image_result.get("severity") or "Moderate")
            cnn_level = {
                "Mild": "Visible abnormalities detected",
                "Moderate": "Possible moderate damage",
                "Severe": "Extensive visible damage",
            }.get(raw_sev, "Possible moderate damage")

    # 3. Symptom-text evidence
    sym_level: Optional[str] = None
    if symptom_result and not symptom_result.get("error") and symptom_result.get("severity"):
        raw_s = str(symptom_result["severity"])
        if "healthy" not in raw_s.lower():
            sym_level = {
                "Mild": "Visible abnormalities detected",
                "Moderate": "Possible moderate damage",
                "Severe": "Extensive visible damage",
            }.get(raw_s, "Visible abnormalities detected")

    # Never label an image healthy when visual abnormalities or symptom issues exist
    if cnn_healthy and (has_abnormalities or sym_level is not None):
        combined_rank = max(
            rank.get(vis_level or "Visible abnormalities detected", 1),
            rank.get(sym_level or "Visible abnormalities detected", 1),
        )
        return {
            "level": inv_rank[combined_rank],
            "reason": (
                "Although the leaf model leaned toward a healthy class, visual inspection detected "
                "dark marks or discoloration on the plant surface, so this specimen should not be "
                "assumed healthy."
            ),
            "limitations": (
                "Visual contrast and single-photo views cannot confirm internal tissue status or "
                "overall field spread."
            ),
        }

    # Combine non-healthy evidence sources using the highest reliable signal
    active_levels = [lvl for lvl in (vis_level, cnn_level, sym_level) if lvl and lvl in rank and rank[lvl] > 0]
    if active_levels:
        best_rank = max(rank[lvl] for lvl in active_levels)
        chosen = inv_rank[best_rank]
        reasons: List[str] = []
        if cnn_level and rank.get(cnn_level, 0) > 0 and image_result:
            reasons.append(
                f"the leaf model predicted {image_result.get('pretty_label')} "
                f"({float(image_result.get('confidence') or 0.0) * 100:.1f}% output score)"
            )
        if vis_level and visual_reason:
            reasons.append(visual_reason[0].lower() + visual_reason[1:].rstrip("."))
        if sym_level and symptom_result:
            reasons.append(f"symptom notes point to {symptom_result.get('pretty_label')}")
        return {
            "level": chosen,
            "reason": ("Severity is based on: " + "; ".join(reasons) + ".") if reasons else "Based on observed abnormalities.",
            "limitations": (
                "Preliminary single-submission assessment; does not measure exact affected plant "
                "area percentage or total crop loss."
            ),
        }

    # If image is unreadable / non-plant / severely blurry without clear evidence -> Unable to assess reliably
    if has_primary_image and (not likely_plant or not seg_ok or not quality_ok):
        return {
            "level": "Unable to assess reliably",
            "reason": (
                "Image clarity, lighting, or background separation was not sufficient to confirm "
                "plant condition reliably."
            ),
            "limitations": "Take a closer, well-lit, sharply focused photo of the affected plant part.",
        }

    if has_primary_image and (cnn_healthy or (likely_plant and not has_abnormalities and not symptom_description)):
        return {
            "level": "No visible abnormalities detected",
            "reason": (
                "No prominent dark spots, necrotic-looking patches, or yellowing were detected in "
                "the segmented plant region."
            ),
            "limitations": (
                "Checks only the visible surface in this photo; inspect leaf undersides, stems, and "
                "nearby plants."
            ),
        }

    return {
        "level": "Unable to assess reliably",
        "reason": "Not enough clear visual or symptom evidence was available to grade severity.",
        "limitations": "Upload a clear close-up photo or describe the visible damage.",
    }


def _build_next_steps(
    *,
    image_prediction: bool,
    image_result: Optional[Dict[str, Any]],
    category_key: str,
    causes: List[Dict[str, str]],
    symptom_result: Optional[Dict[str, Any]],
) -> List[str]:
    """Return practical, safe next steps without inventing chemical doses or product rates."""
    steps: List[str] = []

    if image_prediction and image_result:
        rec = recommendation_for_image(image_result)
        if rec:
            steps.append(rec)

    if category_key in ("Fruit", "Vegetable body"):
        steps.append(
            "Photograph affected fruit/produce and nearby leaves separately in clear daylight so foliar diseases can be checked independently."
        )
        steps.append(
            "Check whether sunken or dark spots are concentrated near the blossom end, stem scar, or sun-exposed side, and inspect if neighboring plants show similar marks."
        )
        steps.append(
            "Keep watering steady rather than alternating between dry and flooded soil, and remove badly rotting produce to reduce spread."
        )
    elif category_key == "Leaf":
        steps.append(
            "Inspect the undersides of affected leaves and younger upper shoots to see whether spots, powdery growth, or tiny insects are present."
        )
        steps.append(
            "Check nearby plants and monitor over 2–3 days to see if new spots appear; avoid overhead watering during humid evenings."
        )
    else:
        steps.append(
            "Inspect leaves, stems, and the base of the plant near the soil line separately, and check whether nearby plants are affected."
        )
        steps.append(
            "Monitor whether discoloration or lesions expand over the next 2–3 days and check soil drainage around the root zone."
        )

    if symptom_result and not symptom_result.get("error") and symptom_result.get("advice"):
        adv = str(symptom_result["advice"])
        if adv not in steps:
            steps.append(adv)

    if causes:
        steps.append(
            "Confirm the likely cause with a local agricultural extension officer or Krishi Vigyan Kendra (KVK) before applying any chemical spray."
        )

    return steps


def run_crop_diagnosis(
    image: Optional[Image.Image] = None,
    symptom_text: Optional[str] = None,
    plant_part: str = "🍃 Leaf / Foliage",
    crop: Optional[str] = None,
    use_ai_visual_review: bool = False,
    images: Optional[List[Image.Image]] = None,
    plant_category: Optional[str] = None,
    variety: Optional[str] = None,
    growth_stage: Optional[str] = None,
    location: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Execute the complete Crop Doctor assessment workflow:
    1. Validate crop & plant-part eligibility for the 38-class leaf CNN.
    2. Run local OpenCV visual inspection on every uploaded image.
    3. Run the cached MobileNetV2 leaf CNN ONLY when the uploaded plant part is
       a supported crop leaf (never on fruit, tubers, stems, roots, or unsupported crops).
    4. Run the Random Forest symptom classifier on optional text descriptions.
    5. Synthesize a client-friendly 7-section Plant Health Assessment report.
    """
    uploaded_images: List[Image.Image] = []
    if images:
        uploaded_images = [img for img in images if img is not None]
    elif image is not None:
        uploaded_images = [image]

    primary_image: Optional[Image.Image] = uploaded_images[0] if uploaded_images else None

    eligibility = check_diagnostic_eligibility(plant_part=plant_part, crop=crop)
    image_result: Optional[Dict[str, Any]] = None
    leaf_warning: Optional[str] = None
    visual_review: Optional[Dict[str, Any]] = None
    visual_review_error: Optional[str] = None

    image_inspections: List[Dict[str, Any]] = []
    for idx, img in enumerate(uploaded_images):
        insp = inspect_plant_image(img)
        insp["image_index"] = idx
        image_inspections.append(insp)

    primary_inspection: Optional[Dict[str, Any]] = image_inspections[0] if image_inspections else None
    image_quality = primary_inspection["image_quality"] if primary_inspection else None

    annotated_image: Optional[Image.Image] = None
    for img, insp in zip(uploaded_images, image_inspections):
        if insp.get("regions"):
            annotated_image = annotate_visual_observations(img, insp)
            if annotated_image is not None:
                break

    if primary_image is not None:
        if eligibility["can_run_cnn"]:
            is_suitable, warning = check_leaf_suitability(primary_image)
            if not is_suitable:
                leaf_warning = warning

            if min(primary_image.size) < 64:
                leaf_warning = (
                    "This photo is too small to assess leaf details. Upload a larger, close-up image."
                )
            else:
                scaled_img = resize_thumbnail(primary_image, max_dim=800)
                try:
                    model, class_names, weights_path = get_cached_vision_model()
                    image_result = crop_doctor.predict_from_image(
                        image=scaled_img,
                        model=model,
                        class_names=class_names,
                        weights_path=weights_path,
                        top_k=3,
                    )
                except Exception as exc:
                    logger.exception("Leaf CNN inference failed")
                    image_result = crop_doctor._empty_result(
                        f"Vision model unavailable: {exc}. Please verify model files in models/."
                    )
        else:
            image_result = None
            if use_ai_visual_review:
                try:
                    crop_hint = crop
                    if not crop_hint or any(
                        marker in crop_hint.lower()
                        for marker in ("auto-detect", "general crop", "select crop", "other")
                    ):
                        crop_hint = None
                    visual_review = generate_visual_observations(
                        resize_thumbnail(primary_image, max_dim=900),
                        crop=crop_hint,
                    )
                except GeminiError as exc:
                    logger.warning("Optional AI visual review unavailable: %s", exc)
                    visual_review_error = str(exc)

    symptom_result: Optional[Dict[str, Any]] = None
    cleaned_symptoms = (symptom_text or "").strip()
    selected_crop = (
        crop.strip()
        if crop
        and not any(
            m in crop.lower()
            for m in ("auto-detect", "general crop", "other field", "other vegetable", "other fruit")
        )
        else None
    )
    if cleaned_symptoms:
        symptom_result = predict_symptoms(cleaned_symptoms)

    has_image_output = bool(
        image_result and not image_result.get("error") and image_result.get("label")
    )
    blur_score = float((image_quality or {}).get("blur_score") or 0.0)
    is_blurry_photo = 0.0 < blur_score < 6.0
    primary_likely_plant = bool((primary_inspection or {}).get("likely_plant_photo", True))
    top_preds = image_result.get("top_predictions", []) if has_image_output and image_result else []
    top1_conf = float(image_result.get("confidence") or 0.0) if has_image_output and image_result else 0.0
    top2_conf = float(top_preds[1].get("confidence") or 0.0) if len(top_preds) >= 2 else 0.0
    conf_margin = top1_conf - top2_conf
    if selected_crop is None:
        model_confident = bool(
            has_image_output
            and not is_blurry_photo
            and primary_likely_plant
            and top1_conf >= crop_doctor.THRESHOLD
            and (len(top_preds) < 2 or conf_margin >= 0.12)
        )
    else:
        model_confident = bool(
            has_image_output
            and not is_blurry_photo
            and (len(top_preds) < 2 or conf_margin >= 0.12)
        )
    auto_uncertain = bool(
        has_image_output
        and (
            is_blurry_photo
            or (selected_crop is None and not model_confident)
        )
    )

    crop_matches_model = _crop_names_match(
        selected_crop,
        image_result.get("crop") if image_result else None,
    )
    image_prediction = has_image_output and crop_matches_model and not auto_uncertain

    if eligibility["can_run_cnn"]:
        combined = crop_doctor.combine_signals(image_result, symptom_result)
        if combined.get("is_confident"):
            explanation = generate_description(image_result, symptom_result, cleaned_symptoms, combined)
        else:
            explanation = {
                "text": fallback_diagnosis(image_result, symptom_result, combined, cleaned_symptoms),
                "source": "offline-fallback",
                "used_ai": False,
                "model": None,
                "error": None,
                "prompt": None,
            }
    else:
        combined = {
            "combined_confidence": None,
            "is_confident": False,
            "threshold": None,
            "confidence_band": "Not evaluated",
            "message": None,
            "agreement": None,
            "disagreement_note": None,
            "severity": None,
            "signals_used": 1 if (symptom_result and not symptom_result.get("error")) else 0,
            "image_confidence": None,
            "symptom_confidence": (
                symptom_result.get("confidence")
                if symptom_result and not symptom_result.get("error")
                else None
            ),
        }
        explanation = {
            "text": (
                "The automated disease classifier is trained only on leaves from 14 verified crops. "
                "For this plant part or crop, AgriVision provides visual image observations and preliminary agronomic guidance instead of forcing a leaf disease label."
            ),
            "source": "preliminary-assessment",
            "used_ai": False,
            "model": None,
            "error": None,
            "prompt": None,
        }

    model_predicted_crop = (
        image_result.get("crop")
        if has_image_output and model_confident and image_result
        else ("Unable to identify reliably" if has_image_output else None)
    )
    if selected_crop:
        crop_name: Optional[str] = selected_crop
        crop_basis = "Selected by you"
    elif image_prediction and model_confident and image_result and image_result.get("crop"):
        crop_name = image_result.get("crop")
        crop_basis = "Model prediction"
    elif auto_uncertain:
        crop_name = "Unable to identify reliably"
        crop_basis = "Model confidence too low to confirm crop"
    elif visual_review and visual_review.get("crop"):
        crop_name = visual_review.get("crop")
        crop_basis = "AI visual estimate"
    else:
        crop_name = None
        crop_basis = "Not identified"

    symptom_description = cleaned_symptoms or None

    observed_items: List[str] = []
    if visual_review and visual_review.get("observations"):
        observed_items.extend(visual_review["observations"])
    if primary_inspection and primary_inspection.get("observations"):
        for obs in primary_inspection["observations"]:
            if obs not in observed_items:
                observed_items.append(obs)
    if len(image_inspections) > 1:
        extra_lesions = sum(
            1 for insp in image_inspections[1:] if insp.get("lesion_region_count", 0) > 0
        )
        if extra_lesions:
            observed_items.append(
                f"Additional uploaded photos ({len(image_inspections)} total) also show dark or discolored surface areas in {extra_lesions} photo(s)."
            )

    if auto_uncertain:
        assessment_type = "Uncertain model result — preliminary visual assessment"
        visible_symptoms = "; ".join(observed_items) if observed_items else None
        confidence: Optional[float] = None
    elif image_prediction:
        assessment_type = "CNN diagnosis"
        visible_symptoms = "; ".join(observed_items) if observed_items else None
        confidence = float(image_result["confidence"])
    elif has_image_output and not crop_matches_model:
        assessment_type = "Model result does not match selected crop"
        visible_symptoms = "; ".join(observed_items) if observed_items else None
        confidence = None
    elif primary_image is not None:
        if visual_review:
            assessment_type = "Preliminary visual assessment (AI-assisted)"
        elif symptom_description:
            assessment_type = "Preliminary visual & symptom assessment"
        else:
            assessment_type = "Preliminary visual assessment"

        if observed_items:
            visible_symptoms = "; ".join(observed_items)
        else:
            visible_symptoms = (
                "Visible symptoms could not be clearly isolated in this image."
            )
        confidence = None
    else:
        assessment_type = "Symptom description only"
        visible_symptoms = (
            None if symptom_description else "No image or symptom description was provided."
        )
        confidence = None

    model_findings = (
        {
            "label": (
                "Unable to identify reliably"
                if not model_confident
                else (image_result.get("pretty_label") or image_result["label"])
            ),
            "candidate_label": image_result.get("pretty_label") or image_result["label"],
            "predicted_crop": image_result.get("crop"),
            "score": float(image_result["confidence"]),
            "is_confident": model_confident,
            "is_uncertain": not model_confident,
            "scope": (
                "Confidence is too low (or top candidates are too close) to identify the crop or disease reliably."
                if not model_confident
                else (
                    "The leaf model result disagrees with your selected crop; confirm the crop before relying on it."
                    if has_image_output and not crop_matches_model
                    else "Supported leaf-class prediction (not laboratory confirmation)."
                )
            ),
            "top_predictions": image_result.get("top_predictions", []),
        }
        if has_image_output
        else None
    )

    possible_causes, derived_cause_note = _derive_possible_causes(
        image_prediction=image_prediction,
        model_confident=model_confident,
        image_result=image_result,
        combined=combined,
        inspection=primary_inspection,
        symptom_result=symptom_result,
        symptom_description=symptom_description,
        category_key=eligibility["category_key"],
        crop_name=crop_name if crop_name != "Unable to identify reliably" else selected_crop,
        visual_review=visual_review,
    )

    if has_image_output and not crop_matches_model and model_confident:
        cause_note = (
            f"The leaf model predicted a different crop ('{image_result.get('crop')}') from "
            f"your selection ('{selected_crop}'). Please confirm which crop is pictured and "
            "assess again before acting on the model output."
        )
        possible_causes = []
    elif image_quality and min(image_quality["width"], image_quality["height"]) < 64:
        cause_note = "The photo is too small to assess clearly. Upload a closer, higher-resolution image."
    else:
        cause_note = derived_cause_note

    severity_info = _assess_severity(
        image_prediction=image_prediction,
        model_confident=model_confident,
        image_result=image_result,
        inspection=primary_inspection,
        symptom_result=symptom_result,
        symptom_description=symptom_description,
        has_primary_image=primary_image is not None,
    )

    next_steps = _build_next_steps(
        image_prediction=image_prediction and model_confident,
        image_result=image_result,
        category_key=eligibility["category_key"],
        causes=possible_causes,
        symptom_result=symptom_result,
    )
    recommendations = list(next_steps)

    if auto_uncertain:
        status = "Unable to identify reliably"
    elif image_prediction:
        status = "Supported model assessment"
    elif has_image_output and not crop_matches_model:
        status = "More information needed"
    elif primary_image is not None and (
        visual_review_error
        or (image_quality and min(image_quality["width"], image_quality["height"]) < 64)
    ):
        status = "More information needed"
    elif primary_image is not None:
        status = "Preliminary visual assessment"
    else:
        status = "Preliminary assessment"

    flow_steps = [
        {"stage": "1. Plant & Part ID", "status": "Completed"},
        {
            "stage": "2. Visual Scan",
            "status": "Completed" if primary_image is not None else "Skipped (no photo)",
        },
        {
            "stage": "3. Leaf Disease CNN",
            "status": (
                "Applied"
                if (image_prediction and model_confident)
                else "Low confidence"
                if (has_image_output and not model_confident)
                else "Disagreement"
                if (has_image_output and not crop_matches_model)
                else "Error"
                if (image_result and image_result.get("error"))
                else "Outside Scope"
                if primary_image is not None
                else "Skipped"
            ),
        },
        {
            "stage": "4. Symptom Text NLP",
            "status": "Applied" if (symptom_result and not symptom_result.get("error")) else "Optional (empty)",
        },
        {"stage": "5. Health Report", "status": status},
    ]

    plant_part_label = _format_plant_part_label(plant_part)
    assessment_date = datetime.now().strftime("%d %b %Y, %I:%M %p")

    assessment_report = {
        "crop": crop_name,
        "crop_basis": crop_basis,
        "user_selected_crop": selected_crop,
        "model_predicted_crop": model_predicted_crop,
        "plant_category": plant_category or "Not specified",
        "variety": (variety or "").strip() or None,
        "growth_stage": growth_stage if growth_stage and growth_stage != "Not specified" else None,
        "location": (location or "").strip() or None,
        "plant_part": plant_part_label,
        "visual_part_clue": primary_inspection.get("visual_part_clue") if primary_inspection else None,
        "segmentation_reliable": bool(primary_inspection.get("segmentation_reliable", False)) if primary_inspection else False,
        "assessment_date": assessment_date,
        "image_count": len(uploaded_images),
        "visible_symptoms": visible_symptoms,
        "observed_items": observed_items,
        "reported_symptoms": symptom_description,
        "observed_plant_parts": visual_review.get("plant_parts", []) if visual_review else [],
        "assessment_type": assessment_type,
        "status": status,
        "is_preliminary": not (image_prediction and model_confident),
        "model_findings": model_findings,
        "model_score": confidence,
        "model_used": image_result.get("model_used") if image_prediction and model_confident and image_result else None,
        "explanation_text": explanation.get("text"),
        "possible_causes": possible_causes,
        "cause_note": cause_note,
        "severity": severity_info,
        "next_steps": next_steps,
        "references": [],
        "image_quality": image_quality,
        "visual_signals": primary_inspection.get("signals") if primary_inspection else None,
        "annotated_image": annotated_image,
        "image_inspections": image_inspections,
        "flow_steps": flow_steps,
        "further_help": (
            "If spots continue spreading or multiple plants are affected, take clear close-ups of "
            "both sides of leaves, the affected fruit/stem, and the base of the plant near the soil. "
            "Share when symptoms began and recent watering/rainfall with a local agricultural extension "
            "officer, Krishi Vigyan Kendra (KVK), or plant pathology laboratory for confirmation."
        ),
        "preliminary_note": (
            "This assessment is preliminary and is not a laboratory-confirmed diagnosis."
            if not (image_prediction and model_confident)
            else None
        ),
        "visual_review_error": visual_review_error,
    }

    return {
        "image_result": image_result,
        "symptom_result": symptom_result,
        "combined": combined,
        "explanation": explanation,
        "recommendations": recommendations,
        "leaf_warning": leaf_warning,
        "eligibility": eligibility,
        "assessment_report": assessment_report,
    }


def generate_gradcam_explanation(
    image: Image.Image,
    target_label: Optional[str] = None,
    alpha: float = 0.45,
) -> Dict[str, Any]:
    """Generate Grad-CAM activation heatmap overlay for visual explainability on supported vision model."""
    try:
        from utils.gradcam import gradcam_overlay
        model, class_names, weights_path = get_cached_vision_model()
        scaled_img = resize_thumbnail(image, max_dim=800)
        tensor = crop_doctor.preprocess_image(scaled_img, device=crop_doctor.get_device())
        result = gradcam_overlay(
            model=model,
            input_tensor=tensor,
            class_names=class_names,
            target_label=target_label,
            alpha=alpha,
        )
        result["model_used"] = weights_path.name
        result["error"] = None
        return result
    except Exception as exc:
        logger.exception("Grad-CAM generation failed")
        return {"error": f"Grad-CAM generation failed: {type(exc).__name__}: {exc}"}
