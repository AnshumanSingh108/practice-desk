"""Output contract of the extraction pipeline (also the JSON export). All bboxes are normalised to the
page: [x0, y0, x1, y1] in 0..1 with the origin at the top-left. Pages are 1-based. Money, quantities and
dates are strings (exact decimals / ISO dates), `null` means "not present", never zero.
"""
from typing import Any, Literal

from pydantic import BaseModel, Field

SCHEMA_VERSION = "1.0"
BBox = tuple[float, float, float, float]


class Source(BaseModel):
    """Where a value came from. `text` is a verbatim anchor that must occur on the cited page."""
    document_id: str
    page: int
    bbox: BBox
    text: str | None = None


class Cited(BaseModel):
    value: str | None = None  # normalised value (decimal string, ISO date, trimmed text)
    raw: str | None = None  # exactly what the page showed
    source: Source | None = None
    confidence: float | None = None  # OCR confidence 0-100 when the text came from OCR
    needs_review: bool = False
    note: str | None = None
    suggested: str | None = None  # a derivable alternative; NEVER applied automatically


class Flag(BaseModel):
    kind: Literal["low_confidence_ocr", "handwritten", "illegible", "orientation_uncertain", "blank_page", "invalid_format"]
    page: int
    bbox: BBox
    text: str | None = None  # best-effort candidate reading, unverified
    confidence: float | None = None
    needs_review: bool = True
    note: str


class Warning(BaseModel):
    code: str
    severity: Literal["warning", "info"] = "warning"
    message: str
    page: int | None = None
    source: Source | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class Line(BaseModel):
    text: str
    bbox: BBox
    handwritten: bool = False


class Cell(BaseModel):
    text: str
    bbox: BBox | None = None
    confidence: float | None = None


class Table(BaseModel):
    header: list[str]
    rows: list[list[Cell]]


class Summary(BaseModel):
    label: str
    amount: str
    raw: str
    bbox: BBox


class Block(BaseModel):
    kind: Literal["text", "table", "summary"]
    bbox: BBox
    lines: list[Line] = Field(default_factory=list)
    table: Table | None = None
    summary: list[Summary] | None = None


class PageResult(BaseModel):
    page_no: int
    method: Literal["text", "ocr"]
    width: float
    height: float
    text: str
    blocks: list[Block]
    flags: list[Flag] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)  # e.g. "rotated 90 degrees", "deskewed 0.75 degrees"
    words: list[list] | None = None  # [text, x0, y0, x1, y1, conf] normalised; omitted unless requested


class LineItem(BaseModel):
    page: int
    row_index: int
    description: Cited | None = None
    sku: Cited | None = None
    hsn: Cited | None = None
    quantity: Cited | None = None
    uom: Cited | None = None
    unit_price: Cited | None = None
    gst_rate: Cited | None = None
    amount: Cited | None = None
    source: Source
    needs_review: bool = False


class SummaryLine(BaseModel):
    label: str
    kind: Literal["subtotal", "page_subtotal", "tax", "charge", "discount", "total", "other"]
    amount: Cited
    page: int


class Party(BaseModel):
    role: Literal["seller", "bill_to", "ship_to", "manufacturer", "registrant"]
    name: Cited | None = None
    gstin: Cited | None = None
    gstin_format_valid: bool | None = None
    fields: dict[str, Cited] = Field(default_factory=dict)


class Reference(BaseModel):
    label: str
    value: Cited


class Invoice(BaseModel):
    doc_type: Literal["invoice", "credit_note"]
    vendor: Cited | None = None
    invoice_number: Cited | None = None
    date: Cited | None = None
    currency: Cited | None = None
    parties: dict[str, Party] = Field(default_factory=dict)
    references: list[Reference] = Field(default_factory=list)
    line_items: list[LineItem] = Field(default_factory=list)
    summary_lines: list[SummaryLine] = Field(default_factory=list)
    displayed_total: Cited | None = None
    computed: dict[str, str | None] = Field(default_factory=dict)  # rows_total etc.


class KeyValue(BaseModel):
    label: str
    value: Cited
    page: int


class ExtractionResult(BaseModel):
    schema_version: str = SCHEMA_VERSION
    document_id: str
    mime: str
    page_count: int
    pages: list[PageResult]
    doc_type: str = "unknown"  # invoice | credit_note | gst_registration | register | document
    invoice: Invoice | None = None
    registration: Party | None = None
    key_values: list[KeyValue] = Field(default_factory=list)
    warnings: list[Warning] = Field(default_factory=list)
    flags: list[Flag] = Field(default_factory=list)
    pipeline: dict[str, Any] = Field(default_factory=dict)
