"""
pages/1_Crop_Doctor.py
======================
Crop Doctor: Plant health assessment combining validated MobileNetV2 leaf disease
classification (14 crops / 38 leaf classes), local OpenCV visual observation analysis
for all plant parts, Random Forest symptom text classification, Grad-CAM visual
explainability, and a structured 7-section Plant Health Assessment report.
"""

from __future__ import annotations

import logging
from PIL import Image
import streamlit as st

from components.botanical_elements import (
    inject_botanical_theme,
    render_footer,
    render_page_header,
    render_section_title,
)
from components.cards import (
    render_alert_box,
    render_confidence_bar,
    render_metric_card,
)
from components.navigation import render_sidebar_status
from components.visualizations import (
    plot_diagnostic_flow,
    plot_severity_gauge,
    plot_top_predictions,
    plot_visual_observations_chart,
)

try:
    from modules.crop_doctor import (
        CROP_CATEGORIES,
        EXTENDED_AGRICULTURAL_CROPS,
        PLANT_PART_OPTIONS,
        VERIFIED_VISION_CROPS,
    )
except (ImportError, AttributeError):
    from services.crop_diagnosis import (
        CROP_CATEGORIES,
        EXTENDED_AGRICULTURAL_CROPS,
        PLANT_PART_OPTIONS,
        VERIFIED_VISION_CROPS,
    )

from services.crop_diagnosis import (
    check_diagnostic_eligibility,
    check_vision_model_status,
    generate_gradcam_explanation,
    get_model_setup_details,
    run_crop_diagnosis,
)
from utils.config import CONFIDENCE_THRESHOLD, MAX_UPLOAD_SIZE_BYTES, MAX_UPLOAD_SIZE_MB
from utils.gemini import is_configured as is_visual_review_configured
from utils.image_processing import load_image_safely, resize_thumbnail
from utils.validators import validate_image_upload

logger = logging.getLogger("agrivision.crop_doctor_page")

st.set_page_config(
    page_title="Crop Doctor · AgriVision",
    page_icon="🩺",
    layout="wide",
)

inject_botanical_theme()
render_sidebar_status()

render_page_header(
    eyebrow="Agricultural Diagnostic Intelligence · Multi-Category Support",
    title="Crop Doctor",
    description="Upload plant photos for leaf disease classification (on supported crops) or preliminary visual health assessment across fruits, vegetables, field crops, stems, roots, flowers, and whole plants.",
    icon="🩺",
)

# Concise single scope notice (Section 9)
st.markdown(
    """
    <div style="background:#FFFFFF;border:1px solid rgba(27,61,38,0.12);border-left:4px solid #2D5A27;border-radius:10px;padding:0.75rem 1rem;font-size:0.86rem;color:#2A2A26;margin-bottom:14px;">
        <b>Model Scope:</b> Automated disease classification is validated for <b>leaves</b> of 14 crops (Apple, Blueberry, Cherry, Corn/Maize, Grape, Orange/Citrus, Peach, Bell Pepper, Potato, Raspberry, Soybean, Squash, Strawberry, Tomato). All other crops and plant parts (fruit, vegetables, stems, roots, flowers, seeds, whole plants) receive pixel-based visual observations and preliminary agronomic guidance.
    </div>
    """,
    unsafe_allow_html=True,
)

# Category & Crop Options
CATEGORY_CHOICES = ["Auto-detect / All categories"] + list(CROP_CATEGORIES.keys())
SUPPORTED_CROP_LIST = ["Auto-detect from supported crops"] + list(VERIFIED_VISION_CROPS.keys())
ALL_CROP_OPTIONS = (
    SUPPORTED_CROP_LIST
    + ["────────── Extended Crops ──────────"]
    + EXTENDED_AGRICULTURAL_CROPS
)
PLANT_PART_CHOICES = ["Select plant part"] + PLANT_PART_OPTIONS
GROWTH_STAGE_OPTIONS = [
    "Not specified",
    "Seedling / Nursery",
    "Vegetative Growth",
    "Flowering",
    "Fruiting / Pod / Grain Filling",
    "Maturity / Harvest",
]

