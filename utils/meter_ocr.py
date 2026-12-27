"""
AI Smart Electricity Meter Photo Scanner — LCD-Targeted CV, Validation & Real OCR Pipeline.

Key upgrades:
1. Multi-signal Electricity Meter Image Validator (`validate_meter_image`)
   - Rejects screenshots, documents, landscapes, portraits, blank/dark/unrelated photos.
2. Strict LCD Display Locator & Cropper (`detect_lcd_region_cv2`)
   - Finds the actual rectangular LCD screen using BOTH HSV backlight color segmentation
     (classic green/gray/blue-gray LCDs) AND recessed dark-bezel contour detection.
   - Scores candidates by aspect ratio, rectangularity, central/meter position (away from
     watermark corners), and 7-segment digit stroke density.
   - Crops ONLY the LCD display before OCR — completely ignores stock watermarks,
     image IDs (e.g., iStock/Shutterstock/Alamy IDs), brand labels, and serial numbers!
3. Multi-pass LCD-Only Preprocessing & Real OCR
   - Upscales small LCD crops (3x–4x cubic), applies bilateral denoise, CLAHE,
     grayscale, Otsu + adaptive threshold, and morphological closing for 7-segment digits.
   - Uses Tesseract (if binary present), RapidOCR ONNX, or EasyOCR.
   - NEVER runs full-image OCR fallback that could accidentally grab watermarks.
   - NEVER fabricates or guesses meter readings.
4. Separate OCR Confidence vs Reading Validation (`validate_against_previous_reading`)
   - Compares extracted reading against the user's previous confirmed meter reading
     and reports plausibility separately from OCR engine confidence.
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


_TESSERACT_CANDIDATES = [
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
]

_WATERMARK_WORDS = (
    "istock",
    "shutterstock",
    "alamy",
    "getty",
    "depositphotos",
    "dreamstime",
    "123rf",
    "vecteezy",
    "credit",
    "photo",
    "stock",
    "watermark",
)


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
        "can_run_ocr": (HAS_PYTESSERACT and tess_bin is not None)
        or has_rapidocr
        or has_easyocr,
    }


def _compute_sharpness_numpy(gray_arr: np.ndarray) -> float:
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
    arr = gray_arr.astype(np.float32)
    gx = np.abs(np.diff(arr, axis=1))
    gy = np.abs(np.diff(arr, axis=0))
    h = min(gx.shape[0], gy.shape[0])
    w = min(gx.shape[1], gy.shape[1])
    gx = gx[:h, :w]
    gy = gy[:h, :w]
    mag = np.sqrt(gx * gx + gy * gy)
    return float((mag > 28.0).mean()), float((gy > 28.0).mean()), float((gx > 28.0).mean())


def validate_meter_image(input_path: str, original_filename: str = "") -> dict:
    """Distinguish electricity meter photos from screenshots, docs, landscapes, portraits & blanks."""
    fname_low = (original_filename or "").lower()

    with Image.open(input_path) as pil_img:
        pil_img = ImageOps.exif_transpose(pil_img)
        if pil_img.mode not in ("RGB", "L"):
            pil_img = pil_img.convert("RGB")
        orig_w, orig_h = pil_img.size

        if orig_w < 120 or orig_h < 80:
            return {
                "is_valid": False,
                "category_rejected": "too_small",
                "reason": "Image resolution is too small to read an electricity meter display.",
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

        analysis_img = pil_img.convert("RGB")
        analysis_img.thumbnail((640, 640), Image.Resampling.BILINEAR)
        rgb = np.array(analysis_img, dtype=np.float32)
        gray = np.array(analysis_img.convert("L"), dtype=np.float32)

    mean_lum = float(gray.mean())
    std_lum = float(gray.std())
    if std_lum < 12.0:
        return {
            "is_valid": False,
            "category_rejected": "blank",
            "reason": "The uploaded image appears blank or solid-colored. Please upload a clear meter photo.",
            "score": 0.0,
            "diagnostics": {"mean_lum": round(mean_lum, 1), "std_lum": round(std_lum, 1)},
        }
    if mean_lum < 18.0:
        return {
            "is_valid": False,
            "category_rejected": "too_dark",
            "reason": "The photo is too dark to identify a meter display. Retake with better lighting.",
            "score": 10.0,
            "diagnostics": {"mean_lum": round(mean_lum, 1)},
        }

    r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
    max_c = np.maximum(np.maximum(r, g), b)
    min_c = np.minimum(np.minimum(r, g), b)
    sat = np.divide(max_c - min_c, max_c, out=np.zeros_like(max_c), where=max_c > 0)

    white_ratio = float(((r > 235) & (g > 235) & (b > 235)).mean())
    near_black_ratio = float(((r < 22) & (g < 22) & (b < 22)).mean())
    quant = (rgb // 16).astype(np.int32)
    packed = quant[:, :, 0] * 256 + quant[:, :, 1] * 16 + quant[:, :, 2]
    _, counts = np.unique(packed, return_counts=True)
    top3_ratio = float(np.sort(counts)[-3:].sum() / packed.size)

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

    if flat_exact_ratio > 0.68 and (white_ratio > 0.40 or near_black_ratio > 0.40 or top3_ratio > 0.58):
        return {
            "is_valid": False,
            "category_rejected": "screenshot",
            "reason": "This image looks like a digital screenshot or UI graphic rather than an electricity meter photograph.",
            "score": 8.0,
            "diagnostics": {"flat_exact": round(flat_exact_ratio, 3), "white_ratio": round(white_ratio, 3)},
        }

    mean_sat = float(sat.mean())
    if white_ratio > 0.62 and mean_sat < 0.08 and edge_density > 0.03:
        row_dark = (gray < 150).mean(axis=1)
        if int((row_dark > 0.05).sum()) > gray.shape[0] * 0.10:
            return {
                "is_valid": False,
                "category_rejected": "document",
                "reason": "This image appears to be a document or text page, not an electricity meter.",
                "score": 10.0,
                "diagnostics": {"white_ratio": round(white_ratio, 3), "mean_sat": round(mean_sat, 3)},
            }

    top_half = slice(0, gray.shape[0] // 2)
    sky_blue_ratio = float(((b[top_half] > r[top_half] + 25) & (b[top_half] > 110) & (sat[top_half] > 0.22)).mean())
    foliage_green_ratio = float(((g > r + 18) & (g > b + 18) & (sat > 0.25)).mean())
    high_sat_ratio = float((sat > 0.45).mean())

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

    skin_mask = (
        (r > 95) & (g > 40) & (b > 20)
        & ((max_c - min_c) > 18)
        & (r > g) & (r > b)
        & (np.abs(r - g) > 15)
    )
    if float(skin_mask.mean()) > 0.48 and high_sat_ratio > 0.22:
        return {
            "is_valid": False,
            "category_rejected": "person_or_portrait",
            "reason": "This photo appears to be a person/portrait rather than an electricity meter display.",
            "score": 12.0,
            "diagnostics": {"skin_ratio": round(float(skin_mask.mean()), 3)},
        }

    if edge_density < 0.008:
        return {
            "is_valid": False,
            "category_rejected": "no_display",
            "reason": "No clear electricity meter display or digits could be found. Please take a closer, focused photo.",
            "score": 15.0,
            "diagnostics": {"edge_density": round(edge_density, 3)},
        }

    return {
        "is_valid": True,
        "category_rejected": None,
        "reason": None,
        "score": 75.0,
        "diagnostics": {
            "width": orig_w,
            "height": orig_h,
            "mean_lum": round(mean_lum, 1),
            "std_lum": round(std_lum, 1),
            "edge_density": round(edge_density, 3),
        },
    }


def _score_lcd_candidate(bgr_img: np.ndarray, gray_img: np.ndarray, x: int, y: int, w: int, h: int) -> float:
    """
    Score a candidate bounding box for how strongly it resembles an electricity meter LCD window.
    Penalizes outer corner regions (stock watermarks / image IDs) and rewards rectangular
    green/gray/blue-gray LCD screens containing crisp 7-segment dark strokes.
    """
    img_h, img_w = gray_img.shape[:2]
    img_area = float(img_h * img_w)
    area = float(w * h)
    area_frac = area / img_area

    # Reject tiny noise or giant outer meter casing / whole photo
    if area_frac < 0.0035 or area_frac > 0.28:
        return -1.0

    aspect = w / float(h + 1e-6)
    if aspect < 1.75 or aspect > 6.5:
        return -1.0

    # Reject boxes hugging outer corners (classic watermark/image ID zone)
    cx = (x + w / 2.0) / img_w
    cy = (y + h / 2.0) / img_h
    if cy > 0.88 or cy < 0.06 or cx < 0.12 or cx > 0.90:
        return -1.0

    roi_g = gray_img[y : y + h, x : x + w]
    roi_bgr = bgr_img[y : y + h, x : x + w]
    if roi_g.size == 0:
        return -1.0

    # Digits on an LCD create strong contrast + vertical stroke edges inside a fairly uniform panel
    std_g = float(roi_g.std())
    if std_g < 14.0:
        return -1.0

    gx = cv2.Sobel(roi_g, cv2.CV_32F, 1, 0, ksize=3)
    vert_edge_density = float((np.abs(gx) > 35.0).mean())
    if vert_edge_density < 0.06:
        return -1.0

    # Check inner color hue (greenish-gray, olive, or neutral gray/blue-gray LCD screen)
    hsv = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2HSV)
    h_ch, s_ch, v_ch = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    med_s = float(np.median(s_ch))
    med_v = float(np.median(v_ch))
    green_gray_frac = float(((h_ch >= 28) & (h_ch <= 102) & (s_ch >= 18) & (s_ch <= 185)).mean())
    neutral_lcd_frac = float(((s_ch <= 65) & (v_ch >= 85) & (v_ch <= 230)).mean())

    # Prefer classic olive/green-gray LCD screens strongly
    score = 0.0
    score += green_gray_frac * 55.0
    score += neutral_lcd_frac * 20.0
    # Ideal LCD aspect ratio around 2.6 - 4.2
    aspect_bonus = max(0.0, 1.0 - abs(aspect - 3.3) / 3.0) * 20.0
    score += aspect_bonus
    # Digit edge richness
    score += min(vert_edge_density * 140.0, 32.0)
    # Center preference (meter LCD sits away from borders)
    dist_center = abs(cx - 0.50) + abs(cy - 0.48)
    score += max(0.0, (1.0 - dist_center)) * 22.0
    # Contrast bonus (dark digits on lighter LCD background)
    p10, p85 = np.percentile(roi_g, [10, 85])
    if (p85 - p10) >= 35.0:
        score += 18.0
    # Slight bonus for realistic LCD brightness (not jet black, not blown-out white)
    if 65.0 <= med_v <= 205.0 and med_s <= 170.0:
        score += 10.0

    # Extra bonus if the box is dark-bordered inside a brighter meter casing
    pad = max(4, min(h // 3, 14))
    y0, y1 = max(0, y - pad), min(img_h, y + h + pad)
    x0, x1 = max(0, x - pad), min(img_w, x + w + pad)
    border_ring = gray_img[y0:y1, x0:x1]
    if border_ring.mean() > roi_g.mean() + 12.0:
        score += 22.0

    return round(score, 2)


def detect_lcd_region_cv2(bgr_img: np.ndarray, gray_img: np.ndarray) -> dict:
    """
    Locate and rank candidate electricity meter LCD display rectangles.
    Combines:
    1) HSV olive/green-gray LCD backlight segmentation
    2) Adaptive / Otsu dark-panel contour detection
    3) Canny edge rectangle detection
    Returns best cropped LCD region and a list of top ranked candidates.
    """
    h, w = gray_img.shape[:2]
    candidates = []

    # Mask A: Classic green/olive/teal LCD backlight (e.g. static energy meters)
    hsv = cv2.cvtColor(bgr_img, cv2.COLOR_BGR2HSV)
    mask_green_lcd = cv2.inRange(hsv, np.array([28, 22, 35]), np.array([102, 185, 220]))
    kernel_close = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 5))
    kernel_open = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    mask_green_lcd = cv2.morphologyEx(mask_green_lcd, cv2.MORPH_CLOSE, kernel_close)
    mask_green_lcd = cv2.morphologyEx(mask_green_lcd, cv2.MORPH_OPEN, kernel_open)

    # Mask B: Recessed dark-gray LCD screen inside a light meter body
    blurred = cv2.GaussianBlur(gray_img, (5, 5), 0)
    mask_dark_lcd = cv2.adaptiveThreshold(
        blurred, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 41, 12
    )
    mask_dark_lcd = cv2.morphologyEx(mask_dark_lcd, cv2.MORPH_CLOSE, kernel_close)

    # Mask C: Canny edge boxes
    edged = cv2.Canny(blurred, 35, 130)
    mask_edges = cv2.morphologyEx(edged, cv2.MORPH_CLOSE, kernel_close)

    seen_boxes = []
    for method_name, mask in [
        ("hsv_lcd", mask_green_lcd),
        ("dark_panel", mask_dark_lcd),
        ("edge_bezel", mask_edges),
    ]:
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for cnt in sorted(contours, key=cv2.contourArea, reverse=True)[:25]:
            x, y, cw, ch = cv2.boundingRect(cnt)
            # Deduplicate near-identical overlapping boxes
            is_dup = False
            for sx, sy, sw, sh in seen_boxes:
                ix = max(0, min(x + cw, sx + sw) - max(x, sx))
                iy = max(0, min(y + ch, sy + sh) - max(y, sy))
                inter = ix * iy
                union = (cw * ch) + (sw * sh) - inter
                if union > 0 and (inter / union) > 0.65:
                    is_dup = True
                    break
            if is_dup:
                continue

            sc = _score_lcd_candidate(bgr_img, gray_img, x, y, cw, ch)
            if sc > 55.0:
                seen_boxes.append((x, y, cw, ch))
                candidates.append({"bbox": (x, y, cw, ch), "score": sc, "method": method_name})

    candidates.sort(key=lambda c: c["score"], reverse=True)
    if not candidates:
        return {"detected": False, "bbox": None, "score": 0.0, "method": None, "candidates": []}

    best = candidates[0]
    return {
        "detected": True,
        "bbox": best["bbox"],
        "score": best["score"],
        "method": best["method"],
        "candidates": candidates[:3],
    }


def _crop_and_enhance_lcd_cv2(bgr_img: np.ndarray, gray_img: np.ndarray, bbox: tuple) -> dict:
    """Tightly crop LCD display, upscale, denoise, and generate crisp OCR-ready views."""
    img_h, img_w = gray_img.shape[:2]
    x, y, cw, ch = bbox

    # Tiny padding to keep outermost digits intact while excluding outer labels
    pad_x = max(2, int(cw * 0.02))
    pad_y = max(2, int(ch * 0.04))
    x0, y0 = max(0, x - pad_x), max(0, y - pad_y)
    x1, y1 = min(img_w, x + cw + pad_x), min(img_h, y + ch + pad_y)

    roi_bgr = bgr_img[y0:y1, x0:x1]
    roi_gray = gray_img[y0:y1, x0:x1]

    # Upscale small LCD crops so OCR sees crisp ~80px+ tall digits
    scale = 4.0 if ch < 55 else (3.0 if ch < 95 else (2.0 if ch < 160 else 1.0))
    if scale > 1.0:
        roi_bgr = cv2.resize(roi_bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        roi_gray = cv2.resize(roi_gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)

    # Denoise while preserving sharp LCD digit edges
    denoised = cv2.bilateralFilter(roi_gray, 7, 50, 50)
    # Local contrast enhancement (CLAHE)
    clahe = cv2.createCLAHE(clipLimit=2.8, tileGridSize=(8, 8))
    enhanced = clahe.apply(denoised)

    # Otsu binary + slight morphological close to connect thin 7-segment gaps
    _, otsu = cv2.threshold(enhanced, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    morph_k = cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2))
    otsu_clean = cv2.morphologyEx(otsu, cv2.MORPH_CLOSE, morph_k)

    # Adaptive Gaussian threshold (handles uneven shadows/glare on glass cover)
    adaptive = cv2.adaptiveThreshold(
        enhanced, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 10
    )

    # Ensure dark digits on light background for preview & OCR
    preview_img = otsu_clean if otsu_clean.mean() > 110 else cv2.bitwise_not(otsu_clean)

    return {
        "roi_bgr": roi_bgr,
        "enhanced_gray": enhanced,
        "otsu_clean": otsu_clean,
        "adaptive": adaptive,
        "preview": preview_img,
        "candidates": [roi_bgr, enhanced, preview_img, adaptive],
    }


def preprocess_meter_image(
    input_path: str,
    processed_output_path: str,
    blur_threshold: float = 55.0,
) -> dict:
    """
    Detect & tightly crop the electricity meter LCD display, enhance contrast,
    remove noise, and save the cropped LCD preview for user verification.
    """
    with Image.open(input_path) as pil_img:
        pil_img = ImageOps.exif_transpose(pil_img)
        if pil_img.mode not in ("RGB", "L"):
            pil_img = pil_img.convert("RGB")
        max_dim = 1600
        if max(pil_img.size) > max_dim:
            pil_img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        rgb_np = np.array(pil_img.convert("RGB"))
        gray_np = np.array(pil_img.convert("L"))

    if HAS_CV2:
        bgr_np = cv2.cvtColor(rgb_np, cv2.COLOR_RGB2BGR)
        sharpness = float(cv2.Laplacian(gray_np, cv2.CV_64F).var())
        det = detect_lcd_region_cv2(bgr_np, gray_np)

        if det["detected"]:
            enhanced_sets = [
                _crop_and_enhance_lcd_cv2(bgr_np, gray_np, c["bbox"])
                for c in det["candidates"]
            ]
            # Save the top detected LCD crop (high-contrast clean color crop + threshold overlay)
            best_set = enhanced_sets[0]
            cv2.imwrite(processed_output_path, best_set["roi_bgr"])
            # Also save a side-by-side or thresholded image? Keep crisp enhanced LCD gray!
            return {
                "sharpness_score": round(sharpness, 2),
                "is_blurry": bool(sharpness < blur_threshold),
                "roi_detected": True,
                "lcd_score": det["score"],
                "lcd_method": det["method"],
                "lcd_bbox": det["bbox"],
                "preprocessor": f"OpenCV LCD Crop ({det['method']}) + CLAHE + Bilateral Denoise + Otsu",
                "ocr_candidate_sets": [s["candidates"] for s in enhanced_sets],
            }
        else:
            # Do NOT fall back to full image for OCR (would grab watermarks!)
            cv2.imwrite(processed_output_path, gray_np)
            return {
                "sharpness_score": round(sharpness, 2),
                "is_blurry": bool(sharpness < blur_threshold),
                "roi_detected": False,
                "lcd_score": 0.0,
                "lcd_method": None,
                "lcd_bbox": None,
                "preprocessor": "OpenCV (LCD region not confidently detected)",
                "ocr_candidate_sets": [],
            }

    # Pillow fallback if OpenCV is unavailable
    sharpness = _compute_sharpness_numpy(gray_np)
    enh = ImageOps.autocontrast(Image.fromarray(gray_np).filter(ImageFilter.MedianFilter(3)), cutoff=2)
    enh.save(processed_output_path)
    return {
        "sharpness_score": round(sharpness, 2),
        "is_blurry": bool(sharpness < blur_threshold),
        "roi_detected": False,
        "lcd_score": 0.0,
        "lcd_method": None,
        "lcd_bbox": None,
        "preprocessor": "Pillow fallback (OpenCV recommended for LCD cropping)",
        "ocr_candidate_sets": [],
    }


def _parse_lcd_digits(text: str):
    """
    Extract a plausible electricity meter LCD reading (4 to 7 digits, optional 1–2 decimals).
    Strictly rejects watermark text and long 8–12 digit stock image IDs.
    """
    if not text:
        return None
    low = text.lower()
    if any(w in low for w in _WATERMARK_WORDS):
        return None

    cleaned = text.replace(",", ".").replace("O", "0").replace("o", "0")
    cleaned = cleaned.replace("l", "1").replace("I", "1").replace("|", "1")
    cleaned = re.sub(r"(?<=\d)\s+(?=\d)", "", cleaned)
    matches = re.findall(r"\d{4,7}(?:\.\d{1,2})?", cleaned)
    if not matches:
        # Allow 3-digit readings only if no longer plausible match exists
        matches = re.findall(r"\d{3}(?:\.\d{1,2})?", cleaned)
    if not matches:
        return None

    # Prefer 5–7 digit classic LCD meter registers; reject pure >=8 digit strings (stock image IDs)
    valid = [m for m in matches if len(m.split(".")[0]) <= 7]
    if not valid:
        return None
    best = max(valid, key=lambda m: (len(m.split(".")[0]), len(m)))
    try:
        return float(best)
    except ValueError:
        return None


def validate_against_previous_reading(extracted_val, previous_val) -> dict:
    """
    Validate an extracted OCR reading against the user's previous confirmed meter reading.
    Returns accuracy/plausibility metadata SEPARATE from OCR engine confidence.
    """
    if extracted_val is None:
        return {
            "accuracy_status": "unverified",
            "accuracy_label": "Manual Entry Required",
            "accuracy_note": "No LCD reading was extracted automatically.",
        }
    if previous_val is None or previous_val <= 0:
        return {
            "accuracy_status": "baseline",
            "accuracy_label": "First Reading (No Prior Baseline)",
            "accuracy_note": "No previous confirmed reading found to compare against.",
        }

    diff = float(extracted_val) - float(previous_val)
    if diff < 0:
        return {
            "accuracy_status": "lower_than_previous",
            "accuracy_label": "Lower Than Previous Reading",
            "accuracy_note": (
                f"Extracted {extracted_val:,.2f} is {abs(diff):,.2f} kWh below your previous confirmed reading "
                f"({previous_val:,.2f}). Check for misread digits or authorize a meter reset/rollover."
            ),
        }
    if diff > 5000:
        return {
            "accuracy_status": "suspicious_jump",
            "accuracy_label": "Unusually Large Jump",
            "accuracy_note": (
                f"Extracted {extracted_val:,.2f} implies +{diff:,.2f} kWh since your previous reading "
                f"({previous_val:,.2f}). Double-check decimal points or missed/extra digits before confirming."
            ),
        }
    if diff == 0:
        return {
            "accuracy_status": "unchanged",
            "accuracy_label": "Same as Previous Reading",
            "accuracy_note": f"Matches previous reading ({previous_val:,.2f}) — 0.00 kWh consumed.",
        }
    return {
        "accuracy_status": "plausible",
        "accuracy_label": "Plausible Reading",
        "accuracy_note": f"Implies +{diff:,.2f} kWh consumed since previous reading ({previous_val:,.2f}).",
    }


def extract_meter_reading(
    input_path: str,
    processed_output_path: str,
    low_conf_threshold: float = 70.0,
    blur_threshold: float = 55.0,
) -> dict:
    """
    Run LCD-only preprocessing + real OCR extraction.
    - Only extracts digits from the detected LCD display (ignores watermarks/image IDs).
    - If no LCD display is detected reliably, asks the user to crop closer or enter manually.
    - NEVER guesses or fabricates meter readings.
    """
    prep = preprocess_meter_image(
        input_path, processed_output_path, blur_threshold=blur_threshold
    )
    caps = get_ocr_capabilities()

    base_result = {
        "sharpness_score": prep["sharpness_score"],
        "is_blurry": prep["is_blurry"],
        "roi_detected": prep["roi_detected"],
        "lcd_score": prep.get("lcd_score", 0.0),
        "preprocessor": prep["preprocessor"],
        "ocr_engine": None,
        "ocr_raw_text": "",
        "extracted_reading": None,
        "ocr_confidence": None,
        "ocr_status": "unreadable",
        "ocr_error": None,
    }

    # STRICT: If LCD display could not be detected reliably, do NOT scan watermarks/full image!
    if not prep["roi_detected"] or not prep["ocr_candidate_sets"]:
        base_result["ocr_engine"] = prep["preprocessor"]
        base_result["ocr_status"] = "lcd_not_detected"
        base_result["ocr_error"] = (
            "The electricity meter LCD display could not be located reliably. "
            "To avoid reading watermarks or outer labels, please take a closer photo of the "
            "LCD screen or enter the meter reading manually below."
        )
        return base_result

    # 1. RapidOCR ONNX (preferred installed real engine for 7-segment LCDs)
    if caps["has_rapidocr"]:
        try:
            from rapidocr_onnxruntime import RapidOCR

            base_result["ocr_engine"] = f"RapidOCR ONNX (LCD Crop • {prep['lcd_method']})"
            ocr = RapidOCR()
            best_val = None
            best_conf = -1.0
            best_text = ""

            for cand_group in prep["ocr_candidate_sets"]:
                for cand_img in cand_group:
                    inp = cand_img
                    if inp.ndim == 2:
                        inp = cv2.cvtColor(inp.astype(np.uint8), cv2.COLOR_GRAY2BGR)
                    res, _ = ocr(inp)
                    if not res:
                        continue
                    for item in res:
                        if len(item) >= 3:
                            txt = str(item[1]).strip()
                            prob = float(item[2]) * 100.0
                            val = _parse_lcd_digits(txt)
                            if val is not None and prob > best_conf:
                                best_val = val
                                best_conf = prob
                                best_text = txt
                # Stop at the highest-ranked LCD region if we got a strong confident hit
                if best_val is not None and best_conf >= 78.0:
                    break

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
                    "LCD display was cropped, but digits could not be read confidently. "
                    "Please inspect the cropped LCD preview and enter the reading manually."
                )
            return base_result
        except Exception as exc:
            base_result["ocr_status"] = "error"
            base_result["ocr_error"] = f"RapidOCR error: {exc}"
            return base_result

    # 2. Tesseract OCR (if binary exists)
    if caps["has_pytesseract"] and caps["tesseract_binary"]:
        pytesseract.pytesseract.tesseract_cmd = caps["tesseract_binary"]
        base_result["ocr_engine"] = f"Tesseract OCR (LCD Crop • {prep['lcd_method']})"
        best_val = None
        best_conf = -1.0
        best_text = ""
        try:
            for cand_group in prep["ocr_candidate_sets"]:
                for cand_img in cand_group:
                    for psm in (7, 6):
                        data = pytesseract.image_to_data(
                            cand_img,
                            config=f"--oem 3 --psm {psm} -c tessedit_char_whitelist=0123456789.",
                            output_type=pytesseract.Output.DICT,
                        )
                        words = []
                        confs = []
                        for txt, conf in zip(data.get("text", []), data.get("conf", [])):
                            t = str(txt).strip()
                            try:
                                c = float(conf)
                            except (ValueError, TypeError):
                                c = -1.0
                            if t and c >= 0 and re.search(r"\d", t):
                                words.append(t)
                                confs.append(c)
                        joined = " ".join(words)
                        val = _parse_lcd_digits(joined)
                        avg_conf = (sum(confs) / len(confs)) if confs else 0.0
                        if val is not None and avg_conf > best_conf:
                            best_val = val
                            best_conf = avg_conf
                            best_text = joined
                if best_val is not None and best_conf >= 78.0:
                    break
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
                base_result["ocr_error"] = "Could not read LCD digits reliably. Please enter manually."
            return base_result
        except Exception as exc:
            base_result["ocr_status"] = "error"
            base_result["ocr_error"] = f"Tesseract OCR error: {exc}"
            return base_result

    base_result["ocr_engine"] = prep["preprocessor"]
    base_result["ocr_status"] = "engine_unavailable"
    base_result["ocr_error"] = (
        "No OCR engine is available. The LCD display was cropped cleanly — please enter the reading manually."
    )
    return base_result
