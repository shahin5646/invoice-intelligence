from pydantic import BaseModel, Field


class FieldRef(BaseModel):
    value: str | None = None                              # copied exactly as printed, or null
    evidence: list[str] = Field(default_factory=list)     # line IDs such as "p2.17"

class LineItemRaw(BaseModel):
    description: FieldRef
    item_code: FieldRef                                   # HSN/SAC in India
    quantity: FieldRef
    rate: FieldRef
    discount: FieldRef
    taxable_value: FieldRef
    tax_rate: FieldRef
    amount: FieldRef

class TaxLineRaw(BaseModel):
    label: FieldRef                                       # "CGST", "IGST", "VAT", "SD", ...
    rate: FieldRef
    amount: FieldRef

class InvoiceRaw(BaseModel):                              # LLM-facing: strings only
    document_kind: FieldRef                               # tax invoice, credit note, ...
    supplier_name: FieldRef
    supplier_tax_id: FieldRef
    supplier_pan: FieldRef
    buyer_name: FieldRef
    buyer_tax_id: FieldRef
    invoice_number: FieldRef
    invoice_date: FieldRef
    due_date: FieldRef
    place_of_supply: FieldRef
    reverse_charge: FieldRef
    currency: FieldRef
    secondary_currency: FieldRef
    exchange_rate: FieldRef
    line_items: list[LineItemRaw]
    subtotal: FieldRef
    discount_total: FieldRef
    other_charges: FieldRef                               # freight, packing, ...
    tax_lines: list[TaxLineRaw]
    round_off: FieldRef
    grand_total: FieldRef
    amount_in_words: FieldRef
    bank_account: FieldRef                                # watched for changes (fraud)
