import hashlib, pickle, time
import re
from pathlib import Path
from urllib.request import urlopen
import cv2
import numpy as np
import cloudinary
import cloudinary.uploader
import streamlit as st
from core.feature_extractor import extract
from core.preprocessing import load_image
from cloud_storage import require_cloud_config
from core.deep_features import embed, embed_with_query_augmentations


def record_search_feedback(db, query_hash: str, design_code: str, feedback: str, algorithm: str):
    if feedback not in {"accepted", "rejected"}:
        raise ValueError("feedback must be accepted or rejected")
    db.execute(
        "INSERT INTO search_feedback(query_hash, design_code, feedback, algorithm) VALUES (?,?,?,?)",
        (query_hash, design_code, feedback, algorithm),
    )
    db.commit()


def apply_feedback_ranking(db, results):
    """Apply a small, bounded ranking adjustment from prior human feedback."""
    if not results:
        return results
    rows = db.execute(
        "SELECT design_code, feedback, COUNT(*) AS total FROM search_feedback "
        "GROUP BY design_code, feedback"
    ).fetchall()
    counts = {(row[0], row[1]): row[2] for row in rows}
    adjusted = []
    for result in results:
        accepted = counts.get((result["design_code"], "accepted"), 0)
        rejected = counts.get((result["design_code"], "rejected"), 0)
        adjustment = max(-12.0, min(12.0, (accepted - rejected) * 2.0))
        item = dict(result)
        item["model_score"] = item["score"]
        item["feedback_adjustment"] = round(adjustment, 2)
        item["score"] = round(max(0.0, min(100.0, item["score"] + adjustment)), 2)
        adjusted.append(item)
    return sorted(adjusted, key=lambda item: item["score"], reverse=True)


def next_design_code(db, category: str) -> str:
    """Return the next unused code with an underscore before its three-digit number."""
    row = db.execute(
        "SELECT c.id, p.prefix FROM categories c "
        "JOIN category_prefixes p ON p.category_id=c.id WHERE c.name=?", (category,)
    ).fetchone()
    if not row:
        raise ValueError("Select a category with a configured design code prefix.")
    prefix = row[1]
    separated_prefix = prefix if prefix.endswith("_") else f"{prefix}_"
    code_pattern = re.compile(rf"(?:{re.escape(prefix)}|{re.escape(separated_prefix)})(\d{{3}})")
    used = set()
    # design_code is globally unique, so include legacy/manual codes from any
    # category when looking for the next available suffix.
    for design in db.execute("SELECT design_code FROM designs").fetchall():
        match = code_pattern.fullmatch(design[0])
        if match:
            used.add(int(match.group(1)))
    for number in range(1, 1000):
        if number not in used:
            return f"{separated_prefix}{number:03d}"
    raise ValueError(f"All 999 design codes for the '{category}' prefix are already in use.")


@st.cache_data(ttl=600, max_entries=512, show_spinner=False)
def load_reference_bytes(path: str) -> bytes | None:
    """Cache Cloudinary downloads and local reads during repeated reruns."""
    if path.startswith(("http://", "https://")):
        return urlopen(path, timeout=20).read()
    try:
        return Path(path).read_bytes()
    except OSError:
        return None

def register_image(db, design_code: str, category: str, data: bytes, storage: str = "data/images", algorithm: str = "SIFT"):
    digest = hashlib.sha256(data).hexdigest()
    db.execute("INSERT OR IGNORE INTO categories(name) VALUES (?)", (category,))
    category_id = db.execute("SELECT id FROM categories WHERE name=?", (category,)).fetchone()[0]
    db.execute(
        "INSERT OR IGNORE INTO designs(design_code, category_id) VALUES (?, ?)",
        (design_code, category_id),
    )
    design = db.execute("SELECT id, category_id FROM designs WHERE design_code=?", (design_code,)).fetchone()
    if design["category_id"] != category_id:
        raise ValueError("That design code already belongs to another category.")
    design_id = design["id"]
    existing = db.execute("SELECT id FROM design_images WHERE image_hash=?", (digest,)).fetchone()
    if existing:
        return existing[0], False
    image, width, height = load_image(data)
    extracted = {}
    for feature_algorithm in ("SIFT", "ORB", "AKAZE"):
        keypoints, descriptors = extract(image, feature_algorithm)
        if descriptors is not None and len(descriptors) > 0:
            extracted[feature_algorithm] = (keypoints, descriptors)
    for deep_algorithm in ("CLIP", "DINOV2"):
        extracted[deep_algorithm] = ([], embed(image, deep_algorithm))
    if algorithm not in extracted:
        raise ValueError("The image has insufficient visual detail for indexing.")
    cloud_mode = bool(str(st.secrets.get("CLOUDINARY_CLOUD_NAME", "")).strip())
    if cloud_mode:
        # Validate the complete set before touching the database. A partial
        # Streamlit secret used to cause a late KeyError after feature work.
        config = require_cloud_config()
        cloudinary.config(
            cloud_name=config["CLOUDINARY_CLOUD_NAME"],
            api_key=config["CLOUDINARY_API_KEY"],
            api_secret=config["CLOUDINARY_API_SECRET"],
            secure=True,
        )
        try:
            uploaded = cloudinary.uploader.upload(
                data,
                public_id=f"jewellery-designs/{digest}",
                resource_type="image",
                overwrite=False,
            )
        except Exception as exc:
            raise RuntimeError(f"Cloudinary upload failed: {exc}") from exc
        if not uploaded.get("secure_url"):
            raise RuntimeError("Cloudinary upload returned no secure_url.")
        path = uploaded["secure_url"]
    else:
        folder = Path(storage); folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{digest}.jpg"
        cv2.imwrite(str(path), image)
    inserted = db.execute("INSERT INTO design_images(design_id,image_path,image_hash,width,height) VALUES (?,?,?,?,?)", (design_id, str(path), digest, width, height))
    image_id = inserted.lastrowid
    if image_id is None:
        image_id = db.execute("SELECT id FROM design_images WHERE image_hash=?", (digest,)).fetchone()[0]
    for feature_algorithm, (keypoints, descriptors) in extracted.items():
        db.execute(
            "INSERT INTO image_features(image_id,algorithm,descriptor,feature_count) VALUES (?,?,?,?)",
            (image_id, feature_algorithm, sqlite3_binary(descriptors), len(keypoints) if keypoints else int(descriptors.shape[0])),
        )
    db.commit()
    return image_id, True

