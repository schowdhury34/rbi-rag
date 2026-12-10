"""Playwright-based RBI policy downloader and metadata catalog builder."""

import argparse
from datetime import datetime
import json
import logging
import re
import shutil
import sys
import time
from pathlib import Path
from urllib.parse import urljoin

import pandas as pd
import requests
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

sys.path.append(str(Path(__file__).parent.parent))
from config import CATALOG_FILE, METADATA_FILE, PDF_DIR, RBI_BASE_URL, RBI_CIRCULAR_INDEX, REQUEST_TIMEOUT

log = logging.getLogger(__name__)

MASTER_CIRCULAR_URL = "https://www.rbi.org.in/Scripts/BS_ViewMasterCirculardetails.aspx"
MASTER_DIRECTION_INDEX_URL = "https://www.rbi.org.in/Scripts/BS_ViewMasterDirections.aspx"
MASTER_DIRECTION_DETAIL = "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id={id}"
NOTIFICATIONS_ARCHIVE_URL = "https://www.rbi.org.in/Scripts/NotificationUser.aspx"

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

# Curated core Master Directions spanning all major Indian banking & regulatory domains.
# Format: direction_id -> (subject, department, updated_year_hint)
CURATED_MASTER_DIRECTIONS: dict[int, tuple[str, str, str]] = {
    # Existing core directions
    12799: ("Priority Sector Lending - Targets and Classification Directions, 2025", "Financial Inclusion and Development Department", "2025"),
    13149: ("Commercial Banks - Interest Rates on Advances Directions, 2025", "Department of Regulation", "2025"),
    13157: ("Commercial Banks - Interest Rate on Deposits Directions, 2025", "Department of Regulation", "2025"),
    12702: ("Fraud Risk Management in Commercial Banks Directions", "Department of Supervision", "2025"),
    12703: ("Fraud Risk Management in Urban Cooperative Banks Directions", "Department of Supervision", "2025"),
    10477: ("Frauds - Classification and Reporting by Commercial Banks Directions", "Department of Supervision", "2025"),
    12939: ("Housing Finance Companies Directions, 2025", "Department of Regulation", "2025"),
    12933: ("NBFC - Microfinance Institutions Directions, 2025", "Department of Regulation", "2025"),
    10201: ("Master Direction - Import of Goods and Services", "Foreign Exchange Department", "2025"),
    10395: ("Master Direction - Export of Goods and Services", "Foreign Exchange Department", "2025"),

    # Commercial Banks - Core Prudential, KYC, Reserves, Credit & Stressed Assets
    13141: ("Commercial Banks - Know Your Customer (KYC) Directions, 2025", "Department of Regulation", "2026"),
    13160: ("Commercial Banks - Cash Reserve Ratio (CRR) and Statutory Liquidity Ratio (SLR) Directions, 2025", "Department of Regulation", "2026"),
    13147: ("Commercial Banks - Asset Liability Management (LCR & NSFR) Directions, 2025", "Department of Regulation", "2025"),
    13145: ("Commercial Banks - Resolution of Stressed Assets Directions, 2025", "Department of Regulation", "2026"),
    13146: ("Commercial Banks - Income Recognition, Asset Classification and Provisioning Directions, 2025", "Department of Regulation", "2026"),
    13159: ("Commercial Banks - Prudential Norms on Capital Adequacy Directions, 2025", "Department of Regulation", "2026"),
    13156: ("Commercial Banks - Credit Facilities (Digital Lending, Gold Loans, Co-lending) Directions, 2025", "Department of Regulation", "2026"),
    13155: ("Commercial Banks - Credit Cards and Debit Cards: Issuance and Conduct Directions, 2025", "Department of Regulation", "2026"),
    13163: ("Commercial Banks - Digital Banking Channels Authorisation Directions, 2025", "Department of Regulation", "2025"),
    13139: ("Commercial Banks - Managing Risks in Outsourcing Directions, 2025", "Department of Regulation", "2025"),
    13140: ("Commercial Banks - Responsible Business Conduct Directions, 2025", "Department of Regulation", "2026"),
    13144: ("Commercial Banks - Treatment of Wilful Defaulters and Large Defaulters Directions, 2025", "Department of Regulation", "2025"),
    13152: ("Commercial Banks - Concentration Risk Management Directions, 2025", "Department of Regulation", "2026"),
    13153: ("Commercial Banks - Credit Risk Management Directions, 2025", "Department of Regulation", "2026"),
    13154: ("Commercial Banks - Credit Information Reporting Directions, 2025", "Department of Regulation", "2026"),
    13161: ("Commercial Banks - Governance Directions, 2025", "Department of Regulation", "2026"),
    13138: ("Commercial Banks - Climate Finance and Management of Climate Change Risks Directions, 2025", "Department of Regulation", "2025"),
    13168: ("Universal Banks - Licensing Guidelines, 2025", "Department of Regulation", "2026"),
    13271: ("Commercial Banks - Internal Ombudsman Directions, 2026", "Consumer Education and Protection Department", "2026"),
    13641: ("Commercial Banks - Fraud Risk Management Directions, 2026", "Department of Supervision", "2026"),
    13642: ("Commercial Banks - Digital Payment Security Controls Directions, 2026", "Department of Supervision", "2026"),
    13643: ("Commercial Banks - Cybersecurity, Technology Risk, Resilience and Assurance Framework Directions, 2026", "Department of Supervision", "2026"),
    13645: ("Commercial Banks - Compliance Function Directions, 2026", "Department of Supervision", "2026"),
    13705: ("Commercial Banks - Minimum Capital Requirements for Market Risk Directions, 2026", "Department of Regulation", "2026"),
    13399: ("Commercial Banks - Capital Charge for Credit Risk (Standardised Approach) Directions, 2026", "Department of Regulation", "2026"),
    13522: ("Commercial Banks - Kisan Credit Card (KCC) Scheme Directions, 2026", "Financial Inclusion and Development Department", "2026"),
    11060: ("Master Direction - Lending to Micro, Small & Medium Enterprises (MSME) Sector", "Financial Inclusion and Development Department", "2026"),

    # NBFCs & Financial Intermediaries
    12965: ("NBFCs - Registration, Exemptions and Scale Based Regulation Framework Directions, 2025", "Department of Regulation", "2026"),
    12943: ("NBFCs - Know Your Customer (KYC) Directions, 2025", "Department of Regulation", "2026"),
    12957: ("NBFCs - Credit Facilities Directions, 2025", "Department of Regulation", "2026"),
    12958: ("NBFCs - Acceptance of Public Deposits Directions, 2025", "Department of Regulation", "2026"),
    12959: ("NBFCs - Prudential Norms on Capital Adequacy Directions, 2025", "Department of Regulation", "2026"),
    12934: ("NBFCs - Peer to Peer Lending Platform Directions, 2025", "Department of Regulation", "2025"),
    12936: ("NBFCs - Account Aggregator Directions, 2025", "Department of Regulation", "2025"),
    13592: ("NBFCs - Cybersecurity, Technology Risk, Resilience and Assurance Directions, 2026", "Department of Supervision", "2026"),

    # Payment & Settlement Systems
    12156: ("Master Directions on Prepaid Payment Instruments (PPIs)", "Department of Payment and Settlement Systems", "2026"),
    12896: ("Master Direction on Regulation of Payment Aggregators (PA)", "Department of Payment and Settlement Systems", "2026"),
    12898: ("Authentication Mechanisms for Digital Payment Transactions Directions, 2025", "Department of Payment and Settlement Systems", "2025"),
    13374: ("Digital Payments - E-mandate Framework Directions, 2026", "Department of Payment and Settlement Systems", "2026"),
    13760: ("Digital Payments - Card-based Transaction Directions, 2026", "Department of Payment and Settlement Systems", "2026"),
    13752: ("Domestic Money Transfer Directions, 2026", "Department of Payment and Settlement Systems", "2026"),
    13751: ("Cyber Resilience and Digital Payment Security Controls for Non-Bank PSOs", "Department of Payment and Settlement Systems", "2026"),
    13526: ("Trade Receivables Discounting System (TReDS) Directions, 2026", "Department of Payment and Settlement Systems", "2026"),
    12616: ("Bharat Bill Payment System (BBPS) Directions, 2024", "Department of Payment and Settlement Systems", "2024"),
    13502: ("Master Directions on Authorisation to Operate a Payment System", "Department of Payment and Settlement Systems", "2026"),

    # Foreign Exchange & Financial Markets
    10192: ("Master Direction - Liberalised Remittance Scheme (LRS)", "Foreign Exchange Department", "2025"),
    11510: ("Master Direction - External Commercial Borrowings, Trade Credits and Structured Obligations", "Foreign Exchange Department", "2025"),
    12381: ("Master Direction - Overseas Investment", "Foreign Exchange Department", "2025"),
    10202: ("Master Direction - Remittance of Assets", "Foreign Exchange Department", "2025"),
    12920: ("Master Direction - Repurchase Transactions (Repo) Directions, 2025", "Financial Markets Regulation Department", "2025"),
    13769: ("Call, Notice and Term Money Markets Directions, 2026", "Financial Markets Regulation Department", "2026"),
    13779: ("Non-resident Investment in Debt Instruments Directions, 2026", "Financial Markets Regulation Department", "2026"),
    10485: ("Master Direction - Risk Management and Inter-Bank Dealings", "Financial Markets Regulation Department", "2026"),
    12592: ("Master Direction - Commercial Paper and Non-Convertible Debentures", "Financial Markets Regulation Department", "2025"),
    12108: ("Master Direction - Certificate of Deposit Directions", "Financial Markets Regulation Department", "2025"),
    13361: ("Master Direction - Counterfeit Notes Detection, Reporting and Monitoring", "Department of Currency Management", "2026"),
    13362: ("Master Direction - Facility for Exchange of Notes and Coins", "Department of Currency Management", "2026"),
}

