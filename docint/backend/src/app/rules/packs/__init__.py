"""Jurisdiction packs and OCR-based jurisdiction detection."""
from app.reading.types import OcrDoc
from app.rules.packs.bd_vat import BDVatPack
from app.rules.packs.generic import GenericPack
from app.rules.registry import JurisdictionPack


def detect_jurisdiction(
    ocr: OcrDoc, packs: tuple[JurisdictionPack, ...] | None = None, min_conf: float = 0.4
) -> JurisdictionPack:
    """Pick the highest-confidence jurisdiction pack from OCR text, else GENERIC."""
    candidates = packs or (BDVatPack(),)
    best_pack: JurisdictionPack | None = None
    best_score = 0.0
    for pack in candidates:
        score = pack.detect(ocr)
        if score >= min_conf and score > best_score:
            best_score = score
            best_pack = pack
    return best_pack if best_pack is not None else GenericPack()
