"""Table-aware PDF extraction, normalization, and chunking for RBI circulars."""

import json
import logging
import re
import sys
from collections import Counter
from pathlib import Path

import fitz
import pandas as pd
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from tqdm import tqdm

sys.path.append(str(Path(__file__).parent.parent))
from config import CATALOG_FILE, CHUNK_OVERLAP, CHUNK_SIZE, METADATA_FILE, PDF_DIR

log = logging.getLogger(__name__)

# Suppress noisy MuPDF C-level structure-tree warnings on malformed RBI PDFs
fitz.TOOLS.mupdf_display_errors(False)

MIN_CHUNK_CHARS = 100


def _is_page_number_line(line: str) -> bool:
    s = line.strip()
    if re.fullmatch(r"[-–—]?\s*\d{1,3}\s*[-–—]?", s):
        return True
    return bool(re.fullmatch(r"page\s+\d{1,3}(\s+of\s+\d{1,3})?", s, flags=re.IGNORECASE))


def _extract_year(date_str: str) -> str:
    m = re.search(r"(20\d{2})", str(date_str or ""))
    return m.group(1) if m else ""


def _table_to_markdown(rows: list[list]) -> str:
    """Convert extracted PDF table rows into a compact Markdown table."""
    cleaned_rows: list[list[str]] = []
    for row in rows:
        if not row:
            continue
        cells = [
            re.sub(r"\s+", " ", (str(c) if c is not None else "")).strip().replace("|", "/")
            for c in row
        ]
        if any(cells):
            cleaned_rows.append(cells)

    if len(cleaned_rows) < 2:
        return ""

    ncols = max(len(r) for r in cleaned_rows)
    if ncols < 2:
        return ""

    padded = [r + [""] * (ncols - len(r)) for r in cleaned_rows]
    header = padded[0]
    sep = ["---"] * ncols
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(sep) + " |",
    ]
    for r in padded[1:]:
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


def _overlaps_any(bbox: tuple[float, float, float, float], rects: list[tuple[float, float, float, float]]) -> bool:
    x0, y0, x1, y1 = bbox
    cx = (x0 + x1) / 2.0
    cy = (y0 + y1) / 2.0
    for rx0, ry0, rx1, ry1 in rects:
        if rx0 - 2 <= cx <= rx1 + 2 and ry0 - 2 <= cy <= ry1 + 2:
            return True
    return False


def _extract_page_with_tables(page: fitz.Page) -> str:
    """
    Convert ruled PDF tables into Markdown tables in reading order while keeping
    prose pages fast. Only invokes find_tables(strategy='lines_strict') when the
    page contains enough vector line drawings to hold a real table grid.
    """
    try:
        drawings = page.get_drawings()
        if len(drawings) < 8 or len(drawings) > 500:
            return page.get_text("text")
        finder = page.find_tables(strategy="lines_strict")
        tables = finder.tables if finder else []
    except Exception:
        return page.get_text("text")

    table_items: list[tuple[float, str]] = []
    table_rects: list[tuple[float, float, float, float]] = []

    for tbl in tables:
        try:
            rows = tbl.extract()
        except Exception:
            continue
        md = _table_to_markdown(rows)
        if not md:
            continue
        bbox = tuple(tbl.bbox)
        table_rects.append(bbox)
        table_items.append((bbox[1], md))

    if not table_items:
        return page.get_text("text")

    # Collect non-table text blocks and interleave with Markdown tables by vertical position
    items: list[tuple[float, str]] = list(table_items)
    for block in page.get_text("blocks"):
        if len(block) < 5:
            continue
        bbox = (block[0], block[1], block[2], block[3])
        text = str(block[4]).strip()
        if not text or _overlaps_any(bbox, table_rects):
            continue
        items.append((bbox[1], text))

    items.sort(key=lambda pair: pair[0])
    return "\n\n".join(txt for _, txt in items)


