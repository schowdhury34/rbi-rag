"""Lightweight HTTP index crawler for RBI notification listings."""

import logging
import sys
import time
from pathlib import Path
from urllib.parse import urljoin

import pandas as pd
import requests
from bs4 import BeautifulSoup
from tqdm import tqdm

sys.path.append(str(Path(__file__).parent.parent))
from config import (
    CRAWL_YEAR_FROM,
    MAX_PDFS,
    METADATA_FILE,
    PDF_DIR,
    RBI_BASE_URL,
    RBI_CIRCULAR_INDEX,
    REQUEST_DELAY,
    REQUEST_HEADERS,
    REQUEST_TIMEOUT,
)

RBI_MASTER_CIRCULAR_URL = "https://www.rbi.org.in/Scripts/BS_ViewMasterCirculardetails.aspx"

log = logging.getLogger(__name__)


def _parse_year(date_str: str) -> int | None:
    for part in date_str.replace("-", ".").replace("/", ".").split("."):
        if len(part) == 4 and part.isdigit():
            return int(part)
    return None


class RBICrawler:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update(REQUEST_HEADERS)
        PDF_DIR.mkdir(parents=True, exist_ok=True)

    def fetch_circular_index(self) -> list[dict]:
        log.info("Fetching circular index from %s", RBI_CIRCULAR_INDEX)
        try:
            resp = self.session.get(RBI_CIRCULAR_INDEX, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()
        except requests.RequestException as exc:
            log.error("Failed fetching circular index: %s", exc)
            return []

        soup = BeautifulSoup(resp.text, "html.parser")
        table = soup.find("table", {"class": "tablebg"})
        if not table:
            return []

        records: list[dict] = []
        for row in table.find_all("tr")[1:]:
            cols = row.find_all("td")
            if len(cols) < 4:
                continue
            link = cols[0].find("a", href=True)
            if not link:
                continue

            circ_no = link.get_text(" ", strip=True)
            date_str = cols[1].get_text(strip=True)
            dept = cols[2].get_text(strip=True)
            subject = cols[3].get_text(strip=True)
            detail_url = urljoin(f"{RBI_BASE_URL}/Scripts/", link["href"].strip())
            filename = f"{circ_no.split()[0].replace('/', '_')}_{date_str.replace('.', '_')}.pdf"

            year = _parse_year(date_str)
            if year and year < CRAWL_YEAR_FROM:
                continue

            records.append({
                "circular_no": circ_no,
                "date": date_str,
                "department": dept,
                "subject": subject,
                "detail_url": detail_url,
                "url": detail_url,
                "filename": filename,
            })
            if len(records) >= MAX_PDFS:
                break

        log.info("Discovered %d circulars from index", len(records))
        return records

    def download_pdf(self, detail_url: str, filename: str) -> bool:
        dest = PDF_DIR / filename
        if dest.exists() and dest.read_bytes()[:4] == b"%PDF":
            return True
        try:
            r = self.session.get(detail_url, timeout=REQUEST_TIMEOUT)
            r.raise_for_status()
            soup = BeautifulSoup(r.text, "html.parser")
            pdf_link = soup.find("a", href=lambda h: h and ".pdf" in h.lower())
            if not pdf_link:
                return False
            pdf_url = urljoin(detail_url, pdf_link["href"].strip())
            r2 = self.session.get(pdf_url, timeout=REQUEST_TIMEOUT, stream=True)
            r2.raise_for_status()
            with open(dest, "wb") as fh:
                for chunk in r2.iter_content(8192):
                    fh.write(chunk)
            return dest.read_bytes()[:4] == b"%PDF"
        except Exception as exc:
            log.warning("Failed downloading %s: %s", filename, exc)
            return False

    def run(self) -> pd.DataFrame | None:
        records = self.fetch_circular_index()
        if not records:
            return None

        ok = fail = 0
        for rec in tqdm(records, desc="Downloading circulars"):
            if self.download_pdf(rec["detail_url"], rec["filename"]):
                ok += 1
            else:
                fail += 1
            time.sleep(REQUEST_DELAY)

        df = pd.DataFrame(records)
        df.to_csv(METADATA_FILE, index=False)
        log.info("Crawl finished: %d downloaded, %d failed", ok, fail)
        return df
