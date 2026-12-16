"""Validate an Invoice by combining core, currency, and jurisdiction pack rules."""
from app.extraction.normalize import Invoice
from app.rules.core import register_core_rules
from app.rules.currency import register_currency_rules
from app.rules.packs.generic import GenericPack
from app.rules.registry import Issue, JurisdictionPack, RuleContext, RuleRegistry


def validate_invoice(
    invoice: Invoice,
    ctx: RuleContext,
    pack: JurisdictionPack | None = None,
) -> list[Issue]:
    reg = RuleRegistry()
    register_core_rules(reg)
    register_currency_rules(reg)
    active_pack = pack or GenericPack()
    for rule in active_pack.rules():
        reg.register(rule)
    return reg.run(invoice, ctx)