# Standing RBI policy PDFs hosted outside the Master Direction ID index (e.g. PCA, NEFT, RTGS)
CURATED_DIRECT_POLICIES: dict[str, dict] = {
    "pca_12186.pdf": {
        "circular_no": "RBI/2021-22/118 DOS.CO.PPG.SEC.No.4/11.01.005/2021-22",
        "date": "November 02, 2021",
        "department": "Department of Supervision",
        "subject": "Prompt Corrective Action (PCA) Framework for Scheduled Commercial Banks",
        "doc_type": "Notification",
        "detail_url": "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=12186&Mode=0",
        "pdf_url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/118PCAFSCBS880BBE6644424AE9878105762689BA34.PDF",
        "filename": "PCA_12186.pdf",
    },
    "neft_procedural_guidelines.pdf": {
        "circular_no": "DPSS/NEFT/V1.2",
        "date": "October 2026",
        "department": "Department of Payment and Settlement Systems",
        "subject": "National Electronic Funds Transfer (NEFT) System Procedural Guidelines (Version 1.2)",
        "doc_type": "Guidelines",
        "detail_url": "https://www.rbi.org.in/Scripts/NEFTProceduralGuidelines.aspx",
        "pdf_url": "https://rbidocs.rbi.org.in/rdocs/CONTENT/PDFs/NEFTPROCEDURAL27102026628C3B5E957A4B7A931C27AF7E84C5D4.PDF",
        "filename": "NEFT_Procedural_Guidelines.pdf",
    },
    "rtgs_system_regulations.pdf": {
        "circular_no": "DPSS/RTGS/V1.1",
        "date": "May 2026",
        "department": "Department of Payment and Settlement Systems",
        "subject": "Real Time Gross Settlement (RTGS) System Regulations (Version 1.1)",
        "doc_type": "Guidelines",
        "detail_url": "https://www.rbi.org.in/Scripts/Bs_viewRTGS.aspx",
        "pdf_url": "https://rbidocs.rbi.org.in/rdocs/RTGS/PDFs/RTGSSYSTEMREGULATIONS14052026B6CEA158AAF049FABE24120A2E568191.PDF",
        "filename": "RTGS_System_Regulations.pdf",
    },
}

