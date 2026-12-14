import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image
from streamlit.testing.v1 import AppTest

from services import crop_diagnosis
from utils.config import MAX_UPLOAD_SIZE_BYTES
from utils.validators import validate_image_upload


SAMPLE_TOMATO_LEAF = Path("data/sample_images/sample_tomato_early_blight.jpg")


def _open_crop_doctor_page() -> AppTest:
    at = AppTest.from_file("app.py", default_timeout=30).run()
    at.switch_page("pages/1_Crop_Doctor.py").run()
    return at


def _get_button(at: AppTest, label_substring: str):
    for btn in at.button:
        if label_substring in btn.label:
            return btn
    raise AssertionError(f"Button containing {label_substring!r} not found.")


def _all_markdown_text(at: AppTest) -> str:
    return "\n".join(md.value for md in at.markdown)


class CropDoctorFormTests(unittest.TestCase):
    def test_upload_validation_checks_format_and_size(self):
        ok, err = validate_image_upload(
            SimpleNamespace(name="leaf.jpg", type="image/jpeg", size=1024)
        )
        self.assertTrue(ok)
        self.assertIsNone(err)

        bad_ext, err = validate_image_upload(
            SimpleNamespace(name="notes.txt", type="text/plain", size=100)
        )
        self.assertFalse(bad_ext)
        self.assertIn("Unsupported file format", err)

        bad_mime, err = validate_image_upload(
            SimpleNamespace(name="leaf.png", type="image/svg+xml", size=100)
        )
        self.assertFalse(bad_mime)
        self.assertIn("Unsupported file format", err)

        empty_file, err = validate_image_upload(
            SimpleNamespace(name="leaf.png", type="image/png", size=0)
        )
        self.assertFalse(empty_file)
        self.assertIn("empty", err.lower())

        too_big, err = validate_image_upload(
            SimpleNamespace(
                name="leaf.webp",
                type="image/webp",
                size=MAX_UPLOAD_SIZE_BYTES + 1,
            )
        )
        self.assertFalse(too_big)
        self.assertIn("exceeds", err.lower())

    def test_corn_maize_alias_matches_cnn_display_name(self):
        self.assertTrue(crop_diagnosis._crop_names_match("Corn (Maize)", "Maize (Corn)"))
        self.assertTrue(crop_diagnosis._crop_names_match("Tomato", "Tomato"))
        self.assertFalse(crop_diagnosis._crop_names_match("Tomato", "Potato"))

    def test_missing_plant_part_shows_validation_message_and_disables_button(self):
        at = _open_crop_doctor_page()
        at.session_state["crop_image"] = Image.open(SAMPLE_TOMATO_LEAF).convert("RGB")
        at.session_state["crop_filename"] = SAMPLE_TOMATO_LEAF.name
        at.run()

        self.assertEqual(list(at.exception), [])
        assess_btn = _get_button(at, "Assess Plant Photo")
        self.assertTrue(assess_btn.disabled)
        self.assertIn("Please select a Plant Part / Organ", _all_markdown_text(at))

    def test_supported_leaf_auto_detect_without_symptoms_enables_and_assesses(self):
        at = _open_crop_doctor_page()
        at.session_state["crop_image"] = Image.open(SAMPLE_TOMATO_LEAF).convert("RGB")
        at.session_state["crop_filename"] = SAMPLE_TOMATO_LEAF.name
        at.run()

        part_select = next(s for s in at.selectbox if "Plant Part / Organ" in s.label)
        part_select.select("🍃 Leaf / Foliage").run()

        self.assertEqual(list(at.exception), [])
        assess_btn = _get_button(at, "Assess Plant Photo")
        self.assertFalse(assess_btn.disabled)

        assess_btn.click().run()
        self.assertEqual(list(at.exception), [])
        report = at.session_state["diagnosis_result"]["assessment_report"]
        self.assertEqual(report["assessment_type"], "CNN diagnosis")
        self.assertEqual(report["crop"], "Tomato")
        self.assertIsNotNone(report["model_score"])

    def test_manual_crop_selection_and_unsupported_fruit_workflow(self):
        at = _open_crop_doctor_page()
        at.session_state["crop_image"] = Image.new("RGB", (256, 256), (180, 40, 30))
        at.session_state["crop_filename"] = "tomato_fruit.jpg"
        at.run()

        part_select = next(s for s in at.selectbox if "Plant Part / Organ" in s.label)
        part_select.select("🍎 Fruit").run()
        crop_select = next(s for s in at.selectbox if "Crop Species" in s.label)
        crop_select.select("Tomato").run()

        assess_btn = _get_button(at, "Assess Plant Photo")
        self.assertFalse(assess_btn.disabled)

        assess_btn.click().run()
        self.assertEqual(list(at.exception), [])
        diag = at.session_state["diagnosis_result"]
        self.assertIsNone(diag["image_result"])
        report = diag["assessment_report"]
        self.assertEqual(report["crop"], "Tomato")
        self.assertEqual(report["plant_part"], "Fruit")
        self.assertIsNone(report["model_score"])

        # Reset button clears state cleanly
        reset_btn = _get_button(at, "Reset All")
        reset_btn.click().run()
        self.assertIsNone(at.session_state["crop_image"])
        self.assertEqual(at.session_state["plant_part"], "Select plant part")

    def test_divider_crop_selection_maps_to_general_crop(self):
        at = _open_crop_doctor_page()
        at.session_state["crop_image"] = Image.new("RGB", (128, 128), "green")
        at.session_state["crop_filename"] = "leaf.jpg"
        at.run()

        part_select = next(s for s in at.selectbox if "Plant Part / Organ" in s.label)
        part_select.select("🍃 Leaf / Foliage").run()
        crop_select = next(s for s in at.selectbox if "Crop Species" in s.label)
        crop_select.select("────────── Extended Crops ──────────").run()

        self.assertEqual(list(at.exception), [])
        self.assertEqual(at.session_state["selected_crop"], "Other / General Crop")
        self.assertFalse(_get_button(at, "Assess Plant Photo").disabled)

    def test_model_load_and_classification_error_displayed_without_disabling_button(self):
        at = _open_crop_doctor_page()
        at.session_state["crop_image"] = Image.open(SAMPLE_TOMATO_LEAF).convert("RGB")
        at.session_state["crop_filename"] = SAMPLE_TOMATO_LEAF.name
        at.run()

        with (
            patch(
                "services.crop_diagnosis.check_vision_model_status",
                return_value=(False, "Simulated weight file missing"),
            ),
            patch(
                "services.crop_diagnosis.get_cached_vision_model",
                side_effect=FileNotFoundError("Simulated weight file missing"),
            ),
        ):
            part_select = next(s for s in at.selectbox if "Plant Part / Organ" in s.label)
            part_select.select("🍃 Leaf / Foliage").run()

            self.assertIn("Simulated weight file missing", _all_markdown_text(at))
            assess_btn = _get_button(at, "Assess Plant Photo")
            self.assertFalse(assess_btn.disabled)

            assess_btn.click().run()
            self.assertEqual(list(at.exception), [])
            self.assertIn("Simulated weight file missing", _all_markdown_text(at))

    def test_symptom_only_with_plant_part_enables_assessment(self):
        at = _open_crop_doctor_page()
        part_select = next(s for s in at.selectbox if "Plant Part / Organ" in s.label)
        part_select.select("🍃 Leaf / Foliage").run()

        symptom_area = next(t for t in at.text_area if "Field symptoms" in t.label)
        symptom_area.input("Yellow spots and curling on lower leaves").run()

        assess_btn = _get_button(at, "Assess Plant Photo")
        self.assertFalse(assess_btn.disabled)
        assess_btn.click().run()

        self.assertEqual(list(at.exception), [])
        report = at.session_state["diagnosis_result"]["assessment_report"]
        self.assertEqual(report["assessment_type"], "Symptom description only")
        self.assertEqual(report["reported_symptoms"], "Yellow spots and curling on lower leaves")

    def test_manual_corn_maize_selection_runs_cnn_without_crop_mismatch(self):
        image = Image.new("RGB", (128, 128), "green")
        prediction = {
            "label": "Corn_(maize)___Common_rust_",
            "pretty_label": "Maize (Corn) - Common rust",
            "crop": "Maize (Corn)",
            "confidence": 0.88,
            "category": "fungal",
            "error": None,
        }
        with (
            patch.object(
                crop_diagnosis,
                "get_cached_vision_model",
                return_value=(object(), ["Corn_(maize)___Common_rust_"], Path("weights.pth")),
            ),
            patch.object(
                crop_diagnosis.crop_doctor,
                "predict_from_image",
                return_value=prediction,
            ),
        ):
            result = crop_diagnosis.run_crop_diagnosis(
                image=image,
                plant_part="🍃 Leaf / Foliage",
                crop="Corn (Maize)",
            )

        report = result["assessment_report"]
        self.assertEqual(report["assessment_type"], "CNN diagnosis")
        self.assertEqual(report["status"], "Supported model assessment")
        self.assertEqual(report["crop"], "Corn (Maize)")
        self.assertEqual(report["model_score"], 0.88)

    def test_invalid_uploaded_file_clears_previous_image_and_disables_button(self):
        import io

        buf = io.BytesIO()
        Image.new("RGB", (128, 128), "green").save(buf, format="JPEG")
        valid_upload = SimpleNamespace(
            name="leaf.jpg",
            type="image/jpeg",
            size=len(buf.getvalue()),
            file_id="id-1",
            getvalue=lambda data=buf.getvalue(): data,
        )
        invalid_upload = SimpleNamespace(
            name="notes.txt",
            type="text/plain",
            size=20,
            file_id="id-2",
            getvalue=lambda: b"not an image",
        )

        with patch("streamlit.file_uploader", return_value=valid_upload):
            at = _open_crop_doctor_page()
            part_select = next(s for s in at.selectbox if "Plant Part / Organ" in s.label)
            part_select.select("🍃 Leaf / Foliage").run()
            self.assertIsNotNone(at.session_state["crop_image"])
            self.assertFalse(_get_button(at, "Assess Plant Photo").disabled)

        with patch("streamlit.file_uploader", return_value=invalid_upload):
            at.run()
            self.assertIsNone(at.session_state["crop_image"])
            self.assertTrue(_get_button(at, "Assess Plant Photo").disabled)
            self.assertIn("Unsupported file format", _all_markdown_text(at))

    def test_healthy_leaf_and_sequential_upload_clears_stale_result(self):
        healthy_path = Path("data/sample_images/sample_tomato_healthy.jpg")
        at = _open_crop_doctor_page()
        at.session_state["crop_image"] = Image.open(healthy_path).convert("RGB")
        at.session_state["crop_filename"] = healthy_path.name
        at.run()

        part_select = next(s for s in at.selectbox if "Plant Part / Organ" in s.label)
        part_select.select("🍃 Leaf / Foliage").run()
        _get_button(at, "Assess Plant Photo").click().run()

        self.assertEqual(list(at.exception), [])
        report = at.session_state["diagnosis_result"]["assessment_report"]
        self.assertEqual(report["assessment_type"], "CNN diagnosis")
        self.assertEqual(report["crop"], "Tomato")
        self.assertEqual(report["severity"]["level"], "No visible abnormalities detected")
        self.assertEqual(report["possible_causes"], [])

        # Sequential switch to Fruit clears stale diagnosis_result
        part_select = next(s for s in at.selectbox if "Plant Part / Organ" in s.label)
        part_select.select("🍎 Fruit").run()
        self.assertIsNone(at.session_state["diagnosis_result"])

    def test_tomato_fruit_with_lesions_and_extended_categories_produce_structured_report(self):
        from PIL import ImageDraw

        # Tomato fruit with visible dark sunken-looking lesions + green leaf
        fruit_lesion_img = Image.new("RGB", (256, 256), (235, 235, 235))
        draw = ImageDraw.Draw(fruit_lesion_img)
        draw.polygon([(20, 40), (95, 25), (105, 95), (30, 110)], fill=(55, 130, 45))
        draw.ellipse([70, 60, 215, 210], fill=(205, 38, 28))
        draw.ellipse([110, 125, 165, 175], fill=(42, 24, 18))
        draw.ellipse([160, 95, 188, 122], fill=(55, 30, 20))

        at = _open_crop_doctor_page()
        at.session_state["crop_image"] = fruit_lesion_img
        at.session_state["crop_filename"] = "tomato_fruit_lesions.jpg"
        at.run()

        part_select = next(s for s in at.selectbox if "Plant Part / Organ" in s.label)
        part_select.select("🍎 Fruit").run()
        crop_select = next(s for s in at.selectbox if "Crop Species" in s.label)
        crop_select.select("Tomato").run()
        _get_button(at, "Assess Plant Photo").click().run()

        self.assertEqual(list(at.exception), [])
        report = at.session_state["diagnosis_result"]["assessment_report"]
        self.assertTrue(report["is_preliminary"])
        self.assertIsNone(report["model_score"])
        self.assertIsNotNone(report["annotated_image"])
        self.assertTrue(report["possible_causes"])
        self.assertIn(
            report["severity"]["level"],
            ("Visible abnormalities detected", "Possible moderate damage", "Extensive visible damage"),
        )
        md_text = _all_markdown_text(at)
        for heading in (
            "1. Assessment Overview",
            "2. What We Detected",
            "3. Model Findings",
            "4. Visual Evidence",
            "5. Possible Causes",
            "6. Recommended Actions",
            "7. When to Seek Expert Help",
        ):
            self.assertIn(heading, md_text)

        # Verify Potato tuber, damaged vegetable, damaged fruit, whole plant, and multi-image
        for part, crop_name in (
            ("🥔 Vegetable body", "Potato"),
            ("🥔 Vegetable body", "Cucumber"),
            ("🍎 Fruit", "Mango"),
            ("🪴 Whole plant", "Tomato"),
        ):
            res = crop_diagnosis.run_crop_diagnosis(
                images=[fruit_lesion_img, Image.open(SAMPLE_TOMATO_LEAF).convert("RGB")],
                plant_part=part,
                crop=crop_name,
            )
            rep = res["assessment_report"]
            self.assertIsNone(res["image_result"])
            self.assertEqual(rep["image_count"], 2)
            self.assertTrue(rep["is_preliminary"])
            self.assertEqual(rep["crop"], crop_name)
            self.assertTrue(rep["next_steps"])

    def test_low_confidence_auto_detect_and_healthy_vs_spots_regression(self):
        from PIL import ImageDraw, ImageFilter
        from components.visualizations import plot_severity_gauge
        from modules.crop_doctor import load_class_names
        from modules.visual_inspector import inspect_plant_image
        from utils.helpers import CANONICAL_PLANTVILLAGE_CLASSES

        # 1. Exact class-index-to-label mapping check
        self.assertEqual(load_class_names(), list(CANONICAL_PLANTVILLAGE_CLASSES))

        # 2. Leaf with bright cream/yellowish wall + blue sky background + dark spot + yellowing inside leaf
        spotted_leaf = Image.new("RGB", (320, 320), (240, 225, 165))
        draw = ImageDraw.Draw(spotted_leaf)
        draw.rectangle([0, 0, 320, 80], fill=(165, 210, 245))
        draw.ellipse([70, 85, 250, 255], fill=(48, 135, 42))
        draw.ellipse([120, 130, 155, 165], fill=(45, 28, 18))
        draw.ellipse([175, 165, 212, 200], fill=(210, 190, 45))

        insp = inspect_plant_image(spotted_leaf)
        self.assertTrue(insp["segmentation_reliable"])
        self.assertTrue(insp["has_abnormalities"])
        for reg in insp["regions"]:
            x1, y1, x2, y2 = reg["bbox_orig"]
            self.assertGreaterEqual(x1, 65)
            self.assertLessEqual(x2, 255)
            self.assertGreaterEqual(y1, 80)
            self.assertLessEqual(y2, 260)

        # 3. Low-confidence Maize healthy prediction must NOT claim Maize or healthy!
        low_conf_maize = {
            "label": "Corn_(maize)___healthy",
            "pretty_label": "Maize (Corn) - Healthy",
            "crop": "Maize (Corn)",
            "confidence": 0.48,
            "category": "healthy",
            "severity": "None (healthy)",
            "top_predictions": [
                {"label": "Corn_(maize)___healthy", "pretty_label": "Maize (Corn) - Healthy", "confidence": 0.48},
                {"label": "Tomato___Early_blight", "pretty_label": "Tomato - Early blight", "confidence": 0.34},
            ],
            "error": None,
        }
        with (
            patch.object(
                crop_diagnosis,
                "get_cached_vision_model",
                return_value=(object(), list(CANONICAL_PLANTVILLAGE_CLASSES), Path("weights.pth")),
            ),
            patch.object(
                crop_diagnosis.crop_doctor,
                "predict_from_image",
                return_value=low_conf_maize,
            ),
        ):
            res = crop_diagnosis.run_crop_diagnosis(
                image=spotted_leaf,
                plant_part="🍃 Leaf / Foliage",
                crop="Auto-detect from supported crops",
            )

        rep = res["assessment_report"]
        self.assertEqual(rep["crop"], "Unable to identify reliably")
        self.assertEqual(rep["status"], "Unable to identify reliably")
        self.assertTrue(rep["model_findings"]["is_uncertain"])
        self.assertNotEqual(rep["severity"]["level"], "No visible abnormalities detected")
        self.assertIn(
            rep["severity"]["level"],
            ("Visible abnormalities detected", "Possible moderate damage", "Extensive visible damage"),
        )
        self.assertTrue(rep["possible_causes"])
        self.assertIsNotNone(rep["annotated_image"])

        # 4. Even high-confidence healthy CNN prediction must NOT say healthy if spots exist!
        high_conf_healthy = dict(low_conf_maize, confidence=0.88, top_predictions=[
            {"label": "Corn_(maize)___healthy", "pretty_label": "Maize (Corn) - Healthy", "confidence": 0.88},
            {"label": "Tomato___Healthy", "pretty_label": "Tomato - Healthy", "confidence": 0.08},
        ])
        with (
            patch.object(
                crop_diagnosis,
                "get_cached_vision_model",
                return_value=(object(), list(CANONICAL_PLANTVILLAGE_CLASSES), Path("weights.pth")),
            ),
            patch.object(
                crop_diagnosis.crop_doctor,
                "predict_from_image",
                return_value=high_conf_healthy,
            ),
        ):
            res_high = crop_diagnosis.run_crop_diagnosis(
                image=spotted_leaf,
                plant_part="🍃 Leaf / Foliage",
                crop="Auto-detect from supported crops",
            )
        self.assertNotEqual(res_high["assessment_report"]["severity"]["level"], "No visible abnormalities detected")
        self.assertTrue(res_high["assessment_report"]["possible_causes"])

        # 5. Severely blurry image suppresses unreliable boxes, gauge, and uncertain CNN label
        blurry = spotted_leaf.filter(ImageFilter.GaussianBlur(10))
        res_blur = crop_diagnosis.run_crop_diagnosis(
            image=blurry,
            plant_part="🍎 Fruit",
            crop="Tomato",
        )
        self.assertIsNone(res_blur["assessment_report"]["annotated_image"])
        self.assertEqual(res_blur["assessment_report"]["severity"]["level"], "Unable to assess reliably")
        self.assertIsNone(plot_severity_gauge("Unable to assess reliably"))

        res_blur_leaf = crop_diagnosis.run_crop_diagnosis(
            image=blurry,
            plant_part="🍃 Leaf / Foliage",
            crop="Auto-detect from supported crops",
        )
        self.assertEqual(res_blur_leaf["assessment_report"]["severity"]["level"], "Unable to assess reliably")
        if res_blur_leaf["assessment_report"]["model_findings"]:
            self.assertTrue(res_blur_leaf["assessment_report"]["model_findings"]["is_uncertain"])


if __name__ == "__main__":
    unittest.main()
