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
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    return clahe.apply(gray), image.width, image.height