# Handle full form reset before widgets are instantiated
if st.session_state.pop("crop_doctor_reset_pending", False):
    st.session_state.crop_image = None
    st.session_state.crop_images = []
    st.session_state.crop_filename = None
    st.session_state.crop_filenames = []
    st.session_state.crop_file_sig = None
    st.session_state.crop_from_uploader = False
    st.session_state.plant_category = CATEGORY_CHOICES[0]
    st.session_state.plant_category_select = CATEGORY_CHOICES[0]
    st.session_state.plant_part = PLANT_PART_CHOICES[0]
    st.session_state.plant_part_select = PLANT_PART_CHOICES[0]
    st.session_state.selected_crop = SUPPORTED_CROP_LIST[0]
    st.session_state.crop_species_select = SUPPORTED_CROP_LIST[0]
    st.session_state.crop_variety_input = ""
    st.session_state.growth_stage_select = GROWTH_STAGE_OPTIONS[0]
    st.session_state.crop_location_input = ""
    st.session_state.symptom_text_input = ""
    st.session_state.uploader_nonce = st.session_state.get("uploader_nonce", 0) + 1
    st.session_state.diagnosis_result = None
    st.session_state.gradcam_result = None

# Session state initialization
for key, default in (
    ("crop_image", None),
    ("crop_images", []),
    ("crop_filename", None),
    ("crop_filenames", []),
    ("crop_file_sig", None),
    ("crop_from_uploader", False),
    ("uploader_nonce", 0),
    ("plant_category", CATEGORY_CHOICES[0]),
    ("plant_part", PLANT_PART_CHOICES[0]),
    ("selected_crop", SUPPORTED_CROP_LIST[0]),
    ("diagnosis_result", None),
    ("gradcam_result", None),
):
    if key not in st.session_state:
        st.session_state[key] = default

if "plant_category_select" not in st.session_state:
    st.session_state.plant_category_select = st.session_state.plant_category
if "plant_part_select" not in st.session_state:
    st.session_state.plant_part_select = (
        st.session_state.plant_part
        if st.session_state.plant_part in PLANT_PART_CHOICES
        else PLANT_PART_CHOICES[0]
    )

# Build dynamic crop choices based on chosen category
active_cat = st.session_state.get("plant_category_select", CATEGORY_CHOICES[0])
if active_cat in CROP_CATEGORIES:
    CROP_OPTIONS = ["Auto-detect from supported crops"] + CROP_CATEGORIES[active_cat]
else:
    CROP_OPTIONS = ALL_CROP_OPTIONS

if "crop_species_select" not in st.session_state:
    st.session_state.crop_species_select = (
        st.session_state.selected_crop
        if st.session_state.selected_crop in CROP_OPTIONS
        else CROP_OPTIONS[0]
    )
elif "──────" in str(st.session_state.crop_species_select):
    st.session_state.crop_species_select = "Other / General Crop"
elif st.session_state.crop_species_select not in CROP_OPTIONS:
    st.session_state.crop_species_select = CROP_OPTIONS[0]

# Main Workflow Layout
col_upload, col_preview = st.columns([1.15, 0.85], gap="large")

