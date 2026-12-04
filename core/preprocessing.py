from io import BytesIO
from PIL import Image, ImageOps
import cv2
import numpy as np

ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP", "BMP"}

def load_image(data: bytes, max_dimension: int = 1024) -> tuple[np.ndarray, int, int]:
    with Image.open(BytesIO(data)) as image:
        image_format = image.format
        image = ImageOps.exif_transpose(image).convert("RGB")
        if image_format not in ALLOWED_FORMATS:
            raise ValueError("Unsupported image format. Use JPG, PNG, WEBP or BMP.")
        image.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)
        array = np.asarray(image)
    bgr = cv2.cvtColor(array, cv2.COLOR_RGB2BGR)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    # Camera images often contain a large, unrelated background. GrabCut is
    # used conservatively: if the detected foreground is implausible, retain
    # the complete image instead of damaging the feature signal.
    if min(gray.shape[:2]) >= 100:
        margin = max(3, int(min(gray.shape[:2]) * 0.03))
        mask = np.zeros(gray.shape, np.uint8)
        bg_model = np.zeros((1, 65), np.float64)
        fg_model = np.zeros((1, 65), np.float64)
        rect = (margin, margin, gray.shape[1] - 2 * margin, gray.shape[0] - 2 * margin)
        try:
            cv2.grabCut(bgr, mask, rect, bg_model, fg_model, 2, cv2.GC_INIT_WITH_RECT)
            foreground = (mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD)
            foreground_ratio = float(np.count_nonzero(foreground)) / foreground.size
            if 0.02 <= foreground_ratio <= 0.95:
                gray = np.where(foreground, gray, 0).astype(np.uint8)
        except cv2.error:
            pass
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    return clahe.apply(gray), image.width, image.height
