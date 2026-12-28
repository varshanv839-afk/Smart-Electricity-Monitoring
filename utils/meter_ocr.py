import os
import re
import shutil

import cv2
import numpy as np
from PIL import Image, ImageFilter, ImageOps

HAS_CV2 = True

try:
    import pytesseract
    HAS_PYTESSERACT = True
except ImportError:
    HAS_PYTESSERACT = False


_TESSERACT_CANDIDATES = [
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    os.path.expandvars(
        r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"
    ),
]

_WATERMARK_WORDS = (
    "istock", "shutterstock", "alamy", "getty",
    "depositphotos", "dreamstime", "123rf",
    "vecteezy", "credit", "photo", "stock",
    "watermark",
)


def _resolve_tesseract_binary():
    path = shutil.which("tesseract")
    if path:
        return path

    for candidate in _TESSERACT_CANDIDATES:
        if candidate and os.path.isfile(candidate):
            return candidate

    return None


def get_ocr_capabilities():
    tess_bin = _resolve_tesseract_binary()

    try:
        import rapidocr_onnxruntime
        has_rapidocr = True
    except ImportError:
        has_rapidocr = False

    try:
        import easyocr
        has_easyocr = True
    except ImportError:
        has_easyocr = False

    return {
        "has_cv2": HAS_CV2,
        "has_pytesseract": HAS_PYTESSERACT,
        "tesseract_binary": tess_bin,
        "has_rapidocr": has_rapidocr,
        "has_easyocr": has_easyocr,
        "can_run_ocr": (
            (HAS_PYTESSERACT and tess_bin is not None)
            or has_rapidocr
            or has_easyocr
        ),
    }


def _compute_sharpness_numpy(gray_arr):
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


def _edge_density_numpy(gray_arr):
    arr = gray_arr.astype(np.float32)

    gx = np.abs(np.diff(arr, axis=1))
    gy = np.abs(np.diff(arr, axis=0))

    h = min(gx.shape[0], gy.shape[0])
    w = min(gx.shape[1], gy.shape[1])

    gx = gx[:h, :w]
    gy = gy[:h, :w]

    mag = np.sqrt(gx * gx + gy * gy)

    return (
        float((mag > 28.0).mean()),
        float((gy > 28.0).mean()),
        float((gx > 28.0).mean()),
    )


