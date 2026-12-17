"""Words with bounding boxes -> structured page layout.

Both the text-layer path and the OCR path produce `W` (word + bbox [+ OCR confidence]); everything here is
shared, so a table found on a clean PDF is found the same way on a scan.

Order of work:
 1. group words into rows (by vertical centre)
 2. find tables: a header row of >=3 separated cells followed by rows that populate those columns
 3. find summary rows: "<label> ...... <amount>" (totals, taxes) so label and amount stay paired
 4. XY-cut the rest (plus each table/summary as one opaque rectangle) into reading-order blocks:
    split on wide horizontal gaps first, then on wide vertical gutters (multi-column boxes)
"""
import re
from dataclasses import dataclass, field
from statistics import median

from app.extraction.schema import Block, Cell, Line, Summary, Table


@dataclass
class W:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    conf: float | None = None
    ink: bool = False  # handwritten (blue ink) text
    raw: str | None = None  # original OCR text when we changed `text` (identifier repair); audit trail

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def h(self) -> float:
        return self.y1 - self.y0


Box = tuple[float, float, float, float]


def union(boxes) -> Box:
    boxes = list(boxes)
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def wbox(words) -> Box:
    return union((w.x0, w.y0, w.x1, w.y1) for w in words)


def median_height(words: list[W]) -> float:
    hs = [w.h for w in words if w.h > 0]
    return median(hs) if hs else 10.0


def group_rows(words: list[W]) -> list[list[W]]:
    rows: list[dict] = []
    for w in sorted(words, key=lambda w: (w.cy, w.x0)):
        if rows and abs(w.cy - rows[-1]["cy"]) <= 0.55 * max(w.h, rows[-1]["h"]):
            r = rows[-1]
            r["words"].append(w)
            r["cy"] = sum(x.cy for x in r["words"]) / len(r["words"])
            r["h"] = max(r["h"], w.h)
        else:
            rows.append({"cy": w.cy, "h": w.h, "words": [w]})
    return [sorted(r["words"], key=lambda w: w.x0) for r in rows]


def split_segments(row: list[W], gap: float) -> list[list[W]]:
    segs: list[list[W]] = [[row[0]]]
    for w in row[1:]:
        if w.x0 - segs[-1][-1].x1 > gap:
            segs.append([w])
        else:
            segs[-1].append(w)
    return segs


def text_of(words: list[W]) -> str:
    return " ".join(w.text for w in words)


# ---------------------------------------------------------------- tables
STOP_WORDS = re.compile(
    r"^(sub\s*-?total\b|total\b|grand\s+total|page\s+sub|igst|cgst|sgst|tax\b|amount\s+due|net\s+(taxable|payable)|"
    r"round(ing)?\s*off|records?\s+\d|notes?\b|dispatch\s+notes|control\s+copy|terms\b|bank\b|settlement\s+memo|"
    r"receipt\s+terms)", re.I)


@dataclass
class FoundTable:
    header_cells: list[list[W]]
    bounds: list[float]  # right boundary of every column except the last
    rows: list[list[list[W]]] = field(default_factory=list)  # row -> column -> words
    row_words: list[W] = field(default_factory=list)

    @property
    def words(self) -> list[W]:
        return [w for c in self.header_cells for w in c] + self.row_words


def _col_of(cx: float, bounds: list[float]) -> int:
    for i, b in enumerate(bounds):
        if cx < b:
            return i
    return len(bounds)


def _header_candidate(segs: list[list[W]]) -> bool:
    if len(segs) < 3:
        return False
    texts = [text_of(s) for s in segs]
    alpha = sum(1 for t in texts if re.search(r"[A-Za-z]", t) or t in {"#", "No."})
    # headers are words; body rows carry codes / numbers, so a segment with a digit means "not a header"
    return alpha >= 0.8 * len(texts) and not any(re.search(r"\d", t) for t in texts)


