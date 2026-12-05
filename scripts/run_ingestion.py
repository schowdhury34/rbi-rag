"""End-to-end ingestion CLI: sync RBI PDFs, parse tables/text, and upsert into Qdrant."""

import argparse
import logging
import shutil
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).parent.parent))
from config import PDF_DIR, QDRANT_LOCAL_DIR, QDRANT_URL
from crawl.pdf_downloader import sync_daily_updates, sync_rbi_policies
from ingest.embedder import Embedder
from ingest.pdf_parser import PDFParser
from utils.logger import setup_logging

setup_logging()
log = logging.getLogger(__name__)


def main() -> None:
    parser = argparse.ArgumentParser(description="RBI circular ingestion pipeline")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of PDFs to parse")
    parser.add_argument("--daily", action="store_true", help="Fast daily sync: fetch and index only new/updated circulars")
    parser.add_argument("--skip-crawl", action="store_true", help="Skip downloading; index local PDFs only")
    parser.add_argument("--rebuild", action="store_true", help="Recreate local Qdrant index from scratch")
    parser.add_argument("--no-tables", action="store_true", help="Disable PDF table-to-Markdown extraction")
    args = parser.parse_args()

    if args.daily:
        log.info("Running daily incremental RBI circular sync...")
        _, new_paths = sync_daily_updates()
        if not new_paths:
            log.info("No new or updated RBI circulars found today.")
            return
        pdf_parser = PDFParser(extract_tables=not args.no_tables)
        documents = []
        for path in new_paths:
            documents.extend(pdf_parser.parse_pdf_to_documents(path))
        if not documents:
            log.warning("New PDFs downloaded (%d) produced no extractable text.", len(new_paths))
            return
        embedder = Embedder()
        for path in new_paths:
            embedder.delete_by_source(path.name)
            if path.stem.startswith("MD_") and not path.stem.endswith("_Archives"):
                embedder.delete_by_source(f"{path.stem}_Archives.pdf")
        added = embedder.embed_and_store(documents, incremental=False)
        log.info("Daily ingestion finished: %d chunks upserted, %d total in store", added, embedder.count())
        return

    if not args.skip_crawl:
        log.info("Syncing RBI policies via Playwright...")
        sync_rbi_policies()
    else:
        existing = [p for p in PDF_DIR.glob("*") if p.suffix.lower() == ".pdf"]
        log.info("Skipping crawl; found %d local PDFs in %s", len(existing), PDF_DIR)

    if args.rebuild and not QDRANT_URL and QDRANT_LOCAL_DIR.exists():
        log.info("Removing existing local Qdrant index at %s", QDRANT_LOCAL_DIR)
        shutil.rmtree(QDRANT_LOCAL_DIR, ignore_errors=True)

    pdf_parser = PDFParser(extract_tables=not args.no_tables)
    documents = pdf_parser.parse_all(limit=args.limit)
    if not documents:
        log.error("No documents extracted; verify PDFs exist in %s", PDF_DIR)
        sys.exit(1)

    embedder = Embedder()
    added = embedder.embed_and_store(documents, incremental=not args.rebuild)
    log.info("Ingestion finished: %d new chunks added, %d total in store", added, embedder.count())


if __name__ == "__main__":
    main()
