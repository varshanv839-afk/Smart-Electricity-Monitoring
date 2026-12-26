"""
AI Smart Electricity Meter Photo Scanner — Image Preprocessing & Real OCR Pipeline.

Design principles:
- Uses OpenCV (cv2) when installed for grayscale, CLAHE contrast enhancement,
  bilateral/median denoising, adaptive thresholding, LCD ROI detection, and
  Laplacian blur detection. Falls back cleanly to Pillow + NumPy preprocessing
  if OpenCV is not yet installed.
- Uses real OCR (pytesseract + Tesseract binary, or EasyOCR if installed).
- NEVER fabricates OCR readings or random confidence scores.
  If the OCR engine is unavailable or cannot read digits reliably, returns
  extracted_reading=None with an honest status so the user can enter manually.
"""

import os
import re
import shutil

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

try:
    import cv2

    HAS_CV2 = True
except ImportError:
    HAS_CV2 = False

try:
    import pytesseract

    HAS_PYTESSERACT = True
except ImportError:
    HAS_PYTESSERACT = False


# Common Windows install paths for Tesseract OCR binary
_TESSERACT_CANDIDATES = [
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
]


def _resolve_tesseract_binary():
    which_path = shutil.which("tesseract")
    if which_path:
        return which_path
    for candidate in _TESSERACT_CANDIDATES:
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def get_ocr_capabilities() -> dict:
    """Report which real CV/OCR backends are currently available."""
    tess_bin = _resolve_tesseract_binary()
    has_easyocr = False
    try:
        import easyocr  # noqa: F401

        has_easyocr = True
    except ImportError:
        pass

    return {
        "has_cv2": HAS_CV2,
        "has_pytesseract": HAS_PYTESSERACT,
        "tesseract_binary": tess_bin,
        "has_easyocr": has_easyocr,
        "can_run_ocr": (HAS_PYTESSERACT and tess_bin is not None) or has_easyocr,
    }


def _compute_sharpness_numpy(gray_arr: np.ndarray) -> float:
    """Approximate Laplacian variance using numpy for blur detection when cv2 is absent."""
    arr = gray_arr.astype(np.float64)
    if arr.shape[0] < 3 or arr.shape[1] < 3:
        return 0.0
    lap = (
        arr[:-2, 1:-1]
        + arr[2:, 1:-1]
        + arr[1:-1, :-2]
        + arr[1:-1, 2:]
        - 4.0 * arr[1:-1, 1:-1]
    )
    return float(np.var(lap))


def _detect_lcd_roi_cv2(gray: np.ndarray):
    """
    Attempt to locate the digital LCD display region using edge detection
    and rectangular contour aspect-ratio filtering.
    Returns (cropped_gray, bbox_or_None).
    """
    h, w = gray.shape[:2]
    img_area = float(h * w)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    edged = cv2.Canny(blurred, 40, 140)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    closed = cv2.morphologyEx(edged, cv2.MORPH_CLOSE, kernel)

    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best_box = None
    best_score = 0.0

    for cnt in sorted(contours, key=cv2.contourArea, reverse=True)[:15]:
        x, y, cw, ch = cv2.boundingRect(cnt)
        area = cw * ch
        if area < img_area * 0.02 or area > img_area * 0.85:
            continue
        aspect = cw / float(ch + 1e-6)
        if 1.8 <= aspect <= 8.5:
            # Prefer centered, wider LCD rectangles
            cx, cy = x + cw / 2.0, y + ch / 2.0
            center_bias = 1.0 - (abs(cx - w / 2.0) / w + abs(cy - h / 2.0) / h) * 0.5
            score = area * max(0.3, center_bias)
            if score > best_score:
                best_score = score
                best_box = (x, y, cw, ch)

    if best_box:
        x, y, cw, ch = best_box
        pad_x = max(4, int(cw * 0.04))
        pad_y = max(4, int(ch * 0.08))
        x0, y0 = max(0, x - pad_x), max(0, y - pad_y)
        x1, y1 = min(w, x + cw + pad_x), min(h, y + ch + pad_y)
        return gray[y0:y1, x0:x1], (x0, y0, x1 - x0, y1 - y0)

    return gray, None


