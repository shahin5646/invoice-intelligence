"""File validation limits, PDF rasterisation, and OpenCV scan cleanup."""
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageSequence, UnidentifiedImageError

DEFAULT_RASTER_DPI = 200


@dataclass(frozen=True)
class ReadingLimits:
    max_file_mb: int = 10
    max_pages: int = 5
    max_pixels: int = 25_000_000
    raster_dpi: int = DEFAULT_RASTER_DPI
    ocr_lang: str = "en"


@dataclass(frozen=True)
class FileInfo:
    kind: str  # "pdf" | "image"
    size_bytes: int
    pages: int


class FileRejectedError(ValueError):
    """Raised when an untrusted file violates limits or is corrupt."""

    def __init__(self, code: str, reason: str) -> None:
        self.code = code
        self.reason = reason
        super().__init__(f"{code}: {reason}")


def _is_pdf(path: Path, header: bytes) -> bool:
    return header.startswith(b"%PDF-") or path.suffix.lower() == ".pdf"


def _check_pdf(path: Path, limits: ReadingLimits, size_bytes: int) -> FileInfo:
    try:
        doc = pdfium.PdfDocument(str(path))
    except Exception as exc:
        raise FileRejectedError("corrupt", f"unreadable PDF ({exc.__class__.__name__})") from exc

    try:
        pages = len(doc)
        if pages == 0:
            raise FileRejectedError("corrupt", "PDF has 0 pages")
        if pages > limits.max_pages:
            raise FileRejectedError(
                "over_pages", f"page count {pages} exceeds {limits.max_pages} page limit"
            )
        scale = limits.raster_dpi / 72.0
        for idx in range(pages):
            w_pt, h_pt = doc.get_page_size(idx)
            pixels = int(w_pt * scale) * int(h_pt * scale)
            if pixels > limits.max_pixels:
                raise FileRejectedError(
                    "over_pixels",
                    f"page {idx + 1} renders to {pixels} pixels, exceeding {limits.max_pixels} limit",
                )
        return FileInfo(kind="pdf", size_bytes=size_bytes, pages=pages)
    finally:
        doc.close()


def _check_image(path: Path, limits: ReadingLimits, size_bytes: int) -> FileInfo:
    prev_max = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = limits.max_pixels
    try:
        with Image.open(path) as img:
            w, h = img.size
            if w * h > limits.max_pixels:
                raise FileRejectedError(
                    "over_pixels", f"image dimensions {w}x{h} exceed {limits.max_pixels} pixel limit"
                )
            pages = getattr(img, "n_frames", 1)
            if pages > limits.max_pages:
                raise FileRejectedError(
                    "over_pages", f"frame count {pages} exceeds {limits.max_pages} page limit"
                )
            img.verify()
        # Re-open and decode pixel data to catch truncated streams that pass header verify().
        with Image.open(path) as img:
            img.load()
        return FileInfo(kind="image", size_bytes=size_bytes, pages=pages)
    except FileRejectedError:
        raise
    except Image.DecompressionBombError as exc:
        raise FileRejectedError(
            "over_pixels", f"image exceeds {limits.max_pixels} pixel limit"
        ) from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise FileRejectedError("corrupt", f"unreadable image ({exc.__class__.__name__})") from exc
    finally:
        Image.MAX_IMAGE_PIXELS = prev_max


def check_file_limits(path: Path, limits: ReadingLimits | None = None) -> FileInfo:
    """Validate size, page count, pixel cap, and basic readability without OCR."""
    limits = limits or ReadingLimits()
    if not path.is_file():
        raise FileRejectedError("corrupt", "file does not exist")

    size_bytes = path.stat().st_size
    if size_bytes == 0:
        raise FileRejectedError("corrupt", "empty file")

    max_bytes = limits.max_file_mb * 1024 * 1024
    if size_bytes > max_bytes:
        raise FileRejectedError(
            "oversize", f"file size {size_bytes} bytes exceeds {limits.max_file_mb} MB limit"
        )

    with path.open("rb") as fh:
        header = fh.read(8)

    if _is_pdf(path, header):
        return _check_pdf(path, limits, size_bytes)
    return _check_image(path, limits, size_bytes)


def rasterise_pdf(path: Path, dpi: int = DEFAULT_RASTER_DPI) -> list[np.ndarray]:
    """Render each PDF page to a BGR numpy array at the target DPI."""
    doc = pdfium.PdfDocument(str(path))
    scale = dpi / 72.0
    pages: list[np.ndarray] = []
    try:
        for idx in range(len(doc)):
            page = doc[idx]
            bitmap = page.render(scale=scale)
            pil_img = bitmap.to_pil().convert("RGB")
            pages.append(cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR))
    finally:
        doc.close()
    return pages


def load_image_pages(path: Path) -> list[np.ndarray]:
    """Load a single- or multi-frame image into BGR numpy arrays."""
    pages: list[np.ndarray] = []
    with Image.open(path) as img:
        for frame in ImageSequence.Iterator(img):
            rgb = frame.convert("RGB")
            pages.append(cv2.cvtColor(np.array(rgb), cv2.COLOR_RGB2BGR))
    return pages


def _deskew_angle(gray: np.ndarray) -> float:
    """Estimate small skew angle in degrees using foreground pixel minAreaRect."""
    _, thresh = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    coords = cv2.findNonZero(thresh)
    if coords is None or len(coords) < 50:
        return 0.0
    rect = cv2.minAreaRect(coords)
    angle = rect[-1]
    if angle < -45.0:
        angle = -(90.0 + angle)
    elif angle > 45.0:
        angle = 90.0 - angle
    else:
        angle = -angle
    return angle if 0.5 < abs(angle) <= 25.0 else 0.0


MAX_OCR_SIDE = 1800


def cleanup_scan(image: np.ndarray) -> np.ndarray:
    """Downscale oversized scans, apply grayscale CLAHE contrast, denoise, and deskew; return BGR."""
    h0, w0 = image.shape[:2]
    long_side = max(h0, w0)
    if long_side > MAX_OCR_SIDE:
        scale = MAX_OCR_SIDE / float(long_side)
        image = cv2.resize(
            image,
            (max(1, int(round(w0 * scale))), max(1, int(round(h0 * scale)))),
            interpolation=cv2.INTER_AREA,
        )
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    enhanced = clahe.apply(gray)
    denoised = cv2.GaussianBlur(enhanced, (3, 3), 0)

    angle = _deskew_angle(denoised)
    if angle != 0.0:
        h, w = denoised.shape[:2]
        mat = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), -angle, 1.0)
        denoised = cv2.warpAffine(
            denoised, mat, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
        )

    return cv2.cvtColor(denoised, cv2.COLOR_GRAY2BGR)