LEGACY_NOTIFICATIONS: dict[str, dict] = {
    "400mdef6fb735dc5a48308f688dcb9ba11a65.pdf": {
        "circular_no": "RBI/DGBA/2026-27/400",
        "date": "30.04.2026",
        "department": "Department of Government and Bank Accounts",
        "subject": "Conduct of Government Business by Agency Banks - Payment of Agency Commission and Oversight Directions, 2026",
        "doc_type": "Master Direction",
        "detail_url": "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=13443",
        "pdf_url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/400MDEF6FB735DC5A48308F688DCB9BA11A65.pdf",
    },
    "foreign060520269122c857178f4e5286fb5abdb219f59e.pdf": {
        "circular_no": "Notification No. FEMA 401/2026-RB",
        "date": "30.04.2026",
        "department": "Foreign Exchange Department",
        "subject": "Foreign Exchange Management (Authorised Persons) Regulations, 2026",
        "doc_type": "Notification",
        "detail_url": "https://rbi.org.in/Scripts/BS_CircularIndexDisplay.aspx?Id=13445",
        "pdf_url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/FOREIGN060520269122C857178F4E5286FB5ABDB219F59E.pdf",
    },
    "noti8196d3e7f95abc450aa9bfeab099858678.pdf": {
        "circular_no": "RBI/2026-27/81",
        "date": "08.05.2026",
        "department": "Department of Regulation",
        "subject": "Payments Banks - Prudential Norms on Capital Adequacy Second Amendment Directions, 2026",
        "doc_type": "Notification",
        "detail_url": "https://rbi.org.in/Scripts/BS_CircularIndexDisplay.aspx?Id=13448",
        "pdf_url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/NOTI8196D3E7F95ABC450AA9BFEAB099858678.pdf",
    },
    "nt7871494c59ce3b455bbd0d18770bbb1408.pdf": {
        "circular_no": "RBI/2026-27/78 A.P. (DIR Series) Circular No. 09",
        "date": "06.05.2026",
        "department": "Foreign Exchange Department",
        "subject": "Issuance of Foreign Exchange Management (Authorised Persons) Regulations, 2026",
        "doc_type": "Notification",
        "detail_url": "https://rbi.org.in/Scripts/BS_CircularIndexDisplay.aspx?Id=13445",
        "pdf_url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/NT7871494C59CE3B455BBD0D18770BBB1408.pdf",
    },
    "nt799fe6755c8a644d72931699fe567462df.pdf": {
        "circular_no": "RBI/2026-27/79",
        "date": "08.05.2026",
        "department": "Department of Regulation",
        "subject": "Commercial Banks - Prudential Norms on Capital Adequacy Fifth Amendment Directions, 2026",
        "doc_type": "Notification",
        "detail_url": "https://rbi.org.in/Scripts/BS_CircularIndexDisplay.aspx?Id=13446",
        "pdf_url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/NT799FE6755C8A644D72931699FE567462DF.pdf",
    },
    "nt806c53367d4197425990fc6f87595e7c92.pdf": {
        "circular_no": "RBI/2026-27/80",
        "date": "08.05.2026",
        "department": "Department of Regulation",
        "subject": "Small Finance Banks - Prudential Norms on Capital Adequacy Fourth Amendment Directions, 2026",
        "doc_type": "Notification",
        "detail_url": "https://rbi.org.in/Scripts/BS_CircularIndexDisplay.aspx?Id=13447",
        "pdf_url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/NT806C53367D4197425990FC6F87595E7C92.pdf",
    },
}


