import hashlib, pickle, time
from pathlib import Path
import cv2
import numpy as np
from core.feature_extractor import extract
from core.preprocessing import load_image

def register_image(db, design_code: str, category: str, data: bytes, storage: str = "data/images", algorithm: str = "SIFT"):
    digest = hashlib.sha256(data).hexdigest()
    db.execute("INSERT OR IGNORE INTO categories(name) VALUES (?)", (category,))
    category_id = db.execute("SELECT id FROM categories WHERE name=?", (category,)).fetchone()[0]
    db.execute(
        "INSERT OR IGNORE INTO designs(design_code, category_id) VALUES (?, ?)",
        (design_code, category_id),
    )
    design_id = db.execute("SELECT id FROM designs WHERE design_code=?", (design_code,)).fetchone()[0]
    existing = db.execute("SELECT id FROM design_images WHERE image_hash=?", (digest,)).fetchone()
    if existing:
        return existing[0], False
    image, width, height = load_image(data)
    extracted = {}
    for feature_algorithm in ("SIFT", "ORB", "AKAZE"):
        keypoints, descriptors = extract(image, feature_algorithm)
        if descriptors is not None and len(descriptors) > 0:
            extracted[feature_algorithm] = (keypoints, descriptors)
    if algorithm not in extracted:
        raise ValueError("The image has insufficient visual detail for indexing.")
    folder = Path(storage); folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{digest}.jpg"
    cv2.imwrite(str(path), image)
    image_id = db.execute("INSERT INTO design_images(design_id,image_path,image_hash,width,height) VALUES (?,?,?,?,?)", (design_id, str(path), digest, width, height)).lastrowid
    for feature_algorithm, (keypoints, descriptors) in extracted.items():
        db.execute(
            "INSERT INTO image_features(image_id,algorithm,descriptor,feature_count) VALUES (?,?,?,?)",
            (image_id, feature_algorithm, sqlite3_binary(descriptors), len(keypoints)),
        )
    db.commit()
    return image_id, True

def sqlite3_binary(value):
    return pickle.dumps(value, protocol=pickle.HIGHEST_PROTOCOL)

def search(db, data: bytes, category: str | None = None, algorithm: str = "SIFT", limit: int = 5):
    query, _, _ = load_image(data)
    query_keypoints, query_desc = extract(query, algorithm)
    if query_desc is None: return []
    rows = db.execute("SELECT d.design_code,c.name,i.image_path,f.descriptor FROM image_features f JOIN design_images i ON i.id=f.image_id JOIN designs d ON d.id=i.design_id JOIN categories c ON c.id=d.category_id WHERE f.algorithm=? AND d.status='active' AND (? IS NULL OR c.name=?)", (algorithm, category, category)).fetchall()
    matcher = cv2.BFMatcher(cv2.NORM_L2 if algorithm == "SIFT" else cv2.NORM_HAMMING)
    grouped = {}
    for row in rows:
        # Re-extract reference keypoints so geometric verification has the
        # coordinates needed for a homography check. Stored descriptors are
        # retained for compatibility with the existing database format.
        reference = cv2.imread(str(row["image_path"]), cv2.IMREAD_GRAYSCALE)
        if reference is None:
            continue
        reference_keypoints, reference_desc = extract(reference, algorithm)
        if reference_desc is None:
            continue
        desc = reference_desc
        pairs = matcher.knnMatch(query_desc, desc, k=2)
        good = [m for m, n in pairs if m.distance < 0.75 * n.distance]
        inliers = good
        if len(good) >= 4:
            query_points = np.float32([query_keypoints[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
            reference_points = np.float32([reference_keypoints[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
            _, homography_mask = cv2.findHomography(query_points, reference_points, cv2.RANSAC, 5.0)
            if homography_mask is not None:
                inliers = [match for match, valid in zip(good, homography_mask.ravel()) if valid]
        score = len(inliers) / max(len(query_desc), 1)
        current = grouped.get(row["design_code"])
        result = {"design_code": row["design_code"], "category": row["name"], "image_path": row["image_path"], "score": round(min(score * 100, 100), 2), "valid_matches": len(inliers)}
        if current is None or result["score"] > current["score"]: grouped[row["design_code"]] = result
    return sorted(grouped.values(), key=lambda x: x["score"], reverse=True)[:limit]