def find_tables(rows: list[list[W]], mh: float) -> list[FoundTable]:
    gap = 1.0 * mh
    tables: list[FoundTable] = []
    i = 0
    while i < len(rows):
        segs = split_segments(rows[i], gap)
        if median_height(rows[i]) > 1.4 * mh or not _header_candidate(segs):  # tall rows are titles, not headers
            i += 1
            continue
        cells = segs
        bounds = [(cells[k][-1].x1 + cells[k + 1][0].x0) / 2 for k in range(len(cells) - 1)]
        need = max(2, -(-len(cells) // 2))
        t = FoundTable(header_cells=cells, bounds=bounds)
        pitch_prev = None
        j = i + 1
        while j < len(rows):
            row = rows[j]
            rtext = text_of(row)
            cols: dict[int, list[W]] = {}
            for w in row:
                cols.setdefault(_col_of(w.cx, bounds), []).append(w)
            populated = len(cols)
            if STOP_WORDS.match(rtext):
                break
            rsegs = split_segments(row, gap)
            prev_words = [x for c in t.rows[-1] for x in c] if t.rows else [w for c in cells for w in c]
            prev_y = max(w.cy for w in prev_words)
            vgap = min(w.cy for w in row) - prev_y
            # a header-looking row after a visible gap starts the next table
            if t.rows and pitch_prev and vgap > 1.4 * pitch_prev:  # table rows are evenly spaced; a bigger jump ends it
                break
            if not t.rows and vgap > 7 * mh:  # a header with nothing near it is not a table (e.g. its rows were ink)
                break
            if populated >= need:
                pitch_prev = vgap if pitch_prev is None else (pitch_prev + vgap) / 2
                t.rows.append([cols.get(k, []) for k in range(len(cells))])
                t.row_words += row
            elif t.rows and populated == 1 and vgap < (1.9 * pitch_prev if pitch_prev else 2.0 * mh) \
                    and not any(re.fullmatch(r"[\d,.]+", w.text) for w in row):
                k = next(iter(cols))  # wrapped text of the previous row: append to the same column
                t.rows[-1][k] = t.rows[-1][k] + cols[k]
                t.row_words += row
            else:
                break
            j += 1
        if len(t.rows) >= 2:
            tables.append(t)
            i = j
        else:
            i += 1
    return tables


def build_table_block(t: FoundTable, norm) -> Block:
    header = [text_of(c) for c in t.header_cells]
    rows = []
    for r in t.rows:
        rows.append([
            Cell(text=cell_text(c), bbox=norm(wbox(c)) if c else None,
                 confidence=_mean_conf(c)) for c in r])
    box = norm(wbox(t.words))
    lines = [Line(text=" | ".join(header), bbox=box)] + [
        Line(text=" | ".join(c.text for c in r), bbox=box) for r in rows]
    return Block(kind="table", bbox=box, lines=lines, table=Table(header=header, rows=rows))


def _mean_conf(words: list[W]) -> float | None:
    cs = [w.conf for w in words if w.conf is not None]
    return round(sum(cs) / len(cs), 1) if cs else None


# ---------------------------------------------------------------- summary rows
_SUMMARY = re.compile(
    r"^(?P<label>[A-Za-z][A-Za-z0-9 /&%().,\-]*?)[\s:]*(?:INR|Rs\.?|₹|USD)?\s*(?P<amt>\(?-?\d[\d,]*\.\d{2}\)?)(?:\.|\s|$)")


def find_summary_rows(rows: list[list[W]], mh: float) -> list[tuple[list[W], str, str]]:
    """Rows shaped '<label> ... <amount>' outside tables. Returns (row words, label, amount text)."""
    out = []
    for row in rows:
        text = text_of(row)
        m = _SUMMARY.match(text)
        if not m or len(row) > 14:
            continue
        label = m.group("label").strip(" :.-")
        if len(label) < 3 or re.search(r"\d{3,}", label):  # a label with long digit runs is an id, not a label
            continue
        out.append((row, label, m.group("amt")))
    return out


# ---------------------------------------------------------------- reading order (XY-cut)
@dataclass
class Item:
    box: Box
    words: list[W] | None = None  # plain words
    block: Block | None = None  # pre-built table / summary block


def _cut(items: list[Item], axis: int, min_gap: float) -> list[list[Item]] | None:
    lo, hi = (0, 2) if axis == 0 else (1, 3)
    its = sorted(items, key=lambda it: it.box[lo])
    groups, cur, reach = [], [its[0]], its[0].box[hi]
    for it in its[1:]:
        if it.box[lo] - reach >= min_gap:
            groups.append(cur)
            cur, reach = [it], it.box[hi]
        else:
            cur.append(it)
            reach = max(reach, it.box[hi])
    groups.append(cur)
    return groups if len(groups) > 1 else None


def xy_cut(items: list[Item], mh: float) -> list[list[Item]]:
    if len(items) <= 1:
        return [items] if items else []
    parts = _cut(items, 1, 1.6 * mh)  # horizontal gaps first: stack of blocks
    if parts is None:
        parts = _cut(items, 0, 2.5 * mh)  # then vertical gutters: side-by-side boxes
    if parts is None:
        return [items]
    out: list[list[Item]] = []
    for p in parts:
        out += xy_cut(p, mh)
    return out


def cell_text(words: list[W]) -> str:
    """Words of one cell in reading order: line by line (wrapped cells), left to right within a line."""
    return " ".join(text_of(r) for r in group_rows(words))


def lines_of(words: list[W], norm) -> list[Line]:
    """Printed and handwritten words never share a line, even where the handwriting overlaps print."""
    rows = [(r, False) for r in group_rows([w for w in words if not w.ink])]
    rows += [(r, True) for r in group_rows([w for w in words if w.ink])]
    rows.sort(key=lambda rr: (min(w.y0 for w in rr[0]), rr[0][0].x0))
    return [Line(text=text_of(r), bbox=norm(wbox(r)), handwritten=hw) for r, hw in rows]


def analyse(words: list[W], norm) -> list[Block]:
    """norm: callable mapping a native-unit box to the normalised [0,1] box."""
    if not words:
        return []
    mh = median_height([w for w in words if not w.ink] or words)
    plain = [w for w in words if not w.ink]
    ink = [w for w in words if w.ink]
    rows = group_rows(plain)
    items: list[Item] = []
    used: set[int] = set()

    for t in find_tables(rows, mh):
        used.update(id(w) for w in t.words)
        blk = build_table_block(t, norm)
        items.append(Item(box=wbox(t.words), block=blk))
    rows = [r for r in rows if not all(id(w) in used for w in r)]

    sums = find_summary_rows(rows, mh)
    if sums:
        groups: list[list] = []
        for s in sums:
            if groups and s[0][0].cy - groups[-1][-1][0][0].cy < 2.6 * mh:
                groups[-1].append(s)
            else:
                groups.append([s])
        for g in groups:
            ws = [w for row, _, _ in g for w in row]
            used.update(id(w) for w in ws)
            box = wbox(ws)
            blk = Block(kind="summary", bbox=norm(box),
                        lines=[Line(text=text_of(r), bbox=norm(wbox(r))) for r, _, _ in g],
                        summary=[Summary(label=l, amount=a, raw=text_of(r), bbox=norm(wbox(r))) for r, l, a in g])
            items.append(Item(box=box, block=blk))

    rest = [w for w in plain if id(w) not in used]
    items += [Item(box=(w.x0, w.y0, w.x1, w.y1), words=[w]) for w in rest]
    items += [Item(box=(w.x0, w.y0, w.x1, w.y1), words=[w]) for w in ink]

    blocks: list[Block] = []
    for group in xy_cut(items, mh):
        pre = [it.block for it in group if it.block is not None]
        loose = [w for it in group if it.words for w in it.words]
        if len(group) == 1 and pre:
            blocks.append(pre[0])
            continue
        if pre:  # a table/summary inside a group with loose words: emit separately, in y order
            for b in sorted(pre, key=lambda b: b.bbox[1]):
                blocks.append(b)
        if loose:
            blocks.append(Block(kind="text", bbox=norm(wbox(loose)), lines=lines_of(loose, norm)))
    return merge_headings(blocks, norm((0, 0, 0, mh))[3])


def _is_heading(b: Block) -> bool:
    if b.kind != "text" or len(b.lines) != 1 or b.lines[0].handwritten:
        return False
    t = b.lines[0].text
    letters = [c for c in t if c.isalpha()]
    return 3 <= len(t) <= 40 and len(letters) >= 3 and sum(c.isupper() for c in letters) >= 0.8 * len(letters) \
        and not any(c.isdigit() for c in t)


def merge_headings(blocks: list[Block], mh_n: float) -> list[Block]:
    """A short ALL-CAPS line ('SUPPLIER / BILLED FROM') belongs to the box right under it, whatever the padding between
    them looked like to the cut thresholds (which differ between clean PDFs and OCR output)."""
    out = list(blocks)
    for b in [x for x in blocks if _is_heading(x)]:
        cands = [t for t in out if t is not b and t.kind == "text" and t.bbox[1] >= b.bbox[3] - 1e-6
                 and t.bbox[1] - b.bbox[3] <= 8 * mh_n
                 and min(b.bbox[2], t.bbox[2]) - max(b.bbox[0], t.bbox[0]) >= 0.5 * (b.bbox[2] - b.bbox[0])]
        if not cands:
            continue
        t = min(cands, key=lambda x: x.bbox[1])
        t.lines = b.lines + t.lines
        t.bbox = (min(b.bbox[0], t.bbox[0]), b.bbox[1], max(b.bbox[2], t.bbox[2]), t.bbox[3])
        out.remove(b)
    return out


def page_text(blocks: list[Block]) -> str:
    return "\n\n".join("\n".join(l.text for l in b.lines) for b in blocks)