def _is_valid_pdf(path: Path) -> bool:
    return path.exists() and path.stat().st_size > 1024 and path.read_bytes()[:4] == b"%PDF"


def load_catalog() -> dict[str, dict]:
    if CATALOG_FILE.exists():
        try:
            data = json.loads(CATALOG_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {k.lower(): v for k, v in data.items()}
        except Exception as exc:
            log.warning("Could not load catalog.json: %s", exc)
    return {}


def save_catalog(catalog: dict[str, dict]) -> None:
    CATALOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    CATALOG_FILE.write_text(
        json.dumps(dict(sorted(catalog.items())), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    rows = list(catalog.values())
    if rows:
        pd.DataFrame(rows).to_csv(METADATA_FILE, index=False)


def _seed_existing_metadata(catalog: dict[str, dict]) -> dict[str, dict]:
    """Import existing metadata.csv and legacy records into catalog with RBI URLs."""
    if METADATA_FILE.exists():
        try:
            df = pd.read_csv(METADATA_FILE)
            for _, row in df.iterrows():
                fn = str(row.get("filename", "")).strip()
                if not fn:
                    continue
                key = fn.lower()
                if key not in catalog:
                    detail_url = str(row.get("detail_url", "") or "").strip()
                    pdf_url = str(row.get("url", "") or "").strip()
                    if pdf_url.startswith("http://rbidocs"):
                        pdf_url = pdf_url.replace("http://", "https://", 1)
                    if detail_url.startswith("http://rbidocs"):
                        detail_url = detail_url.replace("http://", "https://", 1)
                    catalog[key] = {
                        "circular_no": str(row.get("circular_no", "") or "").strip(),
                        "date": str(row.get("date", "") or "").strip(),
                        "department": str(row.get("department", "") or "").strip(),
                        "subject": str(row.get("subject", "") or "").strip(),
                        "doc_type": "Master Circular" if "master circular" in str(row.get("department", "")).lower() else "Notification",
                        "detail_url": detail_url,
                        "pdf_url": pdf_url if ".pdf" in pdf_url.lower() else "",
                        "filename": fn,
                    }
        except Exception as exc:
            log.warning("Could not seed from metadata.csv: %s", exc)

    for key, meta in LEGACY_NOTIFICATIONS.items():
        if key not in catalog or not catalog[key].get("detail_url"):
            actual_fn = next(
                (p.name for p in PDF_DIR.iterdir() if p.name.lower() == key),
                key,
            ) if PDF_DIR.exists() else key
            catalog[key] = {**meta, "filename": actual_fn}

    # Ensure already-downloaded MD_<id>_Archives.pdf files have proper detail URLs
    for did, (subj, dept, yr) in CURATED_MASTER_DIRECTIONS.items():
        arch_name = f"MD_{did}_Archives.pdf"
        arch_path = PDF_DIR / arch_name
        if _is_valid_pdf(arch_path):
            key = arch_name.lower()
            existing = catalog.get(key, {})
            catalog[key] = {
                "circular_no": f"MD/{did}",
                "date": existing.get("date") or yr,
                "department": dept,
                "subject": subj,
                "doc_type": "Master Direction",
                "detail_url": MASTER_DIRECTION_DETAIL.format(id=did),
                "pdf_url": existing.get("pdf_url", ""),
                "filename": arch_name,
            }
    return catalog


def _download_pdf_via_playwright(context, pdf_url: str, dest: Path) -> bool:
    if _is_valid_pdf(dest):
        return True
    if dest.exists():
        dest.unlink()

    page = context.new_page()
    try:
        try:
            with page.expect_download(timeout=25000) as dl_info:
                try:
                    page.goto(pdf_url, wait_until="commit", timeout=25000)
                except Exception:
                    pass
            dl = dl_info.value
            tmp = dl.path()
            if tmp and Path(tmp).exists():
                shutil.copy(tmp, dest)
        except Exception:
            # Fallback for PDFs served inline via response body
            resp = context.request.get(pdf_url, timeout=25000)
            if resp.ok and resp.body()[:4] == b"%PDF":
                dest.write_bytes(resp.body())
    except Exception as exc:
        log.warning("Download failed for %s: %s", dest.name, exc)
    finally:
        page.close()

    if _is_valid_pdf(dest):
        log.info("Downloaded %s (%d KB)", dest.name, dest.stat().st_size // 1024)
        return True
    if dest.exists():
        dest.unlink()
    return False


def _extract_pdf_link_from_html(html: str, base_url: str) -> str | None:
    soup = BeautifulSoup(html, "html.parser")
    link = soup.find("a", href=lambda h: h and ".pdf" in h.lower())
    if link:
        href = link["href"].strip()
        full = urljoin(base_url, href)
        return full.replace("http://rbidocs.rbi.org.in", "https://rbidocs.rbi.org.in")
    iframe = soup.find("iframe", src=lambda s: s and ".pdf" in s.lower())
    if iframe:
        return urljoin(base_url, iframe["src"].strip())
    return None


def _fetch_live_direction_titles(session: requests.Session) -> dict[int, str]:
    """Fetch current Master Direction titles from the RBI landing page."""
    titles: dict[int, str] = {}
    try:
        resp = session.get(MASTER_DIRECTION_INDEX_URL, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        for a in soup.find_all("a", href=True):
            m = re.search(r"BS_ViewMasDirections\.aspx\?id=(\d+)", a["href"], re.I)
            txt = a.get_text(" ", strip=True)
            if m and txt:
                titles.setdefault(int(m.group(1)), txt)
    except Exception as exc:
        log.warning("Could not fetch live Master Direction titles: %s", exc)
    return titles


def _extract_year_from_title(title: str, fallback: str) -> str:
    dates = re.findall(r"(20\d{2})", title)
    return dates[-1] if dates else fallback


def download_master_directions(
    context,
    session: requests.Session,
    catalog: dict[str, dict],
    direction_ids: list[int] | None = None,
) -> tuple[int, int]:
    live_titles = _fetch_live_direction_titles(session)
    ids = direction_ids or list(CURATED_MASTER_DIRECTIONS.keys())
    ok = fail = 0

    for did in ids:
        fallback_subj, dept, yr_hint = CURATED_MASTER_DIRECTIONS.get(
            did, (f"RBI Master Direction {did}", "Department of Regulation", "2025")
        )
        subject = live_titles.get(did) or fallback_subj
        date_str = _extract_year_from_title(subject, yr_hint)
        detail_url = MASTER_DIRECTION_DETAIL.format(id=did)

        # Reuse existing Archives file if already present
        arch_path = PDF_DIR / f"MD_{did}_Archives.pdf"
        std_path = PDF_DIR / f"MD_{did}.pdf"
        dest = arch_path if _is_valid_pdf(arch_path) else std_path

        pdf_url = catalog.get(dest.name.lower(), {}).get("pdf_url", "")
        if not pdf_url or not _is_valid_pdf(dest):
            try:
                r = session.get(detail_url, timeout=REQUEST_TIMEOUT)
                r.raise_for_status()
                pdf_url = _extract_pdf_link_from_html(r.text, detail_url) or ""
            except Exception as exc:
                log.warning("Failed detail page for MD %d: %s", did, exc)
                fail += 1
                continue

        if not pdf_url:
            log.warning("No PDF link found for MD %d (%s)", did, subject[:60])
            fail += 1
            continue

        if _download_pdf_via_playwright(context, pdf_url, dest):
            ok += 1
            catalog[dest.name.lower()] = {
                "circular_no": f"MD/{did}",
                "date": date_str,
                "department": dept,
                "subject": subject,
                "doc_type": "Master Direction",
                "detail_url": detail_url,
                "pdf_url": pdf_url,
                "filename": dest.name,
            }
        else:
            fail += 1
        time.sleep(0.5)

    return ok, fail


def download_recent_notifications(
    context,
    session: requests.Session,
    catalog: dict[str, dict],
    limit: int = 20,
) -> tuple[int, int]:
    ok = fail = 0
    try:
        resp = session.get(RBI_CIRCULAR_INDEX, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
    except Exception as exc:
        log.warning("Failed fetching circular index: %s", exc)
        return 0, 0

    soup = BeautifulSoup(resp.text, "html.parser")
    table = soup.find("table", {"class": "tablebg"})
    if not table:
        return 0, 0

    for row in table.find_all("tr")[1: limit + 1]:
        cols = row.find_all("td")
        if len(cols) < 4:
            continue
        link = cols[0].find("a", href=True)
        if not link:
            continue

        circ_no = link.get_text(" ", strip=True)
        date_str = cols[1].get_text(" ", strip=True)
        dept = cols[2].get_text(" ", strip=True)
        subject = cols[3].get_text(" ", strip=True)
        detail_url = urljoin(f"{RBI_BASE_URL}/Scripts/", link["href"].strip())

        try:
            r = session.get(detail_url, timeout=REQUEST_TIMEOUT)
            r.raise_for_status()
            pdf_url = _extract_pdf_link_from_html(r.text, detail_url)
        except Exception as exc:
            log.warning("Failed notification detail page %s: %s", detail_url, exc)
            fail += 1
            continue

        if not pdf_url:
            continue

        fname = pdf_url.split("/")[-1].split("?")[0]
        if not fname.lower().endswith(".pdf"):
            slug = re.sub(r"[^A-Za-z0-9]+", "_", circ_no)[:40]
            fname = f"{slug}.pdf"
        dest = PDF_DIR / fname

        if _download_pdf_via_playwright(context, pdf_url, dest):
            ok += 1
            catalog[fname.lower()] = {
                "circular_no": circ_no,
                "date": date_str,
                "department": dept or "Department of Regulation",
                "subject": subject,
                "doc_type": "Notification",
                "detail_url": detail_url,
                "pdf_url": pdf_url,
                "filename": fname,
            }
        else:
            fail += 1
        time.sleep(0.5)

    return ok, fail


def download_archive_notifications(
    context,
    session: requests.Session,
    catalog: dict[str, dict],
    limit: int = 25,
) -> tuple[int, int]:
    """Fetch the latest notifications from RBI's NotificationUser.aspx page."""
    ok = fail = 0
    try:
        resp = session.get(NOTIFICATIONS_ARCHIVE_URL, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
    except Exception as exc:
        log.warning("Failed fetching NotificationUser.aspx: %s", exc)
        return 0, 0

    soup = BeautifulSoup(resp.text, "html.parser")
    seen_ids: set[str] = set()
    entries: list[tuple[str, str]] = []
    for a in soup.find_all("a", href=True):
        href = a["href"]
        m = re.search(r"NotificationUser\.aspx\?Id=(\d+)", href, re.I)
        txt = a.get_text(" ", strip=True)
        if m and txt and m.group(1) not in seen_ids:
            seen_ids.add(m.group(1))
            entries.append((urljoin(NOTIFICATIONS_ARCHIVE_URL, href), txt))

    for detail_url, subject in entries[:limit]:
        try:
            r = session.get(detail_url, timeout=REQUEST_TIMEOUT)
            r.raise_for_status()
            pdf_url = _extract_pdf_link_from_html(r.text, detail_url)
            if not pdf_url:
                continue
            fname = pdf_url.split("/")[-1].split("?")[0]
            if not fname.lower().endswith(".pdf"):
                continue
            dest = PDF_DIR / fname
            if fname.lower() in catalog and _is_valid_pdf(dest):
                ok += 1
                continue

            # Extract date and circular number from the notification HTML if present
            page_txt = BeautifulSoup(r.text, "html.parser").get_text(" ", strip=True)
            circ_m = re.search(r"RBI/[A-Za-z0-9/\-]+", page_txt)
            circ_no = circ_m.group(0) if circ_m else Path(fname).stem
            dt_m = re.search(
                r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+20\d{2}",
                page_txt,
            )
            date_str = dt_m.group(0) if dt_m else str(datetime.now().year)

            if _download_pdf_via_playwright(context, pdf_url, dest):
                ok += 1
                catalog[fname.lower()] = {
                    "circular_no": circ_no,
                    "date": date_str,
                    "department": "Department of Regulation",
                    "subject": subject,
                    "doc_type": "Notification",
                    "detail_url": detail_url,
                    "pdf_url": pdf_url,
                    "filename": fname,
                }
            else:
                fail += 1
            time.sleep(0.4)
        except Exception as exc:
            log.warning("Failed archive notification %s: %s", detail_url, exc)
            fail += 1

    return ok, fail


def download_master_circulars(
    context,
    catalog: dict[str, dict],
    limit: int = 25,
) -> tuple[int, int]:
    page = context.new_page()
    ok = fail = 0
    try:
        page.goto(MASTER_CIRCULAR_URL, wait_until="networkidle", timeout=30000)
        links = page.eval_on_selector_all(
            "a[href*='.pdf'], a[href*='.PDF']",
            "els => els.map(e => ({href: e.href, text: e.innerText.trim()}))",
        )
    except Exception as exc:
        log.warning("Could not load Master Circulars page: %s", exc)
        return 0, 0
    finally:
        page.close()

    skip_names = {"utkarsh", "accessibility"}
    for item in links[:limit]:
        href = item["href"].replace("http://rbidocs.rbi.org.in", "https://rbidocs.rbi.org.in")
        fname = href.split("/")[-1].split("?")[0]
        if not fname.lower().endswith(".pdf"):
            continue
        if any(s in fname.lower() for s in skip_names):
            continue
        dest = PDF_DIR / fname
        if _download_pdf_via_playwright(context, href, dest):
            ok += 1
            key = fname.lower()
            if key not in catalog:
                catalog[key] = {
                    "circular_no": f"MC/{fname}",
                    "date": str(datetime.now().year),
                    "department": "Master Circular",
                    "subject": item["text"] or Path(fname).stem,
                    "doc_type": "Master Circular",
                    "detail_url": MASTER_CIRCULAR_URL,
                    "pdf_url": href,
                    "filename": fname,
                }
        else:
            fail += 1
        time.sleep(0.5)

    return ok, fail


def download_direct_policies(
    context,
    catalog: dict[str, dict],
) -> tuple[int, int, list[Path]]:
    """Ensure curated standing RBI policy PDFs (PCA, NEFT, RTGS) are downloaded and cataloged."""
    ok = fail = 0
    downloaded: list[Path] = []
    for key, meta in CURATED_DIRECT_POLICIES.items():
        fname = meta["filename"]
        dest = PDF_DIR / fname
        already_cataloged = key in catalog
        if _download_pdf_via_playwright(context, meta["pdf_url"], dest):
            ok += 1
            catalog[key] = dict(meta)
            if not already_cataloged:
                downloaded.append(dest)
        else:
            fail += 1
        time.sleep(0.4)
    return ok, fail, downloaded


def sync_daily_updates(notification_limit: int = 20) -> tuple[dict[str, dict], list[Path]]:
    """Fast daily sync: download only newly published notifications and updated Master Directions."""
    PDF_DIR.mkdir(parents=True, exist_ok=True)
    catalog = _seed_existing_metadata(load_catalog())
    known_files = set(catalog.keys())
    known_md_subjects = {
        meta.get("circular_no", ""): meta.get("subject", "")
        for meta in catalog.values()
        if meta.get("doc_type") == "Master Direction"
    }

    session = requests.Session()
    session.headers.update({"User-Agent": BROWSER_UA})

    # Detect any Master Directions whose live title changed (e.g. updated amendment date)
    live_titles = _fetch_live_direction_titles(session)
    updated_md_ids: list[int] = []
    for did in CURATED_MASTER_DIRECTIONS:
        circ_key = f"MD/{did}"
        live_title = live_titles.get(did, "").strip()
        prev_title = known_md_subjects.get(circ_key, "").strip()
        if not prev_title or (live_title and live_title != prev_title):
            updated_md_ids.append(did)

    new_paths: list[Path] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(user_agent=BROWSER_UA, accept_downloads=True)

        warm = context.new_page()
        try:
            warm.goto(RBI_BASE_URL, wait_until="domcontentloaded", timeout=30000)
            time.sleep(1.5)
        finally:
            warm.close()

        # 1. Check latest Circular Index notifications not yet in catalog
        try:
            resp = session.get(RBI_CIRCULAR_INDEX, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            table = soup.find("table", {"class": "tablebg"})
            if table:
                for row in table.find_all("tr")[1 : notification_limit + 1]:
                    cols = row.find_all("td")
                    if len(cols) < 4:
                        continue
                    link = cols[0].find("a", href=True)
                    if not link:
                        continue
                    circ_no = link.get_text(" ", strip=True)
                    date_str = cols[1].get_text(" ", strip=True)
                    dept = cols[2].get_text(" ", strip=True)
                    subject = cols[3].get_text(" ", strip=True)
                    detail_url = urljoin(f"{RBI_BASE_URL}/Scripts/", link["href"].strip())
                    try:
                        r = session.get(detail_url, timeout=REQUEST_TIMEOUT)
                        r.raise_for_status()
                        pdf_url = _extract_pdf_link_from_html(r.text, detail_url)
                    except Exception as exc:
                        log.warning("Failed detail page %s: %s", detail_url, exc)
                        continue
                    if not pdf_url:
                        continue
                    fname = pdf_url.split("/")[-1].split("?")[0]
                    if not fname.lower().endswith(".pdf"):
                        slug = re.sub(r"[^A-Za-z0-9]+", "_", circ_no)[:40]
                        fname = f"{slug}.pdf"
                    if fname.lower() in known_files:
                        continue
                    dest = PDF_DIR / fname
                    if _download_pdf_via_playwright(context, pdf_url, dest):
                        known_files.add(fname.lower())
                        new_paths.append(dest)
                        catalog[fname.lower()] = {
                            "circular_no": circ_no,
                            "date": date_str,
                            "department": dept or "Department of Regulation",
                            "subject": subject,
                            "doc_type": "Notification",
                            "detail_url": detail_url,
                            "pdf_url": pdf_url,
                            "filename": fname,
                        }
                    time.sleep(0.4)
        except Exception as exc:
            log.warning("Daily circular index check failed: %s", exc)

        # 2. Check latest NotificationUser.aspx archive entries not yet in catalog
        try:
            resp = session.get(NOTIFICATIONS_ARCHIVE_URL, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            seen_ids: set[str] = set()
            entries: list[tuple[str, str]] = []
            for a in soup.find_all("a", href=True):
                m = re.search(r"NotificationUser\.aspx\?Id=(\d+)", a["href"], re.I)
                txt = a.get_text(" ", strip=True)
                if m and txt and m.group(1) not in seen_ids:
                    seen_ids.add(m.group(1))
                    entries.append((urljoin(NOTIFICATIONS_ARCHIVE_URL, a["href"]), txt))
            for detail_url, subject in entries[:notification_limit]:
                try:
                    r = session.get(detail_url, timeout=REQUEST_TIMEOUT)
                    r.raise_for_status()
                    pdf_url = _extract_pdf_link_from_html(r.text, detail_url)
                    if not pdf_url:
                        continue
                    fname = pdf_url.split("/")[-1].split("?")[0]
                    if not fname.lower().endswith(".pdf") or fname.lower() in known_files:
                        continue
                    page_txt = BeautifulSoup(r.text, "html.parser").get_text(" ", strip=True)
                    circ_m = re.search(r"RBI/[A-Za-z0-9/\-]+", page_txt)
                    circ_no = circ_m.group(0) if circ_m else Path(fname).stem
                    dt_m = re.search(
                        r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+20\d{2}",
                        page_txt,
                    )
                    date_str = dt_m.group(0) if dt_m else str(datetime.now().year)
                    dest = PDF_DIR / fname
                    if _download_pdf_via_playwright(context, pdf_url, dest):
                        known_files.add(fname.lower())
                        new_paths.append(dest)
                        catalog[fname.lower()] = {
                            "circular_no": circ_no,
                            "date": date_str,
                            "department": "Department of Regulation",
                            "subject": subject,
                            "doc_type": "Notification",
                            "detail_url": detail_url,
                            "pdf_url": pdf_url,
                            "filename": fname,
                        }
                    time.sleep(0.4)
                except Exception as exc:
                    log.warning("Failed archive notification %s: %s", detail_url, exc)
        except Exception as exc:
            log.warning("Daily archive check failed: %s", exc)

        # 3. Ensure curated direct policy PDFs (PCA, NEFT, RTGS) are present in catalog
        missing_direct = [k for k in CURATED_DIRECT_POLICIES if k not in known_files]
        if missing_direct:
            _, _, direct_paths = download_direct_policies(context, catalog)
            new_paths.extend(direct_paths)

        # 4. Re-download any curated Master Direction whose title updated on rbi.org.in
        if updated_md_ids:
            log.info("Detected %d updated Master Directions: %s", len(updated_md_ids), updated_md_ids)
            for did in updated_md_ids:
                for old_name in (f"MD_{did}.pdf", f"MD_{did}_Archives.pdf"):
                    old_path = PDF_DIR / old_name
                    if old_path.exists():
                        old_path.unlink()
                catalog.pop(f"md_{did}_archives.pdf", None)
            download_master_directions(context, session, catalog, direction_ids=updated_md_ids)
            for did in updated_md_ids:
                dest = PDF_DIR / f"MD_{did}.pdf"
                if _is_valid_pdf(dest):
                    new_paths.append(dest)

        browser.close()

    if new_paths:
        save_catalog(catalog)
    log.info("Daily sync finished: %d new/updated PDFs downloaded", len(new_paths))
    return catalog, new_paths


def sync_rbi_policies(
    include_directions: bool = True,
    include_circulars: bool = True,
    include_notifications: bool = True,
    circular_limit: int = 25,
    notification_limit: int = 20,
) -> dict[str, dict]:
    PDF_DIR.mkdir(parents=True, exist_ok=True)
    catalog = _seed_existing_metadata(load_catalog())

    session = requests.Session()
    session.headers.update({"User-Agent": BROWSER_UA})

    total_ok = total_fail = 0
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(user_agent=BROWSER_UA, accept_downloads=True)

        # Warm up browser cookies on rbi.org.in for Akamai-protected rbidocs downloads
        warm = context.new_page()
        try:
            warm.goto(RBI_BASE_URL, wait_until="domcontentloaded", timeout=30000)
            time.sleep(1.5)
        finally:
            warm.close()

        if include_directions:
            ok, fail = download_master_directions(context, session, catalog)
            total_ok += ok
            total_fail += fail
            log.info("Master Directions: %d ready, %d failed", ok, fail)

            ok_d, fail_d, _ = download_direct_policies(context, catalog)
            total_ok += ok_d
            total_fail += fail_d
            log.info("Direct Standing Policies: %d ready, %d failed", ok_d, fail_d)

        if include_circulars:
            ok, fail = download_master_circulars(context, catalog, limit=circular_limit)
            total_ok += ok
            total_fail += fail
            log.info("Master Circulars: %d ready, %d failed", ok, fail)

        if include_notifications:
            ok, fail = download_recent_notifications(context, session, catalog, limit=notification_limit)
            total_ok += ok
            total_fail += fail
            log.info("Circular Index Notifications: %d ready, %d failed", ok, fail)

            ok2, fail2 = download_archive_notifications(context, session, catalog, limit=notification_limit)
            total_ok += ok2
            total_fail += fail2
            log.info("Recent Archive Notifications: %d ready, %d failed", ok2, fail2)

        browser.close()

    # Prune catalog entries whose files do not exist locally only if never present
    save_catalog(catalog)
    pdf_count = len({p.name.lower() for p in PDF_DIR.glob("*") if p.suffix.lower() == ".pdf" and _is_valid_pdf(p)})
    log.info("Sync complete: %d ok, %d failed, %d valid PDFs in %s", total_ok, total_fail, pdf_count, PDF_DIR)
    return catalog


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(description="Download RBI Master Directions, Master Circulars, and Notifications")
    ap.add_argument("--no-directions", action="store_true", help="Skip Master Directions")
    ap.add_argument("--no-circulars", action="store_true", help="Skip Master Circulars")
    ap.add_argument("--no-notifications", action="store_true", help="Skip recent notifications")
    ap.add_argument("--circular-limit", type=int, default=25)
    ap.add_argument("--notification-limit", type=int, default=20)
    args = ap.parse_args()

    sync_rbi_policies(
        include_directions=not args.no_directions,
        include_circulars=not args.no_circulars,
        include_notifications=not args.no_notifications,
        circular_limit=args.circular_limit,
        notification_limit=args.notification_limit,
    )
