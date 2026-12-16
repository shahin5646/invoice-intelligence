"""Shared reading output types matching docs/architecture.md §6.2."""
from dataclasses import dataclass


@dataclass(frozen=True)
class OcrLine:
    page: int
    line_id: str
    text: str
    bbox: tuple[float, float, float, float]  # normalised [x0, y0, x1, y1] in 0..1
    conf: float
    source: str                              # "text_layer" | "paddleocr" | "tesseract"


@dataclass(frozen=True)
class OcrDoc:
    lines: list[OcrLine]
    page_count: int
    source: str

    def to_numbered_text(self) -> str:
        return "\n".join(f"{line.line_id} {line.text}" for line in self.lines)

    def has_usable_text(self, min_chars: int = 20) -> bool:
        return sum(len(line.text.strip()) for line in self.lines) >= min_chars
