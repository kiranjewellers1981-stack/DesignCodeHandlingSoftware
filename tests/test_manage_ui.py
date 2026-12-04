from pathlib import Path

from PIL import Image
from streamlit.testing.v1 import AppTest

from database.connection import connect


def test_manage_pagination_selection_and_image_delete(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    db = connect()
    db.execute("INSERT INTO categories(name) VALUES ('Rings')")
    for number in range(12):
        db.execute("INSERT INTO designs(design_code, category_id) VALUES (?, 1)", (f"RING{number:02}",))
    image_dir = tmp_path / "data" / "images"
    image_dir.mkdir(parents=True)
    for number in range(2):
        path = image_dir / f"image{number}.png"
        Image.new("RGB", (20, 20), (number * 100, 0, 0)).save(path)
        db.execute("INSERT INTO design_images(design_id, image_path, image_hash) VALUES (?, ?, ?)",
                   (12, str(path), f"hash{number}"))
    db.commit()
    db.close()

    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=15).run()
    assert not app.exception
    assert app.button(key="manage_row_12")
    app.button(key="manage_row_12").click().run()
    assert not app.exception
    app.button(key="open_delete_design_12").click().run()
    assert app.button(key="delete_design_12")
    app.button(key="cancel_delete_12").click().run()
    assert not app.exception
    assert not any(button.key == "delete_design_12" for button in app.button)
    assert app.button(key="delete_image_1")
    assert app.button(key="delete_image_2")
    app.button(key="delete_image_1").click().run()
    assert not app.exception
    assert not (image_dir / "image0.png").exists()
    assert (image_dir / "image1.png").exists()
    app.button(key="manage_next").click().run()
    assert not app.exception
    assert app.button(key="manage_row_2")
