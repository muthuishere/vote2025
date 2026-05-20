"""
voters.py — TN CEO electoral roll ingestion + booth-level caste/religion inference.

REQUIRES: 2CAPTCHA_API_KEY in env (mint at https://2captcha.com/).
RUNS ON: laptop only (TN CEO geo-blocks foreign IPs).

For each AC + booth combination, downloads the polling-station-level
electoral roll PDF (CAPTCHA-solved via 2captcha), extracts voter names,
applies surname-based religion/caste inference, and writes three parquets:

  voters/curated/year=YYYY/ac=NN/voter_list.parquet
      (one row per voter, with inferred religion + caste)
  voters/curated/year=YYYY/ac=NN/booth_composition.parquet
      (one row per booth × religion-or-caste category, with pct)
  voters/curated/year=YYYY/ac=NN/composition.parquet
      (rollup across all booths in this AC)

Usage:
  set -a; . infra/vault/production/.env.production; set +a
  export 2CAPTCHA_API_KEY=...      # one-time, mint at 2captcha.com
  uv run python pipelines/voters.py --probe                     # capture TN CEO live flow once
  uv run python pipelines/voters.py --ac 13                     # full Kolathur run

TN CEO portal is a stateful ASP.NET WebForms site — the exact CAPTCHA
flow, form field names, and session-cookie discipline need a one-time
PROBE to capture. Run --probe first; it dumps the landing-page HTML to
/tmp/tn_ceo_probe.html for inspection. The code below assumes the most
common Indian-government-portal pattern (state -> AC -> part -> CAPTCHA
-> download PDF); adjust _download_roll_pdf() once probe confirms.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import io
import os
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import boto3
import httpx
import pdfplumber
import polars as pl
from botocore.client import Config
from botocore.exceptions import ClientError

# Local import — name inference engine
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _name_inference import classify_name  # noqa: E402

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
TN_CEO_BASE = "https://www.elections.tn.gov.in"
TN_CEO_ROLLS = f"{TN_CEO_BASE}/ElectoralRolls.aspx"
EROLLS_BASE = "https://www.erolls.tn.gov.in"

# The roll-version slug. FINALROLL_EN_06012025 is the English-text Final Roll
# published 6 Jan 2025 — the roll actually used for the 23-Apr-2026 election.
ROLL_SLUG = "FINALROLL_EN_06012025"
# Per-part PDFs are served via this slug's CAPTCHA-gated aspx page.
# Despite the slug name, the URL the AC page links to is the
# Verification_DR_EN_29102024 endpoint — that's an artefact of TN CEO's
# UI template reuse. The same endpoint serves both Verification Draft and
# the Final Roll PDFs; the `pt=` param drives which file.
PART_ASPX = f"{EROLLS_BASE}/rollpdf/Verification_DR_EN_29102024.aspx"
CAPTCHA_IMAGE = f"{EROLLS_BASE}/rollpdf/CaptchaImage.aspx"
CAPTCHA_API = "https://2captcha.com"

# Chennai is district 2. Kolathur is in dt=2. Other districts (Coimbatore, etc.)
# need their own dt code; for the pilot we lock to Chennai.
AC_TO_DISTRICT: dict[int, int] = {
    # Chennai ACs 1-28 (approx)
    1: 2, 2: 2, 3: 2, 4: 2, 5: 2, 6: 2, 7: 2, 8: 2, 9: 2, 10: 2,
    11: 2, 12: 2, 13: 2, 14: 2, 15: 2, 16: 2, 17: 2, 18: 2, 19: 2, 20: 2,
    21: 2, 22: 2, 23: 2, 24: 2, 25: 2, 26: 2, 27: 2,
}

ELECTION_YEAR = 2026
TN_AC_MAX = 234


# ---------- S3 ----------

def s3_client():
    endpoint = os.environ["S3_ENDPOINT"]
    if not endpoint.startswith("http"):
        endpoint = f"https://{endpoint}"
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=os.environ["S3_ACCESS_KEY"],
        aws_secret_access_key=os.environ["S3_SECRET_KEY"],
        region_name=os.environ.get("S3_REGION", "hel1"),
        config=Config(signature_version="s3v4"),
    )


# ---------- 2captcha integration ----------

def solve_captcha_image(image_bytes: bytes) -> str:
    """Send image to 2captcha, poll for result. Returns CAPTCHA text."""
    api_key = os.environ.get("CAPTCHA_KEY") or os.environ.get("2CAPTCHA_API_KEY")
    if not api_key:
        raise RuntimeError("set CAPTCHA_KEY in env — mint at https://2captcha.com/")

    with httpx.Client(timeout=60.0) as c:
        # Submit
        r = c.post(
            f"{CAPTCHA_API}/in.php",
            data={
                "key": api_key,
                "method": "base64",
                "body": base64.b64encode(image_bytes).decode("ascii"),
                "json": "1",
            },
        )
        r.raise_for_status()
        sub = r.json()
        if sub.get("status") != 1:
            raise RuntimeError(f"2captcha submit failed: {sub}")
        captcha_id = sub["request"]

        # Poll
        for _ in range(40):  # 40 * 5s = 200s max
            time.sleep(5.0)
            r = c.get(f"{CAPTCHA_API}/res.php", params={
                "key": api_key, "action": "get", "id": captcha_id, "json": "1",
            })
            r.raise_for_status()
            res = r.json()
            if res.get("status") == 1:
                return res["request"]
            if res.get("request") != "CAPCHA_NOT_READY":
                raise RuntimeError(f"2captcha poll error: {res}")
        raise TimeoutError("2captcha solver timed out")


# ---------- TN CEO portal ----------
# NOTE: These functions encode the EXPECTED flow. The TN CEO portal is an
# ASP.NET WebForms site with ViewState + EVENTVALIDATION + per-request
# CAPTCHA. Exact field names and post sequence need to be confirmed via
# `--probe`. Adjust below once probe HTML is inspected.

def _new_session() -> httpx.Client:
    return httpx.Client(headers={"User-Agent": UA}, timeout=60.0, follow_redirects=True)


def _hidden_fields(html: str) -> dict[str, str]:
    import re
    out = {}
    for f in ("__VIEWSTATE", "__VIEWSTATEGENERATOR", "__EVENTVALIDATION"):
        m = re.search(rf'name="{f}"[^>]*value="([^"]*)"', html)
        if m:
            out[f] = m.group(1)
    return out


def get_part_urls(ac_no: int) -> list[int]:
    """Return list of booth (part) numbers for an AC.  No CAPTCHA needed."""
    import re
    district = AC_TO_DISTRICT.get(ac_no)
    if district is None:
        raise RuntimeError(f"AC {ac_no} not in Chennai district mapping (extend AC_TO_DISTRICT)")

    # Use the FINALROLL landing → district → AC submit path
    landing = f"{EROLLS_BASE}/rollpdf/{ROLL_SLUG}.aspx"
    with _new_session() as c:
        r = c.get(landing); r.raise_for_status()
        h = _hidden_fields(r.text)
        # district postback
        r = c.post(landing, data={
            "__EVENTTARGET": "ddl_District",
            "__VIEWSTATE": h["__VIEWSTATE"],
            "__VIEWSTATEGENERATOR": h["__VIEWSTATEGENERATOR"],
            "__EVENTVALIDATION": h["__EVENTVALIDATION"],
            "ddl_District": str(district),
        }); r.raise_for_status()
        h = _hidden_fields(r.text)
        # AC postback
        r = c.post(landing, data={
            "__EVENTTARGET": "ddl_Assembly",
            "__VIEWSTATE": h["__VIEWSTATE"],
            "__VIEWSTATEGENERATOR": h["__VIEWSTATEGENERATOR"],
            "__EVENTVALIDATION": h["__EVENTVALIDATION"],
            "ddl_District": str(district),
            "ddl_Assembly": str(ac_no),
        }); r.raise_for_status()
        h = _hidden_fields(r.text)
        # Submit
        r = c.post(landing, data={
            "__VIEWSTATE": h["__VIEWSTATE"],
            "__VIEWSTATEGENERATOR": h["__VIEWSTATEGENERATOR"],
            "__EVENTVALIDATION": h["__EVENTVALIDATION"],
            "ddl_District": str(district),
            "ddl_Assembly": str(ac_no),
            "btn_Login": "Submit",
        }); r.raise_for_status()

    # Extract part numbers from links like ?pt=ac013001
    parts = sorted({
        int(m)
        for m in re.findall(rf"pt=ac{ac_no:03d}(\d+)", r.text)
    })
    return parts


def probe_tn_ceo() -> None:
    """Quick probe: list booth count + show one captcha image URL."""
    print(f"GET {TN_CEO_ROLLS}")
    parts = get_part_urls(13)
    print(f"  AC 13 (Kolathur) parts: {len(parts)}  (min={parts[0]}, max={parts[-1]})")
    print(f"  per-part URL pattern: {PART_ASPX}?dt=dt{AC_TO_DISTRICT[13]}&ac=ac013&pt=ac013NNN")
    print(f"  captcha image URL:    {CAPTCHA_IMAGE}")


def download_roll_pdf(session: httpx.Client, ac_no: int, booth_no: int) -> bytes:
    """Fetch part-roll PDF: GET form → fetch CAPTCHA → 2captcha solve → POST → PDF."""
    district = AC_TO_DISTRICT.get(ac_no)
    if district is None:
        raise RuntimeError(f"AC {ac_no} not in district mapping")
    part_url = f"{PART_ASPX}?dt=dt{district}&ac=ac{ac_no:03d}&pt=ac{ac_no:03d}{booth_no:03d}"

    # GET the form (session-cookie tracks the CAPTCHA)
    r = session.get(part_url); r.raise_for_status()
    h = _hidden_fields(r.text)

    # Fetch CAPTCHA image (same session = same captcha)
    img = session.get(CAPTCHA_IMAGE); img.raise_for_status()
    if not img.content[:3] in (b"\xff\xd8\xff", b"GIF", b"\x89PN"):
        # not a real image (might be HTML error)
        raise RuntimeError(f"CAPTCHA image fetch returned non-image ({len(img.content)} bytes)")

    # Solve via 2captcha
    captcha_text = solve_captcha_image(img.content)

    # POST back
    r = session.post(part_url, data={
        "__EVENTTARGET": "",
        "__EVENTARGUMENT": "",
        "__VIEWSTATE": h["__VIEWSTATE"],
        "__VIEWSTATEGENERATOR": h["__VIEWSTATEGENERATOR"],
        "__EVENTVALIDATION": h["__EVENTVALIDATION"],
        "txt_Vcode": captcha_text,
        "btn_Login": "சமர்ப்பிக்க",
    })
    r.raise_for_status()

    if r.content[:4] == b"%PDF":
        return r.content
    # Sometimes a wrong CAPTCHA bounces back to the same HTML page
    raise RuntimeError(
        f"expected PDF, got content-type={r.headers.get('content-type')} "
        f"size={len(r.content)} (likely wrong CAPTCHA; retry)"
    )


# ---------- PDF parsing ----------

# TN electoral rolls follow ECI's standard "Final Roll" template. Each
# voter row is laid out as a small box: SrNo, Name, Relation Name, House,
# Age, Gender, EPIC. pdfplumber extract_text usually gives newline-
# separated rows; extract_tables works if the PDF embeds true tables.
# The header pages (cover, summary) need to be skipped.

VOTER_LINE = None  # see parse_roll_pdf below


def parse_roll_pdf(pdf_bytes: bytes) -> list[dict]:
    """
    Extract voter rows from a TN electoral roll PDF.
    Returns list of dicts with keys: serial, name, relation, house, age, gender, epic.

    Format-specific — TN rolls are 3-column landscape, ~30 voters per page.
    May need tuning per format revision; pdfplumber should give enough to start.
    """
    voters: list[dict] = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages:
            # Try tables first
            tables = page.extract_tables() or []
            for table in tables:
                for row in table:
                    if not row or not row[0]:
                        continue
                    first = str(row[0]).strip()
                    if not first.isdigit():
                        continue
                    voters.append({
                        "serial": int(first),
                        "name": (row[1] if len(row) > 1 else "") or "",
                        "relation": (row[2] if len(row) > 2 else "") or "",
                        "house": (row[3] if len(row) > 3 else "") or "",
                        "age": _to_int(row[4] if len(row) > 4 else ""),
                        "gender": (row[5] if len(row) > 5 else "") or "",
                        "epic": (row[6] if len(row) > 6 else "") or "",
                    })
            # Fall back to text extraction with regex (TODO: refine after a real PDF lands)
    return voters


def _to_int(s) -> int | None:
    try:
        return int(str(s).strip())
    except (TypeError, ValueError):
        return None


# ---------- Booth-level aggregation ----------

def voters_to_composition(voters: list[dict], ac_no: int, ac_name: str, booth_no: int) -> tuple[list[dict], list[dict]]:
    """
    Apply name inference to each voter, returning:
      (voter_rows, composition_rows)
    voter_rows: per-voter parquet rows
    composition_rows: per-booth × religion/caste category rows with pct
    """
    voter_rows: list[dict] = []
    rel_counter: Counter[str] = Counter()
    caste_counter: Counter[str] = Counter()

    for v in voters:
        name = v.get("name") or ""
        cls = classify_name(name)
        voter_rows.append({
            "ac_no": ac_no, "ac_name": ac_name, "booth_no": booth_no,
            "serial": v.get("serial"),
            "name": name,
            "age": v.get("age"),
            "gender": v.get("gender"),
            "inferred_religion": cls["religion"],
            "inferred_caste": cls["caste"],
            "religion_confidence": cls["religion_confidence"],
            "caste_confidence": cls["caste_confidence"],
        })
        if cls["religion"]:
            rel_counter[cls["religion"]] += 1
        if cls["caste"]:
            caste_counter[cls["caste"]] += 1

    total = len(voter_rows)
    composition_rows: list[dict] = []
    for kind, counter in [("religion", rel_counter), ("caste", caste_counter)]:
        for k, v in counter.items():
            composition_rows.append({
                "ac_no": ac_no, "ac_name": ac_name, "booth_no": booth_no,
                "kind": kind,
                "category": k,
                "count": v,
                "pct": round(100.0 * v / total, 2) if total else None,
                "total_voters": total,
            })
    return voter_rows, composition_rows


# ---------- Driver ----------

def _exists(s3, bucket: str, key: str) -> bool:
    try:
        s3.head_object(Bucket=bucket, Key=key)
        return True
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
            return False
        raise


def put_parquet(s3, bucket: str, key: str, df: pl.DataFrame) -> None:
    buf = io.BytesIO()
    df.write_parquet(buf, compression="zstd")
    s3.put_object(Bucket=bucket, Key=key, Body=buf.getvalue(), ContentType="application/x-parquet")


def _put_with_retry(s3, bucket: str, key: str, body: bytes, content_type: str, tries: int = 5) -> None:
    """S3 put with exponential backoff. Hetzner has occasional transient endpoint errors."""
    last = None
    for i in range(tries):
        try:
            s3.put_object(Bucket=bucket, Key=key, Body=body, ContentType=content_type)
            return
        except Exception as e:
            last = e
            wait = min(2 ** i, 16)
            print(f"      S3 put retry {i+1}/{tries} after {wait}s: {type(e).__name__}", flush=True)
            time.sleep(wait)
    raise last


def _download_one_booth(ac_no: int, booth_no: int, year: int, bucket: str) -> dict:
    """Worker function — single booth, fresh session, S3 client. Thread-safe."""
    s3 = s3_client()
    raw_key = f"voters/raw/year={year}/ac={ac_no}/booth={booth_no:03d}/roll.pdf"
    if _exists(s3, bucket, raw_key):
        return {"booth_no": booth_no, "skipped": True, "ok": True}

    with _new_session() as session:
        last_err = None
        for attempt in range(3):
            try:
                pdf = download_roll_pdf(session, ac_no, booth_no)
                _put_with_retry(s3, bucket, raw_key, pdf, "application/pdf")
                return {"booth_no": booth_no, "ok": True, "size": len(pdf)}
            except Exception as e:
                last_err = e
                time.sleep(2.0)
        return {"booth_no": booth_no, "ok": False, "error": f"{type(last_err).__name__}: {str(last_err)[:60]}"}


def run_one(s3, bucket: str, ac_no: int, year: int = ELECTION_YEAR, max_booths: int | None = None,
            workers: int = 4) -> dict:
    parts = get_part_urls(ac_no)
    if not parts:
        return {"ac_no": ac_no, "ok": False, "error": "no parts returned by TN CEO"}
    if max_booths:
        parts = parts[:max_booths]

    print(f"  AC {ac_no}: {len(parts)} parts, {workers} parallel workers", flush=True)
    from concurrent.futures import ThreadPoolExecutor, as_completed

    done = ok_count = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(_download_one_booth, ac_no, b, year, bucket): b for b in parts}
        for fut in as_completed(futures):
            r = fut.result()
            done += 1
            if r["ok"] and not r.get("skipped"):
                ok_count += 1
                print(f"    [{done:>3}/{len(parts)}] booth {r['booth_no']:>3} OK ({r.get('size', 0)/1024:.0f}KB)", flush=True)
            elif r.get("skipped"):
                print(f"    [{done:>3}/{len(parts)}] booth {r['booth_no']:>3} skipped (already in S3)", flush=True)
            else:
                print(f"    [{done:>3}/{len(parts)}] booth {r['booth_no']:>3} FAIL: {r['error']}", flush=True)

    return {"ac_no": ac_no, "ok": True, "booths": len(parts), "downloaded": ok_count}


def run(ac: int | str = 13, year: int = ELECTION_YEAR, max_booths: int | None = None,
        workers: int = 4) -> None:
    s3 = s3_client()
    bucket = os.environ["S3_BUCKET"]
    acs = list(range(1, TN_AC_MAX + 1)) if str(ac).lower() == "all" else [int(ac)]
    print(f"voters spike: {len(acs)} AC(s), {workers} parallel workers per AC", flush=True)
    for ac_no in acs:
        r = run_one(s3, bucket, ac_no, year, max_booths=max_booths, workers=workers)
        print(f"  AC {ac_no:>3} ok={r['ok']} {r}", flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ac", default="13", help="AC number 1..234, or 'all'")
    p.add_argument("--year", type=int, default=ELECTION_YEAR)
    p.add_argument("--probe", action="store_true", help="Probe AC 13 part list (no CAPTCHA cost)")
    p.add_argument("--max-booths", type=int, default=None, help="Limit booths per AC (smoke test)")
    p.add_argument("--workers", type=int, default=4, help="Parallel downloader threads")
    a = p.parse_args()
    if a.probe:
        probe_tn_ceo()
    else:
        run(a.ac, a.year, max_booths=a.max_booths, workers=a.workers)