with col_upload:
    # Stage 1: Identify Your Plant
    st.markdown(
        """
        <div style="background:#FFFFFF;border:1px solid rgba(27,61,38,0.12);border-radius:14px;padding:1.2rem 1.4rem;box-shadow:0 4px 16px rgba(0,0,0,0.03);margin-bottom:12px;">
            <div style="font-family:'Playfair Display',Georgia,serif;font-style:italic;font-size:1.22rem;color:#1B3D26;margin-bottom:4px;">1. Identify Your Plant</div>
            <div style="font-size:0.85rem;color:#5E6057;">Select the plant part shown and crop species (or leave crop on Auto-detect). Optional details improve context.</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    col_part, col_crop = st.columns(2)
    with col_part:
        selected_part = st.selectbox(
            "Plant Part / Organ *",
            options=PLANT_PART_CHOICES,
            key="plant_part_select",
            help="Required: select the main plant part shown in your photo.",
        )
        if selected_part != st.session_state.plant_part:
            st.session_state.plant_part = selected_part
            st.session_state.diagnosis_result = None
            st.session_state.gradcam_result = None

    with col_crop:
        chosen_crop = st.selectbox(
            "Crop Species",
            options=CROP_OPTIONS,
            key="crop_species_select",
            help="Choose the crop manually or leave on Auto-detect.",
        )
        effective_crop = "Other / General Crop" if "──────" in chosen_crop else chosen_crop
        if effective_crop != st.session_state.selected_crop:
            st.session_state.selected_crop = effective_crop
            st.session_state.diagnosis_result = None
            st.session_state.gradcam_result = None

    col_cat, col_var = st.columns(2)
    with col_cat:
        selected_category = st.selectbox(
            "Plant Category (Optional)",
            options=CATEGORY_CHOICES,
            key="plant_category_select",
            help="Filter crops by Field Crops, Vegetables, or Fruits.",
        )
        if selected_category != st.session_state.plant_category:
            st.session_state.plant_category = selected_category

    with col_var:
        variety_input = st.text_input(
            "Specific Plant / Variety (Optional)",
            placeholder="e.g., Roma tomato, Alphonso, Kufri Jyoti",
            key="crop_variety_input",
        )

    with st.expander("Optional Context (Growth Stage & Location)", expanded=False):
        col_stage, col_loc = st.columns(2)
        with col_stage:
            growth_stage = st.selectbox(
                "Growth Stage",
                options=GROWTH_STAGE_OPTIONS,
                key="growth_stage_select",
            )
        with col_loc:
            location_input = st.text_input(
                "Location",
                placeholder="e.g., Pune, Maharashtra",
                key="crop_location_input",
            )

    # Check diagnostic eligibility & model readiness
    eligibility_check = check_diagnostic_eligibility(
        plant_part=st.session_state.plant_part,
        crop=st.session_state.selected_crop,
    )
    visual_review_available = (
        not eligibility_check["can_run_cnn"]
        and st.session_state.plant_part != PLANT_PART_CHOICES[0]
        and is_visual_review_configured()
    )

    model_ready, model_err = (
        check_vision_model_status()
        if eligibility_check["can_run_cnn"]
        else (False, None)
    )

    if not eligibility_check["can_run_cnn"]:
        if st.session_state.plant_part == PLANT_PART_CHOICES[0]:
            st.caption("Required: select the Plant Part / Organ shown in your photo.")
        else:
            st.caption("Preliminary visual assessment mode (outside leaf disease model scope). Symptom description is optional.")
    elif model_ready:
        st.markdown(
            """
            <div style="display:inline-flex;align-items:center;gap:6px;background:rgba(226,247,228,0.75);border:1px solid rgba(45,90,39,0.22);border-radius:6px;padding:3px 10px;font-size:0.82rem;font-weight:600;color:#1B3D26;margin:4px 0 10px 0;">
                <span style="color:#2D5A27;font-size:0.9rem;font-weight:700;">✓</span>
                <span>Leaf disease classifier ready</span>
            </div>
            """,
            unsafe_allow_html=True,
        )
    else:
        render_alert_box(
            f"Leaf vision model is unavailable: {model_err or 'Model weights could not be loaded.'}",
            tone="warn",
        )
        setup_info = get_model_setup_details()
        if setup_info.get("missing_files"):
            missing_lines = "; ".join(
                f"{item['file']} (run `{item['command']}`)"
                for item in setup_info["missing_files"]
            )
            st.caption(f"Missing model file(s): {missing_lines}")

    # Stage 2: Upload Plant Photo(s)
    st.markdown(
        f"""
        <div style="background:#FFFFFF;border:1px solid rgba(27,61,38,0.12);border-radius:14px;padding:1.2rem 1.4rem;box-shadow:0 4px 16px rgba(0,0,0,0.03);margin-top:6px;">
            <div style="font-family:'Playfair Display',Georgia,serif;font-style:italic;font-size:1.22rem;color:#1B3D26;margin-bottom:4px;">2. Upload Plant Photo(s)</div>
            <div style="font-size:0.85rem;color:#5E6057;">Upload one or more photos (leaf, fruit, vegetable body, stem, root, flower, seed, or whole plant · JPG, JPEG, PNG, WEBP · max {MAX_UPLOAD_SIZE_MB} MiB each).</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    uploaded_raw = st.file_uploader(
        "Choose plant image",
        type=["jpg", "jpeg", "png", "webp"],
        accept_multiple_files=True,
        key=f"crop_doctor_uploader_{st.session_state.uploader_nonce}",
        label_visibility="collapsed",
    )

    uploaded_files = (
        uploaded_raw
        if isinstance(uploaded_raw, list)
        else ([uploaded_raw] if uploaded_raw is not None else [])
    )

    upload_error: str | None = None
    if uploaded_files:
        new_sig = tuple(
            (
                getattr(f, "name", ""),
                getattr(f, "size", None),
                getattr(f, "file_id", None),
            )
            for f in uploaded_files
        )
        if st.session_state.crop_file_sig != new_sig or not st.session_state.crop_images:
            loaded_imgs: list[Image.Image] = []
            loaded_names: list[str] = []
            for f in uploaded_files:
                is_valid, err_msg = validate_image_upload(f)
                if not is_valid:
                    upload_error = f"{getattr(f, 'name', 'File')}: {err_msg}"
                    break
                raw_bytes = f.getvalue()
                if not raw_bytes:
                    upload_error = f"{getattr(f, 'name', 'File')}: Uploaded image file is empty."
                    break
                if len(raw_bytes) > MAX_UPLOAD_SIZE_BYTES:
                    upload_error = f"{getattr(f, 'name', 'File')}: Image size exceeds {MAX_UPLOAD_SIZE_MB} MiB limit."
                    break
                pil_img, load_err = load_image_safely(raw_bytes)
                if load_err or pil_img is None:
                    upload_error = f"{getattr(f, 'name', 'File')}: {load_err or 'Unable to decode image.'}"
                    break
                loaded_imgs.append(pil_img)
                loaded_names.append(getattr(f, "name", "Uploaded image"))

            if upload_error:
                st.session_state.crop_image = None
                st.session_state.crop_images = []
                st.session_state.crop_filename = None
                st.session_state.crop_filenames = []
                st.session_state.crop_file_sig = None
                st.session_state.crop_from_uploader = False
                st.session_state.diagnosis_result = None
                st.session_state.gradcam_result = None
                render_alert_box(upload_error, tone="danger")
            else:
                st.session_state.crop_images = loaded_imgs
                st.session_state.crop_filenames = loaded_names
                st.session_state.crop_image = loaded_imgs[0]
                st.session_state.crop_filename = loaded_names[0]
                st.session_state.crop_file_sig = new_sig
                st.session_state.crop_from_uploader = True
                st.session_state.diagnosis_result = None
                st.session_state.gradcam_result = None
    elif st.session_state.crop_from_uploader:
        st.session_state.crop_image = None
        st.session_state.crop_images = []
        st.session_state.crop_filename = None
        st.session_state.crop_filenames = []
        st.session_state.crop_file_sig = None
        st.session_state.crop_from_uploader = False
        st.session_state.diagnosis_result = None
        st.session_state.gradcam_result = None

    # Sync single-image session state overrides (e.g. programmatic tests)
    active_images: list[Image.Image] = (
        list(st.session_state.crop_images)
        if st.session_state.crop_images
        else ([st.session_state.crop_image] if st.session_state.crop_image is not None else [])
    )
    active_filenames: list[str] = (
        list(st.session_state.crop_filenames)
        if st.session_state.crop_filenames
        else ([st.session_state.crop_filename or "Uploaded Image"] if active_images else [])
    )

    st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)

    # Stage 3: Symptom text input (optional)
    st.markdown(
        """
        <div style="background:#FFFFFF;border:1px solid rgba(27,61,38,0.12);border-radius:14px;padding:1.2rem 1.4rem;box-shadow:0 4px 16px rgba(0,0,0,0.03);">
            <div style="font-family:'Playfair Display',Georgia,serif;font-style:italic;font-size:1.22rem;color:#1B3D26;margin-bottom:4px;">3. Describe Visible Symptoms (Optional)</div>
            <div style="font-size:0.85rem;color:#5E6057;">Mention noticeable traits such as dark spots, sunken fruit marks, yellowing, wilting, curling, or insect damage.</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    symptom_text = st.text_area(
        "Field symptoms",
        placeholder="e.g., Dark sunken patches on ripening tomato fruit and yellowing/damaged lower leaves.",
        height=95,
        key="symptom_text_input",
        label_visibility="collapsed",
    )

    use_ai_visual_review = False
    if (
        active_images
        and st.session_state.plant_part != PLANT_PART_CHOICES[0]
        and not eligibility_check["can_run_cnn"]
        and visual_review_available
    ):
        use_ai_visual_review = st.checkbox(
            "Optional AI photo review (sends photo for visible-feature description only)",
            value=False,
            help="Requests only visible surface descriptions. Not a confirmed diagnosis.",
        )

    plant_part_selected = st.session_state.plant_part != PLANT_PART_CHOICES[0]
    has_valid_image = bool(active_images) and upload_error is None
    has_symptoms = bool((symptom_text or "").strip())

    if not upload_error:
        if not plant_part_selected and (has_valid_image or has_symptoms):
            render_alert_box(
                "Please select a Plant Part / Organ above before running the assessment.",
                tone="warn",
            )
        elif not has_valid_image and not has_symptoms:
            st.caption(
                "Upload a plant photo (or enter symptoms) and select a Plant Part / Organ to enable assessment."
            )

    disable_assess = (
        bool(upload_error)
        or not plant_part_selected
        or not (has_valid_image or has_symptoms)
    )

    col_btn1, col_btn2 = st.columns([1.5, 1])
    with col_btn1:
        run_btn = st.button(
            "🩺 Assess Plant Photo",
            type="primary",
            use_container_width=True,
            disabled=disable_assess,
        )
    with col_btn2:
        if st.button("↺ Reset All", use_container_width=True):
            st.session_state.crop_doctor_reset_pending = True
            st.rerun()

# Stage 4: Review Image & Detection Preview
with col_preview:
    part_name_short = (
        "Plant"
        if st.session_state.plant_part == PLANT_PART_CHOICES[0]
        else st.session_state.plant_part.split(" ", 1)[-1].split("/")[0].strip()
    )
    if active_images:
        img_w, img_h = active_images[0].size
        count_badge = f" · {len(active_images)} photos" if len(active_images) > 1 else ""
        st.markdown(
            f"""
            <div style="background:#FFFFFF;border:1px solid rgba(27,61,38,0.12);border-radius:14px;padding:1.1rem 1.3rem;box-shadow:0 4px 16px rgba(0,0,0,0.03);margin-bottom:10px;">
                <div style="font-family:'Playfair Display',Georgia,serif;font-style:italic;font-size:1.22rem;color:#1B3D26;margin-bottom:2px;">Image Preview{count_badge}</div>
                <div style="font-size:0.83rem;color:#5E6057;">Primary: <b>{active_filenames[0]}</b> · {img_w} × {img_h} px · {st.session_state.plant_part}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.image(
            resize_thumbnail(active_images[0], max_dim=640),
            use_container_width=True,
        )
        if len(active_images) > 1:
            thumb_cols = st.columns(min(4, len(active_images) - 1))
            for idx, (extra_img, extra_name) in enumerate(zip(active_images[1:], active_filenames[1:])):
                with thumb_cols[idx % len(thumb_cols)]:
                    st.image(
                        resize_thumbnail(extra_img, max_dim=280),
                        caption=extra_name,
                        use_container_width=True,
                    )
    else:
        icon_map = {
            "leaf": "🍃",
            "fruit": "🍎",
            "vegetable": "🥔",
            "stem": "🌿",
            "root": "🌱",
            "flower": "🌼",
            "seed": "🌾",
            "whole": "🪴",
        }
        chosen_icon = "🌿"
        for k, v in icon_map.items():
            if k in st.session_state.plant_part.lower():
                chosen_icon = v
                break
        st.markdown(
            f"""
            <div style="background:#FFFFFF;border:1px solid rgba(27,61,38,0.12);border-radius:14px;padding:1.4rem;box-shadow:0 4px 16px rgba(0,0,0,0.03);">
                <div style="font-family:'Playfair Display',Georgia,serif;font-style:italic;font-size:1.22rem;color:#1B3D26;margin-bottom:12px;">{part_name_short} Preview</div>
                <div style="border:1.5px dashed rgba(27,61,38,0.18);border-radius:10px;padding:2.4rem 1rem;background:rgba(247,245,238,0.55);text-align:center;">
                    <div style="font-size:2.1rem;margin-bottom:6px;line-height:1;">{chosen_icon}</div>
                    <div style="font-weight:600;font-size:0.95rem;color:#1B3D26;margin-bottom:4px;">No Plant Photo Uploaded Yet</div>
                    <div style="font-size:0.84rem;color:#5E6057;">Upload JPG, PNG, or WEBP photos on the left to preview and assess.</div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

# Stage 5: Run Assessment
if run_btn:
    if upload_error:
        render_alert_box(upload_error, tone="danger")
    elif not plant_part_selected:
        render_alert_box("Please select a Plant Part / Organ before running the assessment.", tone="warn")
    elif not active_images and not has_symptoms:
        render_alert_box("Please upload an image or describe visible symptoms to run assessment.", tone="warn")
    else:
        with st.spinner("Analyzing plant photo(s) and preparing your Plant Health Assessment..."):
            try:
                res = run_crop_diagnosis(
                    image=active_images[0] if active_images else None,
                    images=active_images,
                    symptom_text=symptom_text,
                    plant_part=st.session_state.plant_part,
                    crop=st.session_state.selected_crop,
                    use_ai_visual_review=use_ai_visual_review,
                    plant_category=st.session_state.plant_category,
                    variety=variety_input,
                    growth_stage=growth_stage,
                    location=location_input,
                )
                st.session_state.diagnosis_result = res
                st.session_state.gradcam_result = None
            except Exception as exc:
                logger.exception("Crop Doctor assessment failed")
                render_alert_box(f"Assessment failed: {exc}", tone="danger")

# Stage 6: Client-Friendly 7-Section Crop Doctor Report
diag = st.session_state.diagnosis_result
if diag is not None and diag.get("assessment_report"):
    report = diag["assessment_report"]
    img_res = diag.get("image_result")
    symp_res = diag.get("symptom_result")
    combined = diag.get("combined", {})

    render_section_title("Crop Doctor — Plant Health Assessment", icon="🌿")

    if img_res and img_res.get("error"):
        render_alert_box(
            f"Leaf image classification failed: {img_res['error']}",
            tone="danger",
        )
    if diag.get("leaf_warning"):
        render_alert_box(diag["leaf_warning"], tone="warn")
    if report.get("visual_review_error"):
        render_alert_box(
            "Optional AI photo review could not be reached; local image observations are shown below.",
            tone="warn",
        )

    # 1. Assessment Overview
    st.markdown("### 1. Assessment Overview")
    sev_info = report.get("severity") or {}
    sev_level = sev_info.get("level", "Unable to assess reliably")
    sev_color = (
        "#166534" if sev_level == "No visible abnormalities detected"
        else "#4A7C59" if sev_level == "Visible abnormalities detected"
        else "#D97706" if sev_level == "Possible moderate damage"
        else "#B91C1C" if sev_level == "Extensive visible damage"
        else "#5E6057"
    )

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        render_metric_card(
            label="Crop",
            value=report.get("crop") or "Not identified",
            subtext=report.get("crop_basis") or "Context",
            border_color="#1B3D26",
        )
    with k2:
        render_metric_card(
            label="Plant Part",
            value=report.get("plant_part") or "Not selected",
            subtext=report.get("visual_part_clue") or "Submitted specimen",
            border_color="#2D5A27",
        )
    with k3:
        render_metric_card(
            label="Assessment Status",
            value=report.get("status") or "Assessment",
            subtext=report.get("assessment_type") or "",
            border_color="#1B3D26" if not report.get("is_preliminary") else "#D97706",
        )
    with k4:
        render_metric_card(
            label="Severity",
            value=sev_level,
            subtext="Preliminary visual & model synthesis" if report.get("is_preliminary") else "Model & visual synthesis",
            border_color=sev_color,
        )

    meta_parts = [f"**Assessment date:** {report.get('assessment_date')}"]
    if report.get("user_selected_crop"):
        meta_parts.append(f"**Your selected crop:** {report['user_selected_crop']}")
    if report.get("model_predicted_crop"):
        meta_parts.append(f"**Leaf model crop:** {report['model_predicted_crop']}")
    if report.get("variety"):
        meta_parts.append(f"**Variety:** {report['variety']}")
    if report.get("growth_stage"):
        meta_parts.append(f"**Growth stage:** {report['growth_stage']}")
    if report.get("location"):
        meta_parts.append(f"**Location:** {report['location']}")
    if report.get("model_used"):
        meta_parts.append(f"**Leaf model:** {report['model_used']}")
    st.markdown(" · ".join(meta_parts))

    if sev_info.get("reason"):
        st.write(f"**Severity basis:** {sev_info['reason']}")
    if sev_info.get("limitations"):
        st.caption(f"Assessment limitations: {sev_info['limitations']}")

    sev_fig = plot_severity_gauge(sev_level)
    if sev_fig is not None:
        st.plotly_chart(sev_fig, use_container_width=True)

    # 2. What We Detected
    st.markdown("### 2. What We Detected")
    obs_col1, obs_col2 = st.columns([1.1, 0.9], gap="medium")
    with obs_col1:
        observed_items = report.get("observed_items") or []
        if observed_items:
            for item in observed_items:
                st.write(f"- {item}")
        elif report.get("visible_symptoms"):
            st.write(report["visible_symptoms"])

        if report.get("reported_symptoms"):
            st.write(f"**You described:** {report['reported_symptoms']}")

        if report.get("observed_plant_parts"):
            st.write("**Visible plant parts:** " + ", ".join(report["observed_plant_parts"]))

        iq = report.get("image_quality")
        if iq:
            if iq.get("issues"):
                st.caption("Photo quality note: " + " ".join(iq["issues"]))
            st.caption(f"Image resolution inspected: {iq['width']} × {iq['height']} px")

    with obs_col2:
        vis_fig = plot_visual_observations_chart(report.get("visual_signals") or {})
        if vis_fig is not None:
            st.plotly_chart(vis_fig, use_container_width=True)

    # 3. Model Findings
    st.markdown("### 3. Model Findings")
    model_findings = report.get("model_findings")
    if model_findings and not report.get("is_preliminary"):
        ai_col1, ai_col2 = st.columns([1.05, 0.95], gap="medium")
        with ai_col1:
            st.markdown(
                f"""
                <div style="background:#FFFFFF;border:1px solid rgba(27,61,38,0.12);border-left:4px solid #1B3D26;border-radius:12px;padding:1.2rem;box-shadow:0 3px 12px rgba(0,0,0,0.03);">
                    <div style="font-size:0.78rem;text-transform:uppercase;letter-spacing:0.06em;color:#2D5A27;font-weight:700;margin-bottom:4px;">Model Prediction (Preliminary — Leaf Classifier)</div>
                    <div style="font-size:1.2rem;font-weight:700;color:#1B3D26;margin-bottom:6px;">{model_findings['label']}</div>
                    <div style="font-size:0.9rem;color:#2A2A26;margin-bottom:8px;"><b>Model output score:</b> {model_findings['score'] * 100:.1f}% <span style="color:#5E6057;">({model_findings.get('scope', 'not laboratory confirmation')})</span></div>
                    <p style="font-size:0.93rem;line-height:1.55;color:#1C241B;margin:0;">{report.get('explanation_text') or ''}</p>
                </div>
                """,
                unsafe_allow_html=True,
            )
            render_confidence_bar(model_findings["score"], threshold=CONFIDENCE_THRESHOLD)
            if combined.get("disagreement_note"):
                render_alert_box(combined["disagreement_note"], tone="warn")
        with ai_col2:
            if model_findings.get("top_predictions"):
                st.plotly_chart(
                    plot_top_predictions(model_findings["top_predictions"]),
                    use_container_width=True,
                )
    elif model_findings and model_findings.get("is_uncertain"):
        ai_col1, ai_col2 = st.columns([1.05, 0.95], gap="medium")
        with ai_col1:
            render_alert_box(
                f"Unable to identify reliably: the leaf model's top score ({model_findings['score'] * 100:.1f}% for {model_findings.get('candidate_label')}) is below the {CONFIDENCE_THRESHOLD * 100:.0f}% reliability threshold or too close to alternative candidates. Do not treat this as a confirmed crop or disease.",
                tone="warn",
            )
            st.caption(model_findings.get("scope", ""))
        with ai_col2:
            if model_findings.get("top_predictions"):
                st.plotly_chart(
                    plot_top_predictions(model_findings["top_predictions"]),
                    use_container_width=True,
                )
    elif model_findings and report.get("is_preliminary"):
        ai_col1, ai_col2 = st.columns([1.05, 0.95], gap="medium")
        with ai_col1:
            render_alert_box(
                f"Crop mismatch: {report.get('cause_note')}",
                tone="warn",
            )
            st.write(
                f"**Your selected crop:** {report.get('user_selected_crop')} · "
                f"**Leaf model candidate:** {model_findings.get('candidate_label')} "
                f"({model_findings['score'] * 100:.1f}% model score)"
            )
        with ai_col2:
            if model_findings.get("top_predictions"):
                st.plotly_chart(
                    plot_top_predictions(model_findings["top_predictions"]),
                    use_container_width=True,
                )
    else:
        st.markdown(
            f"""
            <div style="background:#FFFDF7;border:1px solid #FDE68A;border-left:4px solid #D97706;border-radius:12px;padding:1.1rem 1.3rem;margin-bottom:10px;">
                <div style="font-size:0.78rem;text-transform:uppercase;letter-spacing:0.06em;color:#92400E;font-weight:700;margin-bottom:4px;">Preliminary Visual Inference (Outside Leaf Classifier Scope)</div>
                <p style="font-size:0.93rem;line-height:1.55;color:#2A2A26;margin:0;">{report.get('explanation_text')}</p>
            </div>
            """,
            unsafe_allow_html=True,
        )

    if symp_res and not symp_res.get("error"):
        with st.expander("User-described symptom classifier indicator (text only)"):
            st.write(
                f"**Text indicator:** {symp_res.get('pretty_label')} "
                f"({symp_res.get('confidence', 0.0) * 100:.1f}% text model score)"
            )
            st.caption(
                "Derived only from your written symptom note—not an image diagnosis or confirmed cause."
            )

    if (
        active_images
        and img_res
        and not img_res.get("error")
        and not report.get("is_preliminary")
    ):
        with st.expander("View leaf model visual focus (Grad-CAM)"):
            cam_alpha = st.slider(
                "Heatmap intensity",
                min_value=0.1,
                max_value=0.9,
                value=0.45,
                step=0.05,
            )
            if st.button("Generate visual explanation"):
                with st.spinner("Creating visual explanation..."):
                    st.session_state.gradcam_result = generate_gradcam_explanation(
                        image=active_images[0],
                        target_label=img_res.get("label"),
                        alpha=cam_alpha,
                    )
            gc = st.session_state.gradcam_result
            if gc and gc.get("error"):
                render_alert_box(gc["error"], tone="warn")
            elif gc:
                cam_cols = st.columns(3)
                for col, key, caption in zip(
                    cam_cols,
                    ("original_image", "heatmap_image", "overlay_image"),
                    ("Original photo", "Activation heatmap", "Overlay"),
                ):
                    with col:
                        st.image(gc[key], caption=caption, use_container_width=True)

    # 4. Visual Evidence
    if active_images:
        st.markdown("### 4. Visual Evidence")
        annotated_img = report.get("annotated_image")
        if annotated_img is not None and report.get("segmentation_reliable"):
            ev_col1, ev_col2 = st.columns(2, gap="medium")
            with ev_col1:
                st.image(
                    resize_thumbnail(active_images[0], max_dim=640),
                    caption=f"Original uploaded image ({active_filenames[0]})",
                    use_container_width=True,
                )
            with ev_col2:
                st.image(
                    annotated_img,
                    caption="Detected affected regions inside segmented plant (visual cues only)",
                    use_container_width=True,
                )
        else:
            st.image(
                resize_thumbnail(active_images[0], max_dim=640),
                caption=(
                    f"Original uploaded image ({active_filenames[0]}) — shown without region boxes "
                    + (
                        "because plant segmentation was unreliable."
                        if not report.get("segmentation_reliable")
                        else "because no distinct localized spot or yellowing boxes were detected."
                    )
                ),
                use_container_width=False,
            )

    # 5. Possible Causes
    st.markdown("### 5. Possible Causes")
    causes = report.get("possible_causes") or []
    if causes:
        for cause in causes:
            st.markdown(
                f"- **{cause['name']}** *({cause['likelihood']})* — {cause['why_it_may_fit']}"
            )
        if report.get("cause_note"):
            st.caption(report["cause_note"])
    else:
        st.write(report.get("cause_note") or "Not enough symptom evidence to suggest specific causes.")

    # 6. Recommended Actions
    st.markdown("### 6. Recommended Actions")
    for step in report.get("next_steps") or []:
        st.write(f"- {step}")

    # 7. When to Seek Expert Help
    st.markdown("### 7. When to Seek Expert Help")
    st.write(report.get("further_help"))
    if report.get("preliminary_note"):
        st.caption(report["preliminary_note"])

    flow_fig = plot_diagnostic_flow(report.get("flow_steps") or [])
    if flow_fig is not None:
        with st.expander("View Assessment Process Flow"):
            st.plotly_chart(flow_fig, use_container_width=True)

render_footer()
