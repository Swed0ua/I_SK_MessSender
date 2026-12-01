from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings

_ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._\- ()а-яА-ЯіїєґІЇЄҐ]+$")


@dataclass(frozen=True)
class PhotoItem:
    name: str
    url: str
    size: int
    mtime: float


def photos_dir() -> Path:
    raw = (getattr(settings, "PHOTOS_DIR", None) or "").strip()
    path = Path(raw) if raw else Path(settings.BASE_DIR) / "photos"
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def public_base_url() -> str:
    base = (getattr(settings, "PHOTOS_PUBLIC_BASE_URL", None) or "").strip()
    return (base or "http://doc.smart-kasa.com/photos").rstrip("/")


def photo_url(name: str) -> str:
    return f"{public_base_url()}/{name}"


def sanitize_filename(name: str) -> str:
    base = Path(name or "").name.strip()
    if not base or base in {".", ".."} or "/" in base or "\\" in base:
        raise ValueError("invalid filename")
    if not _SAFE_NAME_RE.match(base):
        raise ValueError("filename has unsupported characters")
    ext = Path(base).suffix.lower()
    if ext not in _ALLOWED_EXT:
        raise ValueError("unsupported file type")
    return base


def list_photos(*, page: int = 1, page_size: int = 50) -> tuple[list[PhotoItem], int]:
    page = max(1, page)
    page_size = min(100, max(1, page_size))
    root = photos_dir()
    files = [
        p
        for p in root.iterdir()
        if p.is_file() and p.suffix.lower() in _ALLOWED_EXT
    ]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    total = len(files)
    start = (page - 1) * page_size
    chunk = files[start : start + page_size]
    items = [
        PhotoItem(
            name=p.name,
            url=photo_url(p.name),
            size=p.stat().st_size,
            mtime=p.stat().st_mtime,
        )
        for p in chunk
    ]
    return items, total


def save_photo(*, filename: str, data: bytes) -> tuple[PhotoItem, bool]:
    name = sanitize_filename(filename)
    if not data:
        raise ValueError("empty file")
    path = photos_dir() / name
    if path.exists():
        st = path.stat()
        return (
            PhotoItem(name=name, url=photo_url(name), size=st.st_size, mtime=st.st_mtime),
            False,
        )
    path.write_bytes(data)
    st = path.stat()
    return (
        PhotoItem(name=name, url=photo_url(name), size=st.st_size, mtime=st.st_mtime),
        True,
    )


def delete_photo(name: str) -> None:
    safe = sanitize_filename(name)
    path = photos_dir() / safe
    if not path.is_file():
        raise FileNotFoundError(safe)
    path.unlink()
