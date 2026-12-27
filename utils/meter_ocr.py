"""
AI Smart Electricity Meter Photo Scanner — Validation, Preprocessing & Real OCR Pipeline.

Improvements:
1. Multi-signal Electricity Meter Image Validator (`validate_meter_image`):
   - Rejects screenshots (desktop/mobile UI color flatness & screenshot metadata/patterns)
   - Rejects plain text documents (dominant white page background + horizontal text-row density)
   - Rejects landscapes/nature photos (dominant sky-blue / foliage-green saturation coverage)
   - Rejects blank, solid, severely underexposed, or overexposed images
   - Checks for an LCD/digital meter display region with realistic contrast & digit edges
   - Uses OpenCV when installed, with a full NumPy + Pillow fallback.
2. Enhanced Preprocessing (`preprocess_meter_image`):
   - EXIF rotation fix, safe resize, CLAHE/autocontrast, bilateral/median denoising
   - Contour-based LCD ROI detection (when cv2 is available)
   - Laplacian sharpness/blur detection
   - Multi-pass OCR candidates: grayscale ROI, adaptive threshold, Otsu, inverted LCD, 2x upscaled
3. Real OCR (`pytesseract` + Tesseract binary, or `easyocr`):
   - NEVER fabricates meter readings or random confidence scores.
   - Clearly reports `engine_unavailable` if no local OCR binary is installed.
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
    has_rapidocr = False
    try:
        import rapidocr_onnxruntime  # noqa: F401

        has_rapidocr = True
    except ImportError:
        pass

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
        "has_rapidocr": has_rapidocr,
        "has_easyocr": has_easyocr,
        "can_run_ocr": (HAS_PYTESSERACT and tess_bin is not None) or has_rapidocr or has_easyocr,
    }


def _compute_sharpness_numpy(gray_arr: np.ndarray) -> float:
    """Approximate Laplacian variance using NumPy for blur detection when cv2 is absent."""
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


def _edge_density_numpy(gray_arr: np.ndarray) -> tuple[float, float, float]:
    """Compute (total_edge_density, horizontal_edge_ratio, vertical_edge_ratio)."""
    arr = gray_arr.astype(np.float32)
    gx = np.abs(np.diff(arr, axis=1))
    gy = np.abs(np.diff(arr, axis=0))
    # Crop to common shape
    h = min(gx.shape[0], gy.shape[0])
    w = min(gx.shape[1], gy.shape[1])
    gx = gx[:h, :w]
    gy = gy[:h, :w]
    mag = np.sqrt(gx * gx + gy * gy)
    edges = mag > 28.0
    total = float(edges.mean())
    horiz = float((gy > 28.0).mean())
    vert = float((gx > 28.0).mean())
    return total, horiz, vert


def validate_meter_image(input_path: str, original_filename: str = "") -> dict:
    """
    Heuristic computer-vision validator that distinguishes electricity meter photos
    from screenshots, documents, landscapes, solid/blank images, and unrelated photos.

    Returns:
        {
            "is_valid": bool,
            "reason": str | None,
            "category_rejected": str | None,  # screenshot, document, landscape, blank, no_display
            "score": float,  # 0..100 heuristic confidence that image is a meter display
            "diagnostics": dict,
        }
    """
    fname_low = (original_filename or "").lower()

    with Image.open(input_path) as pil_img:
        pil_img = ImageOps.exif_transpose(pil_img)
        if pil_img.mode not in ("RGB", "L"):
            pil_img = pil_img.convert("RGB")
        orig_w, orig_h = pil_img.size

        # Reject tiny thumbnails or extreme banner strips
        if orig_w < 120 or orig_h < 80:
            return {
                "is_valid": False,
                "category_rejected": "too_small",
                "reason": "Image resolution is too small to read an electricity meter display. Please upload a clearer photo.",
                "score": 0.0,
                "diagnostics": {"width": orig_w, "height": orig_h},
            }

        aspect = orig_w / float(orig_h)
        if aspect > 4.5 or aspect < 0.30:
            return {
                "is_valid": False,
                "category_rejected": "bad_aspect",
                "reason": "Unusual image aspect ratio (looks like a banner or cropped strip, not a meter photo).",
                "score": 5.0,
                "diagnostics": {"aspect_ratio": round(aspect, 2)},
            }

        # Work on a fast normalized copy for analysis
        analysis_img = pil_img.convert("RGB")
        analysis_img.thumbnail((640, 640), Image.Resampling.BILINEAR)
        rgb = np.array(analysis_img, dtype=np.float32)
        gray = np.array(analysis_img.convert("L"), dtype=np.float32)

    # Basic brightness & contrast checks
    mean_lum = float(gray.mean())
    std_lum = float(gray.std())
    if std_lum < 12.0:
        return {
            "is_valid": False,
            "category_rejected": "blank",
            "reason": "The uploaded image appears blank or solid-colored. Please upload a clear photo of an electricity meter.",
            "score": 0.0,
            "diagnostics": {"mean_lum": round(mean_lum, 1), "std_lum": round(std_lum, 1)},
        }
    if mean_lum < 18.0:
        return {
            "is_valid": False,
            "category_rejected": "too_dark",
            "reason": "The photo is too dark to identify a meter display. Retake with better lighting or flash.",
            "score": 10.0,
            "diagnostics": {"mean_lum": round(mean_lum, 1)},
        }

    # Color statistics
    r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
    max_c = np.maximum(np.maximum(r, g), b)
    min_c = np.minimum(np.minimum(r, g), b)
    sat = np.where(max_c > 0, (max_c - min_c) / max_c, 0.0)

    # Check 1: Flat UI / Screenshot detection
    white_ratio = float(((r > 235) & (g > 235) & (b > 235)).mean())
    near_black_ratio = float(((r < 22) & (g < 22) & (b < 22)).mean())
    # Quantize to detect large flat uniform UI color blocks
    quant = (rgb // 16).astype(np.int32)
    packed = quant[:, :, 0] * 256 + quant[:, :, 1] * 16 + quant[:, :, 2]
    _, counts = np.unique(packed, return_counts=True)
    top3_ratio = float(np.sort(counts)[-3:].sum() / packed.size)

    # Exact zero-noise flat transitions (strong signature of digital screenshots!)
    flat_h = float((np.abs(np.diff(gray, axis=1)) == 0).mean())
    flat_v = float((np.abs(np.diff(gray, axis=0)) == 0).mean())
    flat_exact_ratio = (flat_h + flat_v) / 2.0

    is_screenshot_name = any(
        k in fname_low for k in ("screenshot", "screen_shot", "screen-shot", "snip", "capture_screen")
    )

    edge_density, h_ratio, v_ratio = _edge_density_numpy(gray)

    if is_screenshot_name and (flat_exact_ratio > 0.35 or top3_ratio > 0.45):
        return {
            "is_valid": False,
            "category_rejected": "screenshot",
            "reason": "Screenshots are not accepted. Please upload an actual photograph of your electricity meter display.",
            "score": 5.0,
            "diagnostics": {"flat_exact": round(flat_exact_ratio, 3), "top3_ratio": round(top3_ratio, 3)},
        }

    # Even if renamed, digital screenshots have very high exact-zero pixel diffs + UI flatness
    if flat_exact_ratio > 0.68 and (white_ratio > 0.40 or near_black_ratio > 0.40 or top3_ratio > 0.58):
        return {
            "is_valid": False,
            "category_rejected": "screenshot",
            "reason": "This image looks like a digital screenshot or UI graphic rather than an electricity meter photograph.",
            "score": 8.0,
            "diagnostics": {
                "flat_exact": round(flat_exact_ratio, 3),
                "white_ratio": round(white_ratio, 3),
                "top3_ratio": round(top3_ratio, 3),
            },
        }

    # Check 2: Plain document / scanned text page rejection
    # Documents have >58% bright white background and low color saturation across the whole frame
    mean_sat = float(sat.mean())
    if white_ratio > 0.62 and mean_sat < 0.08 and edge_density > 0.03:
        # Verify horizontal text-line periodicity (many distinct text rows)
        row_dark = (gray < 150).mean(axis=1)
        text_rows = int((row_dark > 0.05).sum())
        if text_rows > gray.shape[0] * 0.10:
            return {
                "is_valid": False,
                "category_rejected": "document",
                "reason": "This image appears to be a document or text page, not an electricity meter. Please upload a photo of the meter LCD display.",
                "score": 10.0,
                "diagnostics": {"white_ratio": round(white_ratio, 3), "mean_sat": round(mean_sat, 3)},
            }

    # Check 3: Landscape / outdoor nature photo rejection
    # Strong sky-blue in top half or lush foliage-green across the frame
    top_half = slice(0, gray.shape[0] // 2)
    sky_blue_ratio = float(((b[top_half] > r[top_half] + 25) & (b[top_half] > 110) & (sat[top_half] > 0.22)).mean())
    foliage_green_ratio = float(((g > r + 18) & (g > b + 18) & (sat > 0.25)).mean())
    high_sat_ratio = float((sat > 0.45).mean())

    # Note: LCD meters often have a pale greenish-gray backlight (low saturation < 0.22),
    # whereas outdoor foliage/landscapes have high saturation (> 0.25).
    if sky_blue_ratio > 0.30 and (foliage_green_ratio > 0.12 or high_sat_ratio > 0.25):
        return {
            "is_valid": False,
            "category_rejected": "landscape",
            "reason": "This image looks like an outdoor landscape or sky photo, not an electricity meter display.",
            "score": 8.0,
            "diagnostics": {"sky_blue": round(sky_blue_ratio, 3), "foliage": round(foliage_green_ratio, 3)},
        }

    if foliage_green_ratio > 0.42:
        return {
            "is_valid": False,
            "category_rejected": "landscape",
            "reason": "This image appears to contain mostly outdoor foliage/greenery rather than an electricity meter.",
            "score": 10.0,
            "diagnostics": {"foliage": round(foliage_green_ratio, 3)},
        }

    # Check 4: Warm skin-tone dominance (portraits / selfies / people)
    # Only reject when a huge fraction of the image is saturated skin/portrait tones AND no LCD rectangle exists
    skin_mask = (
        (r > 95) & (g > 40) & (b > 20)
        & ((max_c - min_c) > 18)
        & (r > g) & (r > b)
        & (np.abs(r - g) > 15)
    )
    skin_ratio = float(skin_mask.mean())
    if skin_ratio > 0.48 and high_sat_ratio > 0.22:
        return {
            "is_valid": False,
            "category_rejected": "person_or_portrait",
            "reason": "This photo appears to be a person/portrait or warm indoor object rather than an electricity meter display.",
            "score": 12.0,
            "diagnostics": {"skin_ratio": round(skin_ratio, 3)},
        }

    # Check 5: Positive LCD / Meter Display Structure Score
    # Real digital/LCD electricity meters have:
    # - A neutral or pale green/gray/blue-gray LCD window (low-to-moderate saturation)
    # - Distinct high-contrast edges (digits + rectangular bezel)
    # - Balanced horizontal & vertical edges
    score = 35.0
    if mean_sat < 0.28:
        score += 20.0
    if 0.015 <= edge_density <= 0.35:
        score += 20.0
    if std_lum >= 28.0:
        score += 10.0
    if h_ratio > 0.01 and v_ratio > 0.01:
        score += 10.0

    # Extra OpenCV check for a rectangular LCD display bezel
    has_lcd_box = False
    if HAS_CV2:
        g_u8 = gray.astype(np.uint8)
        _, bbox = _detect_lcd_roi_cv2(g_u8)
        if bbox is not None:
            has_lcd_box = True
            score += 15.0

    # If image is extremely colorful & noisy with no rectangular LCD structure, reject as unrelated
    if high_sat_ratio > 0.42 and not has_lcd_box:
        return {
            "is_valid": False,
            "category_rejected": "unrelated",
            "reason": "This image does not resemble an electricity meter display (too much unrelated color/background clutter). Please upload a close-up photo of the meter LCD screen.",
            "score": round(min(score, 30.0), 1),
            "diagnostics": {"high_sat": round(high_sat_ratio, 3), "edge_density": round(edge_density, 3)},
        }

    if edge_density < 0.008 and not has_lcd_box:
        return {
            "is_valid": False,
            "category_rejected": "no_display",
            "reason": "No clear electricity meter display or digits could be found. Please take a closer, focused photo of the meter screen.",
            "score": round(min(score, 25.0), 1),
            "diagnostics": {"edge_density": round(edge_density, 3)},
        }

    return {
        "is_valid": True,
        "category_rejected": None,
        "reason": None,
        "score": round(min(100.0, score), 1),
        "diagnostics": {
            "width": orig_w,
            "height": orig_h,
            "mean_lum": round(mean_lum, 1),
            "std_lum": round(std_lum, 1),
            "mean_sat": round(mean_sat, 3),
            "edge_density": round(edge_density, 3),
            "flat_exact": round(flat_exact_ratio, 3),
            "lcd_box_found": has_lcd_box,
        },
    }


def _detect_lcd_roi_cv2(gray: np.ndarray):
    """Locate the digital LCD display region using edge detection and aspect-ratio filtering."""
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
        if area < img_area * 0.02 or area > img_area * 0.88:
            continue
        aspect = cw / float(ch + 1e-6)
        if 1.6 <= aspect <= 8.5:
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
    """Preprocess an electricity meter photo and build multi-pass OCR candidate images."""
    with Image.open(input_path) as pil_img:
        pil_img = ImageOps.exif_transpose(pil_img)
        if pil_img.mode not in ("RGB", "L"):
            pil_img = pil_img.convert("RGB")
        max_dim = 1600
        if max(pil_img.size) > max_dim:
            pil_img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        pil_gray = pil_img.convert("L")
        gray_np = np.array(pil_gray)

    roi_detected = False
    if HAS_CV2:
        sharpness = float(cv2.Laplacian(gray_np, cv2.CV_64F).var())
        denoised = cv2.bilateralFilter(gray_np, 9, 75, 75)
        clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
        enhanced = clahe.apply(denoised)
        roi_img, bbox = _detect_lcd_roi_cv2(enhanced)
        roi_detected = bbox is not None

        # Upscale small LCD ROI for sharper OCR digit recognition
        rh, rw = roi_img.shape[:2]
        if rw < 500:
            roi_up = cv2.resize(roi_img, (rw * 2, rh * 2), interpolation=cv2.INTER_CUBIC)
        else:
            roi_up = roi_img

        adaptive = cv2.adaptiveThreshold(
            roi_up, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 11
        )
        _, otsu = cv2.threshold(roi_up, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        otsu_inv = cv2.bitwise_not(otsu)

        cv2.imwrite(processed_output_path, adaptive)
        ocr_candidates = [roi_up, adaptive, otsu, otsu_inv, enhanced]
        preprocessor = "OpenCV (CLAHE + Bilateral Denoise + LCD ROI + Adaptive/Otsu)"
    else:
        sharpness = _compute_sharpness_numpy(gray_np)
        enhanced_pil = pil_gray.filter(ImageFilter.MedianFilter(size=3))
        enhanced_pil = ImageOps.autocontrast(enhanced_pil, cutoff=2)
        enhanced_pil = ImageEnhance.Contrast(enhanced_pil).enhance(2.1)
        enhanced_pil = ImageEnhance.Sharpness(enhanced_pil).enhance(1.6)
        enhanced_pil.save(processed_output_path)

        enh_arr = np.array(enhanced_pil)
        inv_arr = 255 - enh_arr
        ocr_candidates = [enh_arr, inv_arr, gray_np]
        preprocessor = "Pillow + NumPy (Autocontrast + Median Denoise + Invert)"

    return {
        "sharpness_score": round(sharpness, 2),
        "is_blurry": bool(sharpness < blur_threshold),
        "roi_detected": roi_detected,
        "preprocessor": preprocessor,
        "ocr_candidates": ocr_candidates,
    }


def _parse_meter_number_from_text(text: str):
    """Extract the most plausible electricity meter reading (3 to 8 digits, optional decimals)."""
    if not text:
        return None
    cleaned = text.replace(",", ".").replace("O", "0").replace("o", "0")
    cleaned = cleaned.replace("l", "1").replace("I", "1").replace("|", "1")
    cleaned = re.sub(r"(?<=\d)\s+(?=\d)", "", cleaned)
    matches = re.findall(r"\d{3,8}(?:\.\d{1,2})?", cleaned)
    if not matches:
        return None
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
    NEVER returns fake readings. Always returns an honest result dict.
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

    # 1. Tesseract OCR (preferred lightweight real engine)
    if caps["has_pytesseract"] and caps["tesseract_binary"]:
        pytesseract.pytesseract.tesseract_cmd = caps["tesseract_binary"]
        base_result["ocr_engine"] = f"Tesseract OCR ({'OpenCV' if HAS_CV2 else 'PIL'})"
        tess_configs = [
            "--oem 3 --psm 6 -c tessedit_char_whitelist=0123456789.",
            "--oem 3 --psm 7 -c tessedit_char_whitelist=0123456789.",
        ]

        best_val = None
        best_conf = -1.0
        best_text = ""

        try:
            for candidate in prep["ocr_candidates"]:
                for cfg in tess_configs:
                    data = pytesseract.image_to_data(
                        candidate,
                        config=cfg,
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
                    "Could not clearly read meter digits from this photo. "
                    "Please upload a closer, well-lit photo of the LCD display or enter the reading manually."
                )
            return base_result
        except Exception as exc:
            base_result["ocr_status"] = "error"
            base_result["ocr_error"] = f"Tesseract OCR error: {exc}"
            return base_result

    # 2. RapidOCR (lightweight ONNX PP-OCR — works out-of-the-box without external binaries)
    if caps["has_rapidocr"]:
        try:
            from rapidocr_onnxruntime import RapidOCR

            base_result["ocr_engine"] = f"RapidOCR ONNX ({'OpenCV' if HAS_CV2 else 'PIL'})"
            ocr = RapidOCR()
            best_val = None
            best_conf = -1.0
            best_text = ""

            for candidate in prep["ocr_candidates"][:3]:
                # Ensure 3-channel BGR/RGB uint8 input for best compatibility
                cand_img = candidate
                if cand_img.ndim == 2 and HAS_CV2:
                    cand_img = cv2.cvtColor(cand_img.astype(np.uint8), cv2.COLOR_GRAY2BGR)
                res, _ = ocr(cand_img)
                if not res:
                    continue
                texts = []
                confs = []
                for item in res:
                    if len(item) >= 3:
                        txt = str(item[1]).strip()
                        prob = float(item[2]) * 100.0
                        if re.search(r"\d", txt):
                            texts.append(txt)
                            confs.append(prob)
                            # Check each individual token too in case kWh label or serial is separate
                            single_val = _parse_meter_number_from_text(txt)
                            if single_val is not None and prob > best_conf:
                                best_val = single_val
                                best_conf = prob
                                best_text = txt
                if texts and best_val is None:
                    joined = " ".join(texts)
                    val = _parse_meter_number_from_text(joined)
                    avg_conf = sum(confs) / len(confs) if confs else 0.0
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
                    "RapidOCR could not clearly detect meter digits. "
                    "Please upload a closer, well-lit photo of the LCD display or enter the reading manually."
                )
            return base_result
        except Exception as exc:
            base_result["ocr_status"] = "error"
            base_result["ocr_error"] = f"RapidOCR error: {exc}"
            return base_result

    # 3. EasyOCR (if installed)
    if caps["has_easyocr"]:
        try:
            import easyocr

            base_result["ocr_engine"] = "EasyOCR"
            reader = easyocr.Reader(["en"], gpu=False, verbose=False)
            best_val = None
            best_conf = -1.0
            best_text = ""

            for candidate in prep["ocr_candidates"][:2]:
                results = reader.readtext(candidate, allowlist="0123456789.")
                texts = []
                confs = []
                for _bbox, txt, prob in results:
                    if re.search(r"\d", txt):
                        texts.append(txt)
                        confs.append(float(prob) * 100.0)
                joined = " ".join(texts)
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
                    "EasyOCR could not read the meter digits clearly. "
                    "Please upload a clearer photo or enter the reading manually."
                )
            return base_result
        except Exception as exc:
            base_result["ocr_status"] = "error"
            base_result["ocr_error"] = f"EasyOCR error: {exc}"
            return base_result

    # 3. Honest fallback when no OCR binary is installed
    base_result["ocr_engine"] = f"Preprocessed only ({prep['preprocessor']})"
    base_result["ocr_status"] = "engine_unavailable"
    missing = []
    if not caps["has_pytesseract"]:
        missing.append("pytesseract")
    if not caps["tesseract_binary"]:
        missing.append("Tesseract-OCR binary")
    base_result["ocr_error"] = (
        f"Automatic OCR engine is not installed on this machine ({', '.join(missing)}). "
        "Your photo passed meter validation and was enhanced for clarity — install Tesseract OCR "
        "to enable automatic digit extraction, or enter the reading manually below."
    )
    return base_result