def sqlite3_binary(value):
    return pickle.dumps(value, protocol=pickle.HIGHEST_PROTOCOL)


def backfill_deep_embeddings(db) -> int:
    """Create missing CLIP and DINOv2 features for existing images."""
    rows = db.execute(
        "SELECT i.id, i.image_path FROM design_images i "
        "WHERE NOT EXISTS (SELECT 1 FROM image_features f "
        "WHERE f.image_id=i.id AND f.algorithm='CLIP') "
        "OR NOT EXISTS (SELECT 1 FROM image_features f "
        "WHERE f.image_id=i.id AND f.algorithm='DINOV2')"
    ).fetchall()
    created = 0
    for row in rows:
        path = str(row["image_path"])
        data = load_reference_bytes(path)
        if not data:
            continue
        if path.startswith(("http://", "https://")):
            try:
                image, _, _ = load_image(data)
            except (OSError, ValueError):
                continue
        else:
            # Registration saves the processed grayscale image locally.
            image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
            if image is None:
                continue
        for algorithm in ("CLIP", "DINOV2"):
            exists = db.execute(
                "SELECT 1 FROM image_features WHERE image_id=? AND algorithm=?",
                (row["id"], algorithm),
            ).fetchone()
            if exists:
                continue
            vector = embed(image, algorithm)
            db.execute(
                "INSERT INTO image_features(image_id,algorithm,descriptor,feature_count) VALUES (?,?,?,?)",
                (row["id"], algorithm, sqlite3_binary(vector), int(vector.shape[0])),
            )
            created += 1
    db.commit()
    return created

def search(db, data: bytes, category: str | None = None, algorithm: str = "SIFT", limit: int = 5):
    query, _, _ = load_image(data)
    if algorithm.upper() in {"CLIP", "DINOV2"}:
        query_embedding, augmented_embeddings = embed_with_query_augmentations(query, algorithm)
        rows = db.execute("SELECT d.design_code,c.name,i.image_path,f.descriptor FROM image_features f JOIN design_images i ON i.id=f.image_id JOIN designs d ON d.id=i.design_id JOIN categories c ON c.id=d.category_id WHERE f.algorithm=? AND d.status='active' AND (CAST(? AS TEXT) IS NULL OR c.name=CAST(? AS TEXT))", (algorithm.upper(), category, category)).fetchall()
        grouped = {}
        for row in rows:
            reference = pickle.loads(row["descriptor"])
            scores = [float(np.dot(query_embedding, reference))]
            if algorithm.upper() == "DINOV2":
                scores.extend(float(np.dot(variant, reference)) for variant in augmented_embeddings)
            # Keep the original view dominant while allowing temporary
            # variants to recover from lighting or scale differences.
            score = scores[0] + 0.3 * (max(scores) - scores[0])
            result = {"design_code": row["design_code"], "category": row["name"], "image_path": row["image_path"], "score": round(max(0.0, min(score, 1.0)) * 100, 2), "valid_matches": 0}
            current = grouped.get(row["design_code"])
            if current is None or result["score"] > current["score"]:
                grouped[row["design_code"]] = result
        return sorted(grouped.values(), key=lambda x: x["score"], reverse=True)[:limit]
    query_keypoints, query_desc = extract(query, algorithm)
    if query_desc is None: return []
    rows = db.execute("SELECT d.design_code,c.name,i.image_path,f.descriptor FROM image_features f JOIN design_images i ON i.id=f.image_id JOIN designs d ON d.id=i.design_id JOIN categories c ON c.id=d.category_id WHERE f.algorithm=? AND d.status='active' AND (CAST(? AS TEXT) IS NULL OR c.name=CAST(? AS TEXT))", (algorithm, category, category)).fetchall()
    matcher = cv2.BFMatcher(cv2.NORM_L2 if algorithm == "SIFT" else cv2.NORM_HAMMING)
    grouped = {}
    for row in rows:
        # Re-extract reference keypoints so geometric verification has the
        # coordinates needed for a homography check. Stored descriptors are
        # retained for compatibility with the existing database format.
        reference_path = str(row["image_path"])
        reference_data = load_reference_bytes(reference_path)
        reference = (cv2.imdecode(np.frombuffer(reference_data, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
                     if reference_data else None)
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
