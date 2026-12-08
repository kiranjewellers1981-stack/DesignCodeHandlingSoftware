"""Optional deep image embeddings used for robust visual retrieval."""

import numpy as np
import torch
import cv2
from PIL import Image
from transformers import AutoImageProcessor, AutoModel, CLIPModel


_MODELS = {}


def _model(algorithm):
    name = "openai/clip-vit-base-patch32" if algorithm == "CLIP" else "facebook/dinov2-base"
    if algorithm not in _MODELS:
        processor = AutoImageProcessor.from_pretrained(name)
        model = (CLIPModel.from_pretrained(name)
                 if algorithm == "CLIP" else AutoModel.from_pretrained(name))
        model.eval()
        _MODELS[algorithm] = (processor, model)
    return _MODELS[algorithm]


def embed(image: np.ndarray, algorithm: str) -> np.ndarray:
    """Create a normalized CLIP or DINOv2 embedding from a BGR OpenCV image."""
    algorithm = algorithm.upper()
    if algorithm not in {"CLIP", "DINOV2"}:
        raise ValueError(f"Unsupported deep algorithm: {algorithm}")
    processor, model = _model(algorithm)
    if image.ndim == 2:
        rgb = cv2.cvtColor(image, cv2.COLOR_GRAY2RGB)
    else:
        rgb = image[:, :, ::-1].copy()
    inputs = processor(images=Image.fromarray(rgb), return_tensors="pt")
    with torch.inference_mode():
        if algorithm == "CLIP":
            vision_output = model.vision_model(pixel_values=inputs["pixel_values"])
            vector = model.visual_projection(vision_output.pooler_output)[0]
        else:
            output = model(pixel_values=inputs["pixel_values"])
            vector = output.last_hidden_state[:, 0, :][0]
    vector = vector.detach().cpu().numpy().astype("float32")
    return vector / max(float(np.linalg.norm(vector)), 1e-12)


def embed_with_query_augmentations(image: np.ndarray, algorithm: str) -> tuple[np.ndarray, list[np.ndarray]]:
    """Embed one query plus temporary lighting/scale variants.

    Variants are created only in memory; the application still stores one
    reference image and one embedding per design.
    """
    base = embed(image, algorithm)
    if algorithm.upper() != "DINOV2":
        return base, [base]
    variants = [image]
    brighter = cv2.convertScaleAbs(image, alpha=1.08, beta=10)
    darker = cv2.convertScaleAbs(image, alpha=0.92, beta=-8)
    height, width = image.shape[:2]
    if height > 24 and width > 24:
        margin_y, margin_x = int(height * 0.06), int(width * 0.06)
        variants.append(image[margin_y:height - margin_y, margin_x:width - margin_x])
    variants.extend((brighter, darker))
    return base, [embed(variant, algorithm) for variant in variants[1:]]
