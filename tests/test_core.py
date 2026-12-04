import cv2
import numpy as np
from database.connection import connect
from services.search_service import register_image, search

def image_bytes(seed=1):
    rng = np.random.default_rng(seed)
    image = np.zeros((240, 240, 3), dtype=np.uint8)
    for _ in range(80):
        x, y = rng.integers(10, 230, 2)
        cv2.circle(image, (int(x), int(y)), int(rng.integers(2, 8)), (255, 255, 255), -1)
    ok, encoded = cv2.imencode('.png', image)
    assert ok
    return encoded.tobytes()

def test_register_and_group_search(tmp_path):
    db = connect(tmp_path / 'test.db')
    data = image_bytes()
    register_image(db, 'RING1001', 'Rings', data, str(tmp_path / 'images'))
    register_image(db, 'RING1001', 'Rings', image_bytes(2), str(tmp_path / 'images'))
    results = search(db, data)
    assert results[0]['design_code'] == 'RING1001'
    assert len(results) == 1

def test_duplicate_file_is_skipped(tmp_path):
    db = connect(tmp_path / 'test.db')
    data = image_bytes()
    assert register_image(db, 'E1', 'Earrings', data, str(tmp_path / 'images'))[1]
    assert not register_image(db, 'E1', 'Earrings', data, str(tmp_path / 'images'))[1]
