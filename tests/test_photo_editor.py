from io import BytesIO

import pytest
from PIL import Image

from core.photo_editor import edit_photo


def test_crop_zoom_and_rotation_apply_to_output():
    source = Image.new("RGB", (100, 60), "red")
    source.paste("blue", (50, 0, 100, 60))
    data = BytesIO()
    source.save(data, format="PNG")

    edited = edit_photo(data.getvalue(), rotation=90, zoom=2.0,
                        horizontal=(0, 100), vertical=(50, 100))
    with Image.open(BytesIO(edited)) as image:
        assert image.size == (30, 25)
        assert image.getpixel((15, 12)) == (0, 0, 255)


def test_zero_width_crop_is_rejected():
    with pytest.raises(ValueError, match="nonzero"):
        edit_photo(b"unused", horizontal=(50, 50))