def preprocess_meter_image(
    input_path: str,
    processed_output_path: str,
    blur_threshold: float = 60.0,
) -> dict:
    """
    Preprocess an uploaded electricity meter photo for optimal digit extraction.
    Saves a high-contrast enhanced preview image to `processed_output_path`.
    Returns preprocessing metadata including sharpness/blur detection.
    """
    # Always fix EXIF mobile camera rotation and validate readable image bytes
    with Image.open(input_path) as pil_img:
        pil_img = ImageOps.exif_transpose(pil_img)
        if pil_img.mode not in ("RGB", "L"):
            pil_img = pil_img.convert("RGB")
        # Resize oversized mobile photos down to max 1600px on longest side
        max_dim = 1600
        if max(pil_img.size) > max_dim:
            pil_img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        pil_gray = pil_img.convert("L")
        gray_np = np.array(pil_gray)

    roi_detected = False
    if HAS_CV2:
        sharpness = float(cv2.Laplacian(gray_np, cv2.CV_64F).var())
        # Denoise while preserving digit edges
        denoised = cv2.bilateralFilter(gray_np, 9, 75, 75)
        # CLAHE local contrast enhancement (helps LCD displays with glare/shadows)
        clahe = cv2.createCLAHE(clipLimit=2.8, tileGridSize=(8, 8))
        enhanced = clahe.apply(denoised)
        roi_img, bbox = _detect_lcd_roi_cv2(enhanced)
        roi_detected = bbox is not None

        # Adaptive threshold for crisp digital digits
        thresh = cv2.adaptiveThreshold(
            roi_img,
            255,
            cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
            cv2.THRESH_BINARY,
            31,
            11,
        )
        # Save visual enhanced preview (ROI if found, else full enhanced)
        cv2.imwrite(processed_output_path, thresh)
        ocr_candidates = [roi_img, thresh, enhanced]
        preprocessor = "OpenCV (CLAHE + Bilateral Denoise + Adaptive Threshold)"
    else:
        sharpness = _compute_sharpness_numpy(gray_np)
        enhanced_pil = pil_gray.filter(ImageFilter.MedianFilter(size=3))
        enhanced_pil = ImageOps.autocontrast(enhanced_pil, cutoff=2)
        enhanced_pil = ImageEnhance.Contrast(enhanced_pil).enhance(2.0)
        enhanced_pil = ImageEnhance.Sharpness(enhanced_pil).enhance(1.6)
        enhanced_pil.save(processed_output_path)
        enh_arr = np.array(enhanced_pil)
        ocr_candidates = [enh_arr, gray_np]
        preprocessor = "Pillow + NumPy (Autocontrast + Median Denoise)"

    is_blurry = sharpness < blur_threshold
    return {
        "sharpness_score": round(sharpness, 2),
        "is_blurry": bool(is_blurry),
        "roi_detected": roi_detected,
        "preprocessor": preprocessor,
        "ocr_candidates": ocr_candidates,
    }


def _parse_meter_number_from_text(text: str):
    """
    Extract the most plausible electricity meter reading (3 to 8 digits,
    optional 1–2 decimal places) from raw OCR text.
    """
    if not text:
        return None
    cleaned = text.replace(",", ".").replace("O", "0").replace("o", "0")
    cleaned = cleaned.replace("l", "1").replace("I", "1").replace("|", "1")
    cleaned = re.sub(r"(?<=\d)\s+(?=\d)", "", cleaned)
    matches = re.findall(r"\d{3,8}(?:\.\d{1,2})?", cleaned)
    if not matches:
        return None
    # Pick longest numeric sequence (meter registers typically have 4–7 digits)
    best = max(matches, key=lambda m: (len(m.split(".")[0]), len(m)))
    try:
        val = float(best)
        return val if val >= 0 else None
    except ValueError:
        return None


