"""Animal photo handling (Step 7).

Every upload is opened, checked, re-saved as a fresh JPEG (so GPS and camera data in the
original are dropped), shrunk to at most 1024 px, and stored under a random file name.
The name the user gave the file is never used, so one upload cannot overwrite another file.
"""
import io
import os
import re
import secrets

from PIL import Image, ImageOps

MAX_PIXELS = 50_000_000          # refuse enormous images (they can use gigabytes of memory)
MAX_SIDE = 1024
NAME_RE = re.compile(r"[0-9a-f]{32}\.jpg")


def save_animal_photo(data, folder):
    """Validate and store a photo. Returns the new file name. Raises ValueError with a
    message that is safe to show to the user."""
    try:
        img = Image.open(io.BytesIO(data))
        if img.format not in ("JPEG", "PNG"):
            raise ValueError("Please use a JPEG or PNG photo")
        if img.width * img.height > MAX_PIXELS:
            raise ValueError("That image is too large. Please use a smaller photo")
        img.load()
    except ValueError:
        raise
    except Exception as exc:                       # not an image, truncated, or corrupt
        raise ValueError("That file is not a readable JPEG or PNG photo") from exc

    img = ImageOps.exif_transpose(img)             # respect the phone's rotation
    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        flat = Image.new("RGB", rgba.size, (255, 255, 255))
        flat.paste(rgba, mask=rgba.split()[3])
        img = flat
    else:
        img = img.convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE))

    os.makedirs(folder, exist_ok=True)
    name = secrets.token_hex(16) + ".jpg"
    img.save(os.path.join(folder, name), "JPEG", quality=85, optimize=True)   # no exif argument: nothing is copied
    return name


def remove_photo(folder, name):
    """Delete a stored photo. Ignores anything that is not one of our own file names."""
    if name and NAME_RE.fullmatch(name):
        try:
            os.remove(os.path.join(folder, name))
        except OSError:
            pass
