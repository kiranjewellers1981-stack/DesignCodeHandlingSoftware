import pickle
import sqlite3

import cv2
import numpy as np
import pytest

from database.connection import SCHEMA
from services import search_service as service


@pytest.fixture
def catalog():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    db.execute("INSERT INTO categories(name) VALUES ('Rings')")
    db.execute("INSERT INTO designs(design_code, category_id) VALUES ('R1', 1)")
    yield db
    db.close()


def test_backfill_prepares_cloud_original_and_local_processed_copy(catalog, tmp_path, monkeypatch):
    # Use a small color photo to make the preprocessing comparison deterministic.
    photo = np.random.default_rng(12).integers(0, 256, (64, 64, 3), dtype=np.uint8)
    original = cv2.imencode(".png", photo)[1].tobytes()
    processed, _, _ = service.load_image(original)
    local_path = tmp_path / "processed.jpg"
    assert cv2.imwrite(str(local_path), processed)
    cloud_path = "https://example.invalid/original.png"
    catalog.executemany(
        "INSERT INTO design_images(design_id, image_path, image_hash) VALUES (1, ?, ?)",
        [(cloud_path, "cloud"), (str(local_path), "local")],
    )
    read_reference = service.load_reference_bytes
    monkeypatch.setattr(service, "load_reference_bytes",
                        lambda path: original if path == cloud_path else read_reference(path))
    # Store the exact model input in place of a vector; no model download required.
    monkeypatch.setattr(service, "embed", lambda image, algorithm: image)
    assert service.backfill_deep_embeddings(catalog) == 4
    rows = catalog.execute(
        "SELECT descriptor FROM image_features WHERE algorithm='DINOV2' ORDER BY image_id"
    ).fetchall()
    np.testing.assert_array_equal(pickle.loads(rows[0][0]), processed)
    np.testing.assert_array_equal(pickle.loads(rows[1][0]), cv2.imread(str(local_path), 0))
    assert service.backfill_deep_embeddings(catalog) == 0


@pytest.mark.parametrize(("variant", "expected"), [(0.5, 80), (0.9, 83)])
def test_dino_variants_only_boost_original_score(catalog, monkeypatch, variant, expected):
    catalog.execute("INSERT INTO design_images(design_id, image_path, image_hash) VALUES (1, 'p', 'h')")
    catalog.execute(
        "INSERT INTO image_features(image_id, algorithm, descriptor, feature_count) VALUES (1, 'DINOV2', ?, 2)",
        (pickle.dumps(np.array([1.0, 0.0])),),
    )
    monkeypatch.setattr(service, "embed_with_query_augmentations",
                        lambda image, algorithm: (np.array([0.8, 0.6]), [np.array([variant, 0.0])]))
    photo = cv2.imencode(".png", np.zeros((16, 16), np.uint8))[1].tobytes()
    assert service.search(catalog, photo, algorithm="DINOv2")[0]["score"] == expected
