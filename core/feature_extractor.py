import cv2
import numpy as np

def create_extractor(algorithm: str = "SIFT"):
    algorithm = algorithm.upper()
    if algorithm == "SIFT":
        return cv2.SIFT_create()
    if algorithm == "ORB":
        return cv2.ORB_create(nfeatures=1500)
    if algorithm == "AKAZE":
        return cv2.AKAZE_create()
    raise ValueError(f"Unsupported algorithm: {algorithm}")

def extract(image: np.ndarray, algorithm: str = "SIFT") -> tuple[list, np.ndarray | None]:
    keypoints, descriptors = create_extractor(algorithm).detectAndCompute(image, None)
    return keypoints or [], descriptors