def validate_meter_image(input_path, original_filename=""):
    """Validate whether an uploaded image could be an electricity meter photo."""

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
                "reason": "Image resolution is too small to read the meter display.",
                "score": 0.0,
                "diagnostics": {
                    "width": orig_w,
                    "height": orig_h,
                },
            }

        aspect = orig_w / float(orig_h)

        if aspect > 4.5 or aspect < 0.30:
            return {
                "is_valid": False,
                "category_rejected": "bad_aspect",
                "reason": "Unusual image aspect ratio. Please upload a complete meter photo.",
                "score": 5.0,
                "diagnostics": {
                    "aspect_ratio": round(aspect, 2),
                },
            }

        analysis_img = pil_img.convert("RGB")
        analysis_img.thumbnail(
            (640, 640),
            Image.Resampling.BILINEAR,
        )

        rgb = np.array(analysis_img, dtype=np.float32)
        gray = np.array(
            analysis_img.convert("L"),
            dtype=np.float32,
        )

    mean_lum = float(gray.mean())
    std_lum = float(gray.std())

    if std_lum < 12.0:
        return {
            "is_valid": False,
            "category_rejected": "blank",
            "reason": "The image appears blank or solid-colored.",
            "score": 0.0,
            "diagnostics": {
                "mean_lum": round(mean_lum, 1),
                "std_lum": round(std_lum, 1),
            },
        }

    if mean_lum < 18.0:
        return {
            "is_valid": False,
            "category_rejected": "too_dark",
            "reason": "The photo is too dark. Retake it with better lighting.",
            "score": 10.0,
            "diagnostics": {
                "mean_lum": round(mean_lum, 1),
            },
        }

    r = rgb[:, :, 0]
    g = rgb[:, :, 1]
    b = rgb[:, :, 2]

    max_c = np.maximum(np.maximum(r, g), b)
    min_c = np.minimum(np.minimum(r, g), b)

    sat = np.divide(
        max_c - min_c,
        max_c,
        out=np.zeros_like(max_c),
        where=max_c > 0,
    )

    white_ratio = float(
        ((r > 235) & (g > 235) & (b > 235)).mean()
    )

    near_black_ratio = float(
        ((r < 22) & (g < 22) & (b < 22)).mean()
    )

    quant = (rgb // 16).astype(np.int32)
    packed = (
        quant[:, :, 0] * 256
        + quant[:, :, 1] * 16
        + quant[:, :, 2]
    )

    _, counts = np.unique(packed, return_counts=True)

    top3_ratio = float(
        np.sort(counts)[-3:].sum() / packed.size
    )

    flat_h = float(
        (np.abs(np.diff(gray, axis=1)) == 0).mean()
    )

    flat_v = float(
        (np.abs(np.diff(gray, axis=0)) == 0).mean()
    )

    flat_exact_ratio = (flat_h + flat_v) / 2.0

    edge_density, h_ratio, v_ratio = _edge_density_numpy(gray)

    is_screenshot_name = any(
        word in fname_low
        for word in (
            "screenshot",
            "screen_shot",
            "screen-shot",
            "snip",
            "capture_screen",
        )
    )

    if is_screenshot_name and (
        flat_exact_ratio > 0.35 or top3_ratio > 0.45
    ):
        return {
            "is_valid": False,
            "category_rejected": "screenshot",
            "reason": "Screenshots are not accepted. Upload an actual meter photograph.",
            "score": 5.0,
            "diagnostics": {
                "flat_exact": round(flat_exact_ratio, 3),
                "top3_ratio": round(top3_ratio, 3),
            },
        }

    # Detect an LCD before applying background-colour rejection.
    has_lcd = False

    if HAS_CV2:
        bgr_chk = cv2.cvtColor(
            rgb.astype(np.uint8),
            cv2.COLOR_RGB2BGR,
        )

        g_chk = gray.astype(np.uint8)

        det_chk = detect_lcd_region_cv2(
            bgr_chk,
            g_chk,
        )

        has_lcd = bool(
            det_chk["detected"]
            and det_chk["score"] >= 115.0
        )

    # Reject screenshot-like images only if no strong LCD is detected.
    if flat_exact_ratio > 0.68 and (
        white_ratio > 0.40
        or near_black_ratio > 0.40
        or top3_ratio > 0.58
    ):
        if not has_lcd:
            return {
                "is_valid": False,
                "category_rejected": "screenshot",
                "reason": "This image looks like a digital screenshot or UI graphic.",
                "score": 8.0,
                "diagnostics": {
                    "flat_exact": round(flat_exact_ratio, 3),
                    "white_ratio": round(white_ratio, 3),
                },
            }

    mean_sat = float(sat.mean())

    # Document rejection.
    if (
        white_ratio > 0.62
        and mean_sat < 0.08
        and edge_density > 0.03
    ):
        row_dark = (gray < 150).mean(axis=1)

        if int((row_dark > 0.05).sum()) > gray.shape[0] * 0.10:
            return {
                "is_valid": False,
                "category_rejected": "document",
                "reason": "This image appears to be a document or text page.",
                "score": 10.0,
                "diagnostics": {
                    "white_ratio": round(white_ratio, 3),
                    "mean_sat": round(mean_sat, 3),
                },
            }

    # Background colour checks.
    top_half = slice(0, gray.shape[0] // 2)

    sky_blue_ratio = float(
        (
            (b[top_half] > r[top_half] + 25)
            & (b[top_half] > 110)
            & (sat[top_half] > 0.22)
        ).mean()
    )

    foliage_green_ratio = float(
        (
            (g > r + 18)
            & (g > b + 18)
            & (sat > 0.25)
        ).mean()
    )

    high_sat_ratio = float((sat > 0.45).mean())

    # Do not reject based only on background colour if an LCD is detected.
    if not has_lcd:
        if sky_blue_ratio > 0.30 and (
            foliage_green_ratio > 0.12
            or high_sat_ratio > 0.25
        ):
            return {
                "is_valid": False,
                "category_rejected": "landscape",
                "reason": "This image looks like an outdoor landscape or sky photo.",
                "score": 8.0,
                "diagnostics": {
                    "sky_blue": round(sky_blue_ratio, 3),
                    "foliage": round(foliage_green_ratio, 3),
                },
            }

        if foliage_green_ratio > 0.42:
            return {
                "is_valid": False,
                "category_rejected": "landscape",
                "reason": "This image appears to contain mostly outdoor greenery.",
                "score": 10.0,
                "diagnostics": {
                    "foliage": round(foliage_green_ratio, 3),
                },
            }

    # Reject extreme portrait/skin-dominated photos.
    skin_mask = (
        (r > 95)
        & (g > 40)
        & (b > 20)
        & ((max_c - min_c) > 18)
        & (r > g)
        & (r > b)
        & (np.abs(r - g) > 15)
    )

    if (
        float(skin_mask.mean()) > 0.65
        and high_sat_ratio > 0.35
        and mean_sat > 0.35
    ):
        return {
            "is_valid": False,
            "category_rejected": "person_or_portrait",
            "reason": "This photo appears to be a person or portrait, not a meter.",
            "score": 12.0,
            "diagnostics": {
                "skin_ratio": round(float(skin_mask.mean()), 3),
            },
        }

    if edge_density < 0.008:
        return {
            "is_valid": False,
            "category_rejected": "no_display",
            "reason": "No clear meter display or digits could be found.",
            "score": 15.0,
            "diagnostics": {
                "edge_density": round(edge_density, 3),
            },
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


def _score_lcd_candidate(
    bgr_img,
    gray_img,
    x,
    y,
    w,
    h,
    method_name="",
):
    img_h, img_w = gray_img.shape[:2]
    img_area = float(img_h * img_w)
    area = float(w * h)
    area_frac = area / img_area

    if area_frac < 0.003 or area_frac > 0.48:
        return -1.0

    aspect = w / float(h + 1e-6)

    if aspect < 1.65 or aspect > 6.8:
        return -1.0

    cx = (x + w / 2.0) / img_w
    cy = (y + h / 2.0) / img_h

    if cy > 0.90 or cy < 0.06 or cx < 0.08 or cx > 0.92:
        return -1.0

    roi_g = gray_img[y:y + h, x:x + w]
    roi_bgr = bgr_img[y:y + h, x:x + w]

    if roi_g.size == 0:
        return -1.0

    if float(roi_g.std()) < 14.0:
        return -1.0

    gx = np.abs(
        cv2.Sobel(roi_g, cv2.CV_32F, 1, 0, ksize=3)
    )

    gy = np.abs(
        cv2.Sobel(roi_g, cv2.CV_32F, 0, 1, ksize=3)
    )

    vert_edge_density = float((gx > 35.0).mean())
    horiz_edge_density = float((gy > 35.0).mean())

    if vert_edge_density < 0.05:
        return -1.0

    if (
        vert_edge_density > 0.35
        and horiz_edge_density < vert_edge_density * 0.22
    ):
        return -1.0

    hsv = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2HSV)

    h_ch = hsv[:, :, 0]
    s_ch = hsv[:, :, 1]
    v_ch = hsv[:, :, 2]

    med_v = float(np.median(v_ch))

    green_frac = float(
        (
            (h_ch >= 24)
            & (h_ch <= 105)
            & (s_ch >= 20)
            & (s_ch <= 240)
        ).mean()
    )

    amber_frac = float(
        (
            (h_ch >= 8)
            & (h_ch <= 34)
            & (s_ch >= 55)
            & (v_ch >= 80)
        ).mean()
    )

    blue_frac = float(
        (
            (h_ch >= 88)
            & (h_ch <= 135)
            & (s_ch >= 40)
            & (v_ch >= 60)
        ).mean()
    )

    neutral_frac = float(
        (
            (s_ch <= 60)
            & (v_ch >= 75)
            & (v_ch <= 230)
        ).mean()
    )

    black_frac = (
        float((v_ch <= 65).mean())
        if med_v <= 75
        else 0.0
    )

    color_score = max(
        green_frac * 55.0,
        amber_frac * 58.0,
        blue_frac * 52.0,
        neutral_frac * 32.0,
        black_frac * 30.0,
    )

    score = color_score

    score += (
        max(0.0, 1.0 - abs(aspect - 3.3) / 3.2)
        * 22.0
    )

    score += min(vert_edge_density * 130.0, 30.0)
    score += min(horiz_edge_density * 80.0, 16.0)

    dist_center = abs(cx - 0.50) + abs(cy - 0.42)
    score += max(0.0, 1.0 - dist_center) * 24.0

    p10, p90 = np.percentile(roi_g, [10, 90])

    if (p90 - p10) >= 35.0:
        score += 18.0

    if cy > 0.68:
        score -= 22.0

    pad = max(4, min(h // 3, 14))

    y0 = max(0, y - pad)
    y1 = min(img_h, y + h + pad)
    x0 = max(0, x - pad)
    x1 = min(img_w, x + w + pad)

    border_ring = gray_img[y0:y1, x0:x1]

    if abs(float(border_ring.mean()) - float(roi_g.mean())) > 14.0:
        score += 20.0

    if 0.012 <= area_frac <= 0.30:
        score += 12.0

    return round(score, 2)


def detect_lcd_region_cv2(bgr_img, gray_img):
    candidates = []

    hsv = cv2.cvtColor(bgr_img, cv2.COLOR_BGR2HSV)

    kernel_close = cv2.getStructuringElement(
        cv2.MORPH_RECT,
        (9, 5),
    )

    kernel_open = cv2.getStructuringElement(
        cv2.MORPH_RECT,
        (5, 5),
    )

    def clean(mask):
        mask = cv2.morphologyEx(
            mask,
            cv2.MORPH_CLOSE,
            kernel_close,
        )

        return cv2.morphologyEx(
            mask,
            cv2.MORPH_OPEN,
            kernel_open,
        )

    mask_green = clean(
        cv2.inRange(
            hsv,
            np.array([24, 22, 35]),
            np.array([105, 255, 240]),
        )
    )

    mask_amber = clean(
        cv2.inRange(
            hsv,
            np.array([8, 60, 80]),
            np.array([34, 255, 255]),
        )
    )

    mask_blue = clean(
        cv2.inRange(
            hsv,
            np.array([88, 45, 60]),
            np.array([135, 255, 255]),
        )
    )

    blurred = cv2.GaussianBlur(
        gray_img,
        (5, 5),
        0,
    )

    mask_dark = cv2.adaptiveThreshold(
        blurred,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY_INV,
        41,
        12,
    )

    mask_dark = cv2.morphologyEx(
        mask_dark,
        cv2.MORPH_CLOSE,
        kernel_close,
    )

    edged = cv2.Canny(blurred, 35, 130)

    mask_edges = cv2.morphologyEx(
        edged,
        cv2.MORPH_CLOSE,
        kernel_close,
    )

    seen_boxes = []

    masks = [
        ("hsv_green_lcd", mask_green),
        ("hsv_amber_lcd", mask_amber),
        ("hsv_blue_lcd", mask_blue),
        ("dark_panel", mask_dark),
        ("edge_bezel", mask_edges),
    ]

    for method_name, mask in masks:
        contours, _ = cv2.findContours(
            mask,
            cv2.RETR_EXTERNAL,
            cv2.CHAIN_APPROX_SIMPLE,
        )

        for cnt in sorted(
            contours,
            key=cv2.contourArea,
            reverse=True,
        )[:25]:

            x, y, cw, ch = cv2.boundingRect(cnt)

            is_dup = False

            for idx, (sx, sy, sw, sh, old_score) in enumerate(seen_boxes):
                ix = max(
                    0,
                    min(x + cw, sx + sw) - max(x, sx),
                )

                iy = max(
                    0,
                    min(y + ch, sy + sh) - max(y, sy),
                )

                inter = ix * iy
                union = (cw * ch) + (sw * sh) - inter

                if union > 0 and (inter / union) > 0.65:
                    is_dup = True

                    score = _score_lcd_candidate(
                        bgr_img,
                        gray_img,
                        x,
                        y,
                        cw,
                        ch,
                        method_name,
                    )

                    if score > old_score:
                        seen_boxes[idx] = (
                            x, y, cw, ch, score
                        )

                        for candidate in candidates:
                            if candidate["bbox"] == (
                                sx, sy, sw, sh
                            ):
                                candidate.update({
                                    "bbox": (x, y, cw, ch),
                                    "score": score,
                                    "method": method_name,
                                })
                                break

                    break

            if is_dup:
                continue

            score = _score_lcd_candidate(
                bgr_img,
                gray_img,
                x,
                y,
                cw,
                ch,
                method_name,
            )

            if score > 52.0:
                seen_boxes.append(
                    (x, y, cw, ch, score)
                )

                candidates.append({
                    "bbox": (x, y, cw, ch),
                    "score": score,
                    "method": method_name,
                })

    candidates.sort(
        key=lambda item: item["score"],
        reverse=True,
    )

    if not candidates:
        return {
            "detected": False,
            "bbox": None,
            "score": 0.0,
            "method": None,
            "candidates": [],
        }

    best = candidates[0]

    return {
        "detected": True,
        "bbox": best["bbox"],
        "score": best["score"],
        "method": best["method"],
        "candidates": candidates[:4],
    }


def _crop_and_enhance_lcd_cv2(
    bgr_img,
    gray_img,
    bbox,
):
    img_h, img_w = gray_img.shape[:2]

    x, y, cw, ch = bbox

    pad_x = max(2, int(cw * 0.02))
    pad_y = max(2, int(ch * 0.04))

    x0 = max(0, x - pad_x)
    y0 = max(0, y - pad_y)
    x1 = min(img_w, x + cw + pad_x)
    y1 = min(img_h, y + ch + pad_y)

    roi_bgr = bgr_img[y0:y1, x0:x1]
    roi_gray = gray_img[y0:y1, x0:x1]

    scale = (
        4.0 if ch < 55
        else 3.0 if ch < 95
        else 2.0 if ch < 160
        else 1.0
    )

    if scale > 1.0:
        roi_bgr = cv2.resize(
            roi_bgr,
            None,
            fx=scale,
            fy=scale,
            interpolation=cv2.INTER_CUBIC,
        )

        roi_gray = cv2.resize(
            roi_gray,
            None,
            fx=scale,
            fy=scale,
            interpolation=cv2.INTER_CUBIC,
        )

    pad_q = 22

    bg_bgr = [
        int(np.median(roi_bgr[:, :, i]))
        for i in range(3)
    ]

    roi_bgr_pad = cv2.copyMakeBorder(
        roi_bgr,
        pad_q,
        pad_q,
        pad_q,
        pad_q,
        cv2.BORDER_CONSTANT,
        value=bg_bgr,
    )

    denoised = cv2.bilateralFilter(
        roi_gray,
        7,
        50,
        50,
    )

    clahe = cv2.createCLAHE(
        clipLimit=2.8,
        tileGridSize=(8, 8),
    )

    enhanced = clahe.apply(denoised)

    thin_k = cv2.getStructuringElement(
        cv2.MORPH_RECT,
        (3, 3),
    )

    bg_med_g = float(np.median(roi_gray))

    if bg_med_g > 90:
        thick_gray = cv2.erode(
            roi_gray,
            thin_k,
            iterations=1,
        )
    else:
        thick_gray = cv2.dilate(
            roi_gray,
            thin_k,
            iterations=1,
        )

    thick_pad = cv2.copyMakeBorder(
        thick_gray,
        pad_q,
        pad_q,
        pad_q,
        pad_q,
        cv2.BORDER_CONSTANT,
        value=int(bg_med_g),
    )

    rh = thick_gray.shape[0]

    digits_band = thick_gray[int(rh * 0.22):, :]

    digits_band_pad = cv2.copyMakeBorder(
        digits_band,
        pad_q,
        pad_q,
        pad_q,
        pad_q,
        cv2.BORDER_CONSTANT,
        value=int(bg_med_g),
    )

    _, otsu = cv2.threshold(
        enhanced,
        0,
        255,
        cv2.THRESH_BINARY + cv2.THRESH_OTSU,
    )

    morph_k = cv2.getStructuringElement(
        cv2.MORPH_RECT,
        (2, 2),
    )

    otsu_clean = cv2.morphologyEx(
        otsu,
        cv2.MORPH_CLOSE,
        morph_k,
    )

    adaptive = cv2.adaptiveThreshold(
        enhanced,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        31,
        10,
    )

    preview_img = (
        otsu_clean
        if otsu_clean.mean() > 110
        else cv2.bitwise_not(otsu_clean)
    )

    return {
        "roi_bgr": roi_bgr,
        "enhanced_gray": enhanced,
        "otsu_clean": otsu_clean,
        "adaptive": adaptive,
        "preview": preview_img,
        "candidates": [
            roi_bgr_pad,
            thick_pad,
            digits_band_pad,
            enhanced,
            preview_img,
        ],
    }


def preprocess_meter_image(
    input_path,
    processed_output_path,
    blur_threshold=55.0,
):
    with Image.open(input_path) as pil_img:
        pil_img = ImageOps.exif_transpose(pil_img)

        if pil_img.mode not in ("RGB", "L"):
            pil_img = pil_img.convert("RGB")

        max_dim = 1600

        if max(pil_img.size) > max_dim:
            pil_img.thumbnail(
                (max_dim, max_dim),
                Image.Resampling.LANCZOS,
            )

        rgb_np = np.array(
            pil_img.convert("RGB")
        )

        gray_np = np.array(
            pil_img.convert("L")
        )

    if HAS_CV2:
        bgr_np = cv2.cvtColor(
            rgb_np,
            cv2.COLOR_RGB2BGR,
        )

        sharpness = float(
            cv2.Laplacian(
                gray_np,
                cv2.CV_64F,
            ).var()
        )

        det = detect_lcd_region_cv2(
            bgr_np,
            gray_np,
        )

        if det["detected"]:
            enhanced_sets = [
                _crop_and_enhance_lcd_cv2(
                    bgr_np,
                    gray_np,
                    candidate["bbox"],
                )
                for candidate in det["candidates"]
            ]

            best_set = enhanced_sets[0]

            cv2.imwrite(
                processed_output_path,
                best_set["roi_bgr"],
            )

            return {
                "sharpness_score": round(sharpness, 2),
                "is_blurry": bool(sharpness < blur_threshold),
                "roi_detected": True,
                "lcd_score": det["score"],
                "lcd_method": det["method"],
                "lcd_bbox": det["bbox"],
                "preprocessor": (
                    f"OpenCV LCD Crop ({det['method']}) "
                    "+ CLAHE + Bilateral Denoise + Otsu"
                ),
                "ocr_candidate_sets": [
                    item["candidates"]
                    for item in enhanced_sets
                ],
            }

        cv2.imwrite(
            processed_output_path,
            gray_np,
        )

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

    sharpness = _compute_sharpness_numpy(gray_np)

    enh = ImageOps.autocontrast(
        Image.fromarray(gray_np).filter(
            ImageFilter.MedianFilter(3)
        ),
        cutoff=2,
    )

    enh.save(processed_output_path)

    return {
        "sharpness_score": round(sharpness, 2),
        "is_blurry": bool(sharpness < blur_threshold),
        "roi_detected": False,
        "lcd_score": 0.0,
        "lcd_method": None,
        "lcd_bbox": None,
        "preprocessor": "Pillow fallback (OpenCV recommended)",
        "ocr_candidate_sets": [],
    }


def _parse_lcd_digits(text):
    if not text:
        return None

    low = text.lower()

    if any(word in low for word in _WATERMARK_WORDS):
        return None

    cleaned = re.sub(
        r"(?i)\b(kwh|kw|kvarh|kva|hz|ph|ok|v|a|h)\b",
        " ",
        text,
    )

    cleaned = (
        cleaned.replace(",", ".")
        .replace("O", "0")
        .replace("o", "0")
        .replace("l", "1")
        .replace("I", "1")
        .replace("|", "1")
    )

    cleaned = re.sub(
        r"\s*\.\s*",
        ".",
        cleaned,
    )

    cleaned = re.sub(
        r"(?<=\d)\s+(?=\d)",
        "",
        cleaned,
    )

    dec_matches = re.findall(
        r"\d{3,7}\.\d{1,2}",
        cleaned,
    )

    if dec_matches:
        valid_dec = [
            item
            for item in dec_matches
            if len(item.split(".")[0]) <= 7
        ]

        if valid_dec:
            best = max(
                valid_dec,
                key=lambda item: len(item.split(".")[0]),
            )

            try:
                return float(best)
            except ValueError:
                pass

    matches = re.findall(
        r"\d{4,7}",
        cleaned,
    )

    if not matches:
        matches = re.findall(
            r"\d{3}",
            cleaned,
        )

    if not matches:
        return None

    valid = [
        item
        for item in matches
        if len(item) <= 7
    ]

    if not valid:
        return None

    best = max(valid, key=len)

    try:
        return float(best)
    except ValueError:
        return None


def validate_against_previous_reading(
    extracted_val,
    previous_val,
):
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
                f"Extracted {extracted_val:,.2f} is "
                f"{abs(diff):,.2f} kWh below your previous "
                f"confirmed reading ({previous_val:,.2f})."
            ),
        }

    if diff > 5000:
        return {
            "accuracy_status": "suspicious_jump",
            "accuracy_label": "Unusually Large Jump",
            "accuracy_note": (
                f"Extracted {extracted_val:,.2f} implies "
                f"+{diff:,.2f} kWh since your previous reading. "
                "Double-check the digits before confirming."
            ),
        }

    if diff == 0:
        return {
            "accuracy_status": "unchanged",
            "accuracy_label": "Same as Previous Reading",
            "accuracy_note": (
                f"Matches previous reading ({previous_val:,.2f}) "
                "— 0.00 kWh consumed."
            ),
        }

    return {
        "accuracy_status": "plausible",
        "accuracy_label": "Plausible Reading",
        "accuracy_note": (
            f"Implies +{diff:,.2f} kWh consumed since "
            f"previous reading ({previous_val:,.2f})."
        ),
    }


def extract_meter_reading(
    input_path,
    processed_output_path,
    low_conf_threshold=70.0,
    blur_threshold=55.0,
):
    prep = preprocess_meter_image(
        input_path,
        processed_output_path,
        blur_threshold=blur_threshold,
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

    if (
        not prep["roi_detected"]
        or not prep["ocr_candidate_sets"]
    ):
        base_result["ocr_engine"] = prep["preprocessor"]
        base_result["ocr_status"] = "lcd_not_detected"
        base_result["ocr_error"] = (
            "The meter LCD could not be located reliably. "
            "Take a closer photo or enter the reading manually."
        )
        return base_result

    # RapidOCR
    if caps["has_rapidocr"]:
        try:
            from rapidocr_onnxruntime import RapidOCR

            ocr = RapidOCR()

            base_result["ocr_engine"] = (
                f"RapidOCR ONNX (LCD Crop • {prep['lcd_method']})"
            )

            best_val = None
            best_conf = -1.0
            best_text = ""

            for cand_group in prep["ocr_candidate_sets"]:
                for cand_img in cand_group:
                    inp = cand_img

                    if inp.ndim == 2:
                        inp = cv2.cvtColor(
                            inp.astype(np.uint8),
                            cv2.COLOR_GRAY2BGR,
                        )

                    res, _ = ocr(inp)

                    if not res:
                        continue

                    tokens_lr = []

                    for item in res:
                        if len(item) < 3:
                            continue

                        box = item[0]
                        txt = str(item[1]).strip()
                        prob = float(item[2]) * 100.0

                        try:
                            x_center = sum(
                                point[0] for point in box
                            ) / 4.0

                            y_center = sum(
                                point[1] for point in box
                            ) / 4.0

                        except Exception:
                            x_center = 0.0
                            y_center = 0.0

                        tokens_lr.append(
                            (y_center, x_center, txt, prob)
                        )

                        val = _parse_lcd_digits(txt)

                        if val is not None and prob > best_conf:
                            best_val = val
                            best_conf = prob
                            best_text = txt

                    digit_tokens = [
                        item
                        for item in tokens_lr
                        if re.search(r"\d", item[2])
                    ]

                    if len(digit_tokens) >= 2:
                        digit_tokens.sort(
                            key=lambda item: item[1]
                        )

                        joined = " ".join(
                            item[2]
                            for item in digit_tokens
                        )

                        avg_p = sum(
                            item[3]
                            for item in digit_tokens
                        ) / len(digit_tokens)

                        joined_val = _parse_lcd_digits(joined)

                        if joined_val is not None and avg_p > best_conf:
                            best_val = joined_val
                            best_conf = avg_p
                            best_text = joined

                if best_val is not None and best_conf >= 82.0:
                    break

            base_result["ocr_raw_text"] = best_text[:200]

            if best_val is not None:
                base_result["extracted_reading"] = best_val
                base_result["ocr_confidence"] = round(best_conf, 1)

                base_result["ocr_status"] = (
                    "success"
                    if (
                        best_conf >= low_conf_threshold
                        and not prep["is_blurry"]
                    )
                    else "low_confidence"
                )
            else:
                base_result["ocr_status"] = "unreadable"
                base_result["ocr_error"] = (
                    "LCD was detected, but digits could not be read "
                    "confidently. Please enter the reading manually."
                )

            return base_result

        except Exception as exc:
            base_result["ocr_status"] = "error"
            base_result["ocr_error"] = f"RapidOCR error: {exc}"
            return base_result

    # Tesseract
    if (
        caps["has_pytesseract"]
        and caps["tesseract_binary"]
    ):
        pytesseract.pytesseract.tesseract_cmd = (
            caps["tesseract_binary"]
        )

        base_result["ocr_engine"] = (
            f"Tesseract OCR (LCD Crop • {prep['lcd_method']})"
        )

        best_val = None
        best_conf = -1.0
        best_text = ""

        try:
            for cand_group in prep["ocr_candidate_sets"]:
                for cand_img in cand_group:
                    for psm in (7, 6):
                        data = pytesseract.image_to_data(
                            cand_img,
                            config=(
                                "--oem 3 --psm "
                                f"{psm} "
                                "-c tessedit_char_whitelist=0123456789."
                            ),
                            output_type=pytesseract.Output.DICT,
                        )

                        words = []
                        confs = []

                        for txt, conf in zip(
                            data.get("text", []),
                            data.get("conf", []),
                        ):
                            txt = str(txt).strip()

                            try:
                                confidence = float(conf)
                            except (ValueError, TypeError):
                                confidence = -1.0

                            if (
                                txt
                                and confidence >= 0
                                and re.search(r"\d", txt)
                            ):
                                words.append(txt)
                                confs.append(confidence)

                        joined = " ".join(words)
                        val = _parse_lcd_digits(joined)

                        avg_conf = (
                            sum(confs) / len(confs)
                            if confs
                            else 0.0
                        )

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
                    if (
                        best_conf >= low_conf_threshold
                        and not prep["is_blurry"]
                    )
                    else "low_confidence"
                )
            else:
                base_result["ocr_status"] = "unreadable"
                base_result["ocr_error"] = (
                    "Could not read LCD digits reliably. "
                    "Please enter the reading manually."
                )

            return base_result

        except Exception as exc:
            base_result["ocr_status"] = "error"
            base_result["ocr_error"] = f"Tesseract OCR error: {exc}"
            return base_result

    base_result["ocr_engine"] = prep["preprocessor"]
    base_result["ocr_status"] = "engine_unavailable"
    base_result["ocr_error"] = (
        "No OCR engine is available. Please enter the reading manually."
    )

    return base_result