"""Prepare an edited query photo without modifying the uploaded file."""

from io import BytesIO

from PIL import Image, ImageOps


def edit_photo(data: bytes, rotation: int = 0, zoom: float = 1.0,
               horizontal: tuple[int, int] = (0, 100),
               vertical: tuple[int, int] = (0, 100)) -> bytes:
    if rotation not in (0, 90, 180, 270) or zoom < 1:
        raise ValueError("Invalid rotation or zoom.")
    if not (0 <= horizontal[0] < horizontal[1] <= 100 and
            0 <= vertical[0] < vertical[1] <= 100):
        raise ValueError("The crop must have a nonzero width and height.")

    with Image.open(BytesIO(data)) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
        image = image.rotate(-rotation, expand=True)
        width, height = image.size
        left = width * horizontal[0] // 100
        top = height * vertical[0] // 100
        right = max(left + 1, width * horizontal[1] // 100)
        bottom = max(top + 1, height * vertical[1] // 100)
        image = image.crop((left, top, right, bottom))
        width, height = image.size
        zoom_width = max(1, round(width / zoom))
        zoom_height = max(1, round(height / zoom))
        left, top = (width - zoom_width) // 2, (height - zoom_height) // 2
        image = image.crop((left, top, left + zoom_width, top + zoom_height))
        output = BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()