def clean_text(text: str) -> str:
    lines = text.splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()

    if lines and _is_page_number_line(lines[0]):
        lines.pop(0)
    if lines and _is_page_number_line(lines[-1]):
        lines.pop()

    # Drop RBI letterhead/contact/Hindi-garble boilerplate lines (keeps 1-page notifications clean)
    cleaned_lines = []
    for ln in lines:
        s = ln.strip()
        if re.fullmatch(r"[_\-\s]*reserve bank of india[_\-\s]*", s, flags=re.IGNORECASE):
            continue
        if re.fullmatch(r"[_\-\s]*www\.rbi\.org\.in[_\-\s]*", s, flags=re.IGNORECASE):
            continue
        if re.search(r"[\u0900-\u097F]", s):
            continue
        if re.match(r"^(tel|telephone|fax|e-?mail)\s*[:.]", s, flags=re.IGNORECASE):
            continue
        if "rbi never sends mails" in s.lower() or "never keeps or offers funds" in s.lower():
            continue
        cleaned_lines.append(ln)

    cleaned = "\n".join(cleaned_lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip()


def _strip_repeated_headers_footers(raw_pages: list[dict]) -> list[dict]:
    if len(raw_pages) < 4:
        return raw_pages

    first_counts: Counter[str] = Counter()
    last_counts: Counter[str] = Counter()
    for p in raw_pages:
        non_empty = [ln.strip() for ln in p["text"].splitlines() if ln.strip()]
        if not non_empty:
            continue
        if len(non_empty[0]) <= 140:
            first_counts[non_empty[0]] += 1
        if len(non_empty[-1]) <= 140:
            last_counts[non_empty[-1]] += 1

    threshold = max(3, int(len(raw_pages) * 0.30))
    headers = {line for line, cnt in first_counts.items() if cnt >= threshold}
    footers = {line for line, cnt in last_counts.items() if cnt >= threshold}
    if not headers and not footers:
        return raw_pages

    out = []
    for idx, p in enumerate(raw_pages):
        lines = p["text"].splitlines()
        if idx > 0:
            while lines and not lines[0].strip():
                lines.pop(0)
            if lines and lines[0].strip() in headers:
                lines.pop(0)
            while lines and not lines[0].strip():
                lines.pop(0)
            if lines and _is_page_number_line(lines[0]):
                lines.pop(0)
            while lines and not lines[-1].strip():
                lines.pop()
            if lines and lines[-1].strip() in footers:
                lines.pop()
            while lines and not lines[-1].strip():
                lines.pop()
            if lines and _is_page_number_line(lines[-1]):
                lines.pop()
        out.append({"page_num": p["page_num"], "text": "\n".join(lines).strip()})
    return out


_FOOTNOTE_START_RE = re.compile(
    r"^(?:\d{1,2}\s+(?:\(|Substituted|Inserted|Omitted|Amended|Vide|Note|Contingent|With effect|As amended|See\b)|\*+\s*)",
    re.IGNORECASE,
)


def _is_markdown_table_block(block: str) -> bool:
    lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
    return bool(lines) and all(ln.startswith("|") for ln in lines[:2])


def _extract_table_caption(block: str) -> str:
    """Extract a single-cell caption row from a Markdown table if present."""
    for ln in block.splitlines():
        s = ln.strip()
        if not s.startswith("|") or re.fullmatch(r"[\|\-\s]+", s):
            continue
        cells = [c.strip() for c in s.strip("|").split("|") if c.strip()]
        if len(cells) == 1 and 10 <= len(cells[0]) <= 140:
            return cells[0]
        break
    return ""


def _extract_trailing_context(prev_text: str, max_chars: int = 420) -> str:
    """Extract the section heading or lead-in clause from the end of a preceding page."""
    raw_blocks = [b.strip() for b in re.split(r"\n\s*\n", prev_text) if b.strip()]
    if not raw_blocks:
        return ""

    # Drop trailing footnote blocks from the bottom of the preceding page
    blocks = list(raw_blocks)
    while len(blocks) > 1 and _FOOTNOTE_START_RE.match(blocks[-1]):
        blocks.pop()

    # If a trailing footnote paragraph sits directly below a Markdown table, drop it too
    if (
        len(blocks) >= 2
        and _is_markdown_table_block(blocks[-2])
        and (blocks[-1][0].islower() or bool(re.search(r"\b2\s+[A-Z]", blocks[-1])))
    ):
        blocks.pop()

    # Check if the preceding page ended with a Markdown table (multi-page table continuation)
    table_caption = ""
    while blocks and _is_markdown_table_block(blocks[-1]):
        if not table_caption:
            table_caption = _extract_table_caption(blocks[-1])
        blocks.pop()
    while len(blocks) > 1 and _FOOTNOTE_START_RE.match(blocks[-1]):
        blocks.pop()

    if not blocks:
        return table_caption[:max_chars]

    # Prefer the nearest lead-in paragraph ending with a colon in the last few blocks
    lead_idx = len(blocks) - 1
    for idx in range(len(blocks) - 1, max(-1, len(blocks) - 5), -1):
        if blocks[idx].rstrip().endswith(":"):
            lead_idx = idx
            break

    parts: list[str] = []
    # Include an immediately preceding short section heading if present
    if lead_idx > 0:
        prev_blk = " ".join(blocks[lead_idx - 1].split())
        if len(prev_blk) <= 130 and not prev_blk.endswith(".") and not _is_markdown_table_block(blocks[lead_idx - 1]):
            parts.append(prev_blk)

    lead_blk = " ".join(blocks[lead_idx].split())
    parts.append(lead_blk)
    if table_caption and table_caption.lower() not in lead_blk.lower():
        parts.append(table_caption)

    context = "\n".join(parts).strip()
    if len(context) > max_chars:
        context = context[-max_chars:].lstrip()
    return context


def _bridge_cross_page_tables(pages: list[dict]) -> list[dict]:
    """Carry section headings / lead-ins forward when a page begins with a Markdown table."""
    if len(pages) < 2:
        return pages

    bridged = [dict(pages[0])]
    for idx in range(1, len(pages)):
        curr = dict(pages[idx])
        first_line = next((ln.strip() for ln in curr["text"].splitlines() if ln.strip()), "")
        if first_line.startswith("|"):
            lead = _extract_trailing_context(pages[idx - 1]["text"])
            if lead and lead[:60].lower() not in curr["text"][:300].lower():
                curr["text"] = f"{lead}\n\n{curr['text']}"
        bridged.append(curr)
    return bridged


class PDFParser:
    def __init__(self, extract_tables: bool = True):
        self.extract_tables = extract_tables
        self.splitter = RecursiveCharacterTextSplitter(
            chunk_size=CHUNK_SIZE,
            chunk_overlap=CHUNK_OVERLAP,
            separators=["\n\n", "\n", ". ", " ", ""],
        )
        self.meta_map = self._load_metadata()

    def _load_metadata(self) -> dict[str, dict]:
        meta: dict[str, dict] = {}
        if CATALOG_FILE.exists():
            try:
                raw = json.loads(CATALOG_FILE.read_text(encoding="utf-8"))
                for k, v in raw.items():
                    meta[k.lower()] = {
                        "circular_no": str(v.get("circular_no", "") or "").strip(),
                        "date": str(v.get("date", "") or "").strip(),
                        "year": _extract_year(v.get("date", "")),
                        "department": str(v.get("department", "") or "").strip(),
                        "subject": str(v.get("subject", "") or "").strip(),
                        "doc_type": str(v.get("doc_type", "") or "Circular").strip(),
                        "detail_url": str(v.get("detail_url", "") or "").strip(),
                        "pdf_url": str(v.get("pdf_url", "") or "").strip(),
                    }
            except Exception as exc:
                log.warning("Failed reading catalog.json: %s", exc)

        if METADATA_FILE.exists():
            try:
                df = pd.read_csv(METADATA_FILE)
                for _, row in df.iterrows():
                    fn = str(row.get("filename", "") or "").strip().lower()
                    if not fn or fn in meta:
                        continue
                    dt = "" if pd.isna(row.get("date", "")) else str(row.get("date", "")).strip()
                    meta[fn] = {
                        "circular_no": "" if pd.isna(row.get("circular_no", "")) else str(row.get("circular_no", "")).strip(),
                        "date": dt,
                        "year": _extract_year(dt),
                        "department": "" if pd.isna(row.get("department", "")) else str(row.get("department", "")).strip(),
                        "subject": "" if pd.isna(row.get("subject", "")) else str(row.get("subject", "")).strip(),
                        "doc_type": "" if pd.isna(row.get("doc_type", "")) else str(row.get("doc_type", "Circular")).strip(),
                        "detail_url": "" if pd.isna(row.get("detail_url", "")) else str(row.get("detail_url", "")).strip(),
                        "pdf_url": "" if pd.isna(row.get("pdf_url", row.get("url", ""))) else str(row.get("pdf_url", row.get("url", ""))).strip(),
                    }
            except Exception as exc:
                log.warning("Failed reading metadata.csv: %s", exc)

        return meta

    def extract_text(self, pdf_path: Path) -> list[dict]:
        raw_pages: list[dict] = []
        try:
            doc = fitz.open(str(pdf_path))
            if doc.needs_pass:
                log.warning("Skipping password-protected PDF: %s", pdf_path.name)
                doc.close()
                return []

            for num, page in enumerate(doc, 1):
                try:
                    raw = _extract_page_with_tables(page) if self.extract_tables else page.get_text("text")
                    if len(raw.strip()) < 50:
                        continue
                    raw_pages.append({"page_num": num, "text": raw})
                except Exception as exc:
                    log.warning("Page %d error in %s: %s", num, pdf_path.name, exc)
            doc.close()
        except fitz.FileDataError:
            log.error("Corrupted PDF skipped: %s", pdf_path.name)
            return []
        except Exception as exc:
            log.error("Unexpected error reading %s: %s", pdf_path.name, exc)
            return []

        raw_pages = _strip_repeated_headers_footers(raw_pages)
        pages = []
        for p in raw_pages:
            text = clean_text(p["text"])
            if len(text) >= 50:
                pages.append({"page_num": p["page_num"], "text": text})
        return _bridge_cross_page_tables(pages)

    def _get_meta(self, filename: str) -> dict:
        key = filename.lower()
        if key in self.meta_map:
            return dict(self.meta_map[key])
        stem = Path(filename).stem
        return {
            "circular_no": stem,
            "date": "",
            "year": "",
            "department": "RBI Circular",
            "subject": stem,
            "doc_type": "Circular",
            "detail_url": "",
            "pdf_url": "",
        }

    def parse_pdf_to_documents(self, pdf_path: Path) -> list[Document]:
        pages = self.extract_text(pdf_path)
        if not pages:
            return []
        meta = self._get_meta(pdf_path.name)
        docs: list[Document] = []
        for page in pages:
            raw_chunks = [c.strip() for c in self.splitter.split_text(page["text"]) if c.strip()]
            chunk_idx = 0
            for chunk in raw_chunks:
                if len(chunk) < MIN_CHUNK_CHARS:
                    continue
                docs.append(
                    Document(
                        page_content=chunk,
                        metadata={
                            **meta,
                            "source": pdf_path.name,
                            "page": page["page_num"],
                            "chunk_id": chunk_idx,
                        },
                    )
                )
                chunk_idx += 1
        return docs

    def parse_all(self, limit: int | None = None) -> list[Document]:
        seen: set[str] = set()
        pdfs: list[Path] = []
        for p in sorted(PDF_DIR.glob("*")):
            if p.suffix.lower() == ".pdf" and p.name.lower() not in seen:
                seen.add(p.name.lower())
                pdfs.append(p)
        if limit:
            pdfs = pdfs[:limit]

        log.info("Parsing %d PDFs...", len(pdfs))
        all_docs: list[Document] = []
        for p in tqdm(pdfs, desc="Parsing PDFs"):
            all_docs.extend(self.parse_pdf_to_documents(p))
        log.info("Extracted %d chunks from %d PDFs", len(all_docs), len(pdfs))
        return all_docs