def extract_meter_reading(
    input_path: str,
    processed_output_path: str,
    low_conf_threshold: float = 70.0,
    blur_threshold: float = 60.0,
) -> dict:
    """
    Run full preprocessing + real OCR extraction pipeline.
    NEVER returns fake readings. Always returns a dict suitable for saving in MeterScan.
    """
    prep = preprocess_meter_image(
        input_path, processed_output_path, blur_threshold=blur_threshold
    )
    caps = get_ocr_capabilities()

    base_result = {
        "sharpness_score": prep["sharpness_score"],
        "is_blurry": prep["is_blurry"],
        "roi_detected": prep["roi_detected"],
        "preprocessor": prep["preprocessor"],
        "ocr_engine": None,
        "ocr_raw_text": "",
        "extracted_reading": None,
        "ocr_confidence": None,
        "ocr_status": "unreadable",
        "ocr_error": None,
    }

    # 1. Try Tesseract OCR (preferred lightweight engine)
    if caps["has_pytesseract"] and caps["tesseract_binary"]:
        pytesseract.pytesseract.tesseract_cmd = caps["tesseract_binary"]
        base_result["ocr_engine"] = f"Tesseract OCR ({'OpenCV' if HAS_CV2 else 'PIL'})"
        tess_config = "--oem 3 --psm 6 -c tessedit_char_whitelist=0123456789."

        best_val = None
        best_conf = -1.0
        best_text = ""

        try:
            for candidate in prep["ocr_candidates"]:
                data = pytesseract.image_to_data(
                    candidate,
                    config=tess_config,
                    output_type=pytesseract.Output.DICT,
                )
                words = []
                confs = []
                for txt, conf in zip(data.get("text", []), data.get("conf", [])):
                    t = str(txt).strip()
                    if not t:
                        continue
                    try:
                        c = float(conf)
                    except (ValueError, TypeError):
                        c = -1.0
                    if c >= 0 and re.search(r"\d", t):
                        words.append(t)
                        confs.append(c)

                joined = " ".join(words)
                val = _parse_meter_number_from_text(joined)
                avg_conf = (sum(confs) / len(confs)) if confs else 0.0
                if val is not None and avg_conf > best_conf:
                    best_val = val
                    best_conf = avg_conf
                    best_text = joined

            base_result["ocr_raw_text"] = best_text[:200]
            if best_val is not None:
                base_result["extracted_reading"] = best_val
                base_result["ocr_confidence"] = round(best_conf, 1)
                base_result["ocr_status"] = (
                    "success"
                    if (best_conf >= low_conf_threshold and not prep["is_blurry"])
                    else "low_confidence"
                )
            else:
                base_result["ocr_status"] = "unreadable"
                base_result["ocr_error"] = (
                    "OCR could not reliably identify numeric meter digits. Please enter the reading manually."
                )
            return base_result
        except Exception as exc:
            base_result["ocr_status"] = "error"
            base_result["ocr_error"] = f"Tesseract OCR error: {exc}"
            return base_result

    # 2. Try EasyOCR if installed
    if caps["has_easyocr"]:
        try:
            import easyocr

            base_result["ocr_engine"] = "EasyOCR"
            reader = easyocr.Reader(["en"], gpu=False, verbose=False)
            results = reader.readtext(
                prep["ocr_candidates"][0], allowlist="0123456789."
            )
            texts = []
            confs = []
            for _bbox, txt, prob in results:
                if re.search(r"\d", txt):
                    texts.append(txt)
                    confs.append(float(prob) * 100.0)
            joined = " ".join(texts)
            base_result["ocr_raw_text"] = joined[:200]
            val = _parse_meter_number_from_text(joined)
            avg_conf = (sum(confs) / len(confs)) if confs else 0.0
            if val is not None:
                base_result["extracted_reading"] = val
                base_result["ocr_confidence"] = round(avg_conf, 1)
                base_result["ocr_status"] = (
                    "success"
                    if (avg_conf >= low_conf_threshold and not prep["is_blurry"])
                    else "low_confidence"
                )
            else:
                base_result["ocr_status"] = "unreadable"
                base_result["ocr_error"] = (
                    "EasyOCR could not read the meter digits clearly. Please enter the reading manually."
                )
            return base_result
        except Exception as exc:
            base_result["ocr_status"] = "error"
            base_result["ocr_error"] = f"EasyOCR error: {exc}"
            return base_result

    # 3. Honest fallback when no OCR binary is installed on the host machine
    base_result["ocr_engine"] = f"Preprocessed only ({prep['preprocessor']})"
    base_result["ocr_status"] = "engine_unavailable"
    missing = []
    if not caps["has_pytesseract"]:
        missing.append("pytesseract")
    if not caps["tesseract_binary"]:
        missing.append("Tesseract-OCR binary")
    base_result["ocr_error"] = (
        f"Real OCR engine is not installed ({', '.join(missing)}). "
        "Your photo was securely uploaded and enhanced for clarity — please enter the "
        "meter reading manually below to verify and calculate your bill."
    )
    return base_result
