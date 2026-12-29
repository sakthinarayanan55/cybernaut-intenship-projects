"""Safe in-database image upload helper (zero server disk writes, Vercel-compatible)."""
import base64

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

MAX_PHOTO_BYTES = 1_500_000  # 1.5 MB raw limit (client JS auto-compresses to ~60 KB)


def _detect_image_mime(data: bytes) -> str | None:
    """Verify image type via magic bytes rather than trusting filename or Content-Type."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def encode_uploaded_photo(uploaded_file=None, resized_data_url: str = "") -> str:
    """
    Accept either a client-compressed data URL (JPEG/PNG/WebP) or a Django UploadedFile.
    Validates magic bytes and size, then returns a safe base64 data URI for DB storage.
    """
    data_url = (resized_data_url or "").strip()
    if data_url.startswith("data:image/"):
        try:
            header, b64_part = data_url.split(",", 1)
            raw = base64.b64decode(b64_part, validate=True)
        except Exception as exc:
            raise ValidationError(_("Invalid image data. Please choose another photo.")) from exc
        if len(raw) > MAX_PHOTO_BYTES:
            raise ValidationError(_("Photo is too large. Please upload an image under 1.5 MB."))
        mime = _detect_image_mime(raw)
        if not mime:
            raise ValidationError(_("Only JPG, PNG, or WebP photos are allowed."))
        return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"

    if uploaded_file:
        if uploaded_file.size > MAX_PHOTO_BYTES:
            raise ValidationError(_("Photo is too large. Please upload an image under 1.5 MB."))
        raw = uploaded_file.read()
        mime = _detect_image_mime(raw)
        if not mime:
            raise ValidationError(_("Only JPG, PNG, or WebP photos are allowed."))
        return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"

    return ""
