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
    assert app.button(key="delete_image_2")
    app.button(key="manage_thumb_button_1").click().run()
    assert not app.exception
    assert app.button(key="delete_image_1")
    app.button(key="delete_image_1").click().run()
    assert not app.exception
    assert not (image_dir / "image0.png").exists()
    assert (image_dir / "image1.png").exists()
    app.button(key="manage_next").click().run()
    assert not app.exception
    assert app.button(key="manage_row_2")


def test_manage_filters_and_save_status(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    db = connect()
    db.execute("INSERT INTO categories(name) VALUES ('Rings'), ('Pendants')")
    db.execute("INSERT INTO designs(design_code, category_id, status) VALUES "
               "('RI_A', 1, 'active'), ('PE_A', 2, 'inactive')")
    db.commit()
    db.close()

    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run()
    app.selectbox(key="manage_category_v2").select("Pendants")
    app.selectbox(key="manage_status").select("Inactive")
    next(button for button in app.button if button.label == "Apply Filters").click().run()
    assert not app.exception
    assert {button.key for button in app.button if (button.key or "").startswith("manage_row_")} == {"manage_row_2"}

    app.button(key="manage_row_2").click().run()
    assert app.text_input(key="manage_code_1").value == "PE_A"
    app.selectbox(key="manage_edit_status_1").select("Active")
    app.button(key="manage_save").click().run()
    assert not app.exception
    assert not any(button.key == "manage_row_2" for button in app.button)

    next(button for button in app.button if button.label == "Reset").click().run()
    assert not app.exception
    assert app.button(key="manage_row_1")
    assert "Active" in app.button(key="manage_row_2").label
