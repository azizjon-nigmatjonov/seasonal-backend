"""Uploaded photos: checked, resized and re-encoded.

Re-encoding drops EXIF, which on phone photos holds the GPS position.
"""

import io
import secrets
from pathlib import Path

from fastapi import HTTPException, UploadFile, status
from fastapi.responses import FileResponse

from .settings import get_settings

MAX_BYTES = 8 * 1024 * 1024
MAX_SIDE = 1600


def photo_dir(service: str) -> Path:
    path = get_settings().data_dir / "uploads" / service
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_photo(service: str, file: UploadFile, side: int = MAX_SIDE) -> str:
    from PIL import Image, ImageOps, UnidentifiedImageError

    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, detail="photo_too_large")
    try:
        with Image.open(io.BytesIO(data)) as raw:
            if raw.format not in {"JPEG", "PNG", "WEBP"}:
                raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail="photo_type")
            img = ImageOps.exif_transpose(raw).convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail="photo_unreadable"
        ) from exc
    img.thumbnail((side, side))
    name = f"{secrets.token_hex(12)}.webp"
    img.save(photo_dir(service) / name, "WEBP", quality=82)
    return name


PUBLIC = "public, max-age=600"


def photo_response(service: str, name: str, cache: str = PUBLIC) -> FileResponse:
    """Ten minutes in caches (the website's CDN keeps it too): a photo must be able to go."""
    path = photo_dir(service) / name
    if not is_photo_name(name) or not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="not_found")
    return FileResponse(path, media_type="image/webp", headers={"Cache-Control": cache})


def is_photo_name(name: str) -> bool:
    return name.endswith(".webp") and name[:-5].isalnum()


def delete_photos(service: str, *names: str | None) -> None:
    for name in names:
        if name and is_photo_name(name):
            (photo_dir(service) / name).unlink(missing_ok=True)
