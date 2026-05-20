"""
form20.py — Phase 1 + Phase 2 for the `form20` dataset (booth-level votes).

For each AC:
  1. Fetch Form20_TNLA2026/dt{D}/AC{NNN}.pdf from TN CEO.
  2. Archive raw to s3://tnelection2026/form20/raw/year=YYYY/ac=NN/form20.pdf.
  3. Parse booth-level table with pdfplumber.
  4. Write two parquets:
       votes.parquet           (long format: one row per booth × candidate)
       booth_summary.parquet   (one row per booth: total_valid, rejected, nota, total, tendered)

The `dt{D}` district number is looked up from Form20_TNLA2026.aspx (cached for the run).

Usage:
    set -a; . ~/.config/tnelection2026/env; set +a
    uv run python pipelines/form20.py --ac 13
    uv run python pipelines/form20.py --ac all
"""

from __future__ import annotations

import argparse
import io
import os
import re
import time
from functools import lru_cache

import boto3
import httpx
import pdfplumber
import polars as pl
from botocore.client import Config
from botocore.exceptions import ClientError

ELECTION_YEAR = 2026
TN_AC_MAX = 234
INDEX_URL = "https://www.elections.tn.gov.in/Form20_TNLA2026.aspx"
PDF_BASE = "https://www.elections.tn.gov.in/Form20_TNLA2026"
UA = "curl/8.4.0"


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


@lru_cache(maxsize=1)
def ac_index() -> dict[int, tuple[int, str]]:
    """Parse the master Form20 index page once.  ac_no -> (district_no, ac_name)."""
    with httpx.Client(headers={"User-Agent": UA}, timeout=30.0) as c:
        r = c.get(INDEX_URL)
        r.raise_for_status()
    pat = re.compile(
        r"Form20_TNLA2026/dt(\d+)/AC(\d+)\.pdf[\"']\s*[^>]*>\s*([^<]+)<",
        re.IGNORECASE,
    )
    out: dict[int, tuple[int, str]] = {}
    for m in pat.finditer(r.text):
        d, ac = int(m.group(1)), int(m.group(2))
        label = m.group(3).strip()
        ac_name = re.sub(r"^\d+\.\s*", "", label).strip()
        out[ac] = (d, ac_name)
    return out


def fetch_pdf(district: int, ac_no: int) -> bytes:
    url = f"{PDF_BASE}/dt{district}/AC{ac_no:03d}.pdf"
    with httpx.Client(headers={"User-Agent": UA}, timeout=60.0) as c:
        r = c.get(url)
        r.raise_for_status()
    return r.content


def _as_int(s) -> int:
    try:
        return int(str(s).strip().replace(",", ""))
    except (ValueError, AttributeError, TypeError):
        return 0


def parse_form20(pdf_bytes: bytes) -> tuple[list[str], list[dict], list[dict]]:
    """Returns (candidate_names, votes_rows, booth_summary_rows)."""
    candidates: list[str] = []
    votes: list[dict] = []
    summary: list[dict] = []

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages:
            for table in page.extract_tables():
                # Find candidate names in the second header row (under
                # the merged "No of Valid Votes Cast in favour of" header).
                if not candidates:
                    for row in table[:4]:
                        named = [c for c in row if c and re.search(r"[A-Za-z]", c)]
                        if len(named) >= 10 and not any("Polling" in c for c in named):
                            cands = [
                                re.sub(r"\s+", " ", c.strip()) if c else ""
                                for c in row[1:]
                            ]
                            while cands and not cands[-1]:
                                cands.pop()
                            candidates = cands
                            break

                # Data rows: first cell is a positive integer (= booth number).
                for row in table:
                    if not row or row[0] is None:
                        continue
                    cell0 = str(row[0]).strip()
                    if not cell0.isdigit():
                        continue
                    booth_no = int(cell0)
                    if booth_no <= 0 or booth_no > 9999:
                        continue

                    vote_cells = row[1:1 + len(candidates)]
                    summary_cells = row[1 + len(candidates):1 + len(candidates) + 5]

                    for i, c in enumerate(vote_cells):
                        name = candidates[i] if i < len(candidates) else ""
                        if name:
                            votes.append({
                                "booth_no": booth_no,
                                "candidate": name,
                                "votes": _as_int(c),
                            })

                    if len(summary_cells) == 5:
                        summary.append({
                            "booth_no": booth_no,
                            "total_valid": _as_int(summary_cells[0]),
                            "rejected": _as_int(summary_cells[1]),
                            "nota": _as_int(summary_cells[2]),
                            "total": _as_int(summary_cells[3]),
                            "tendered": _as_int(summary_cells[4]),
                        })

    return candidates, votes, summary


def put_raw(s3, bucket: str, ac: int, year: int, body: bytes) -> str:
    key = f"form20/raw/year={year}/ac={ac}/form20.pdf"
    s3.put_object(Bucket=bucket, Key=key, Body=body, ContentType="application/pdf")
    return key


def put_parquet(s3, bucket: str, key: str, df: pl.DataFrame) -> None:
    buf = io.BytesIO()
    df.write_parquet(buf, compression="zstd")
    s3.put_object(Bucket=bucket, Key=key, Body=buf.getvalue(), ContentType="application/x-parquet")


def _curated_exists(s3, bucket: str, ac_no: int, year: int) -> bool:
    try:
        s3.head_object(Bucket=bucket, Key=f"form20/curated/year={year}/ac={ac_no}/votes.parquet")
        return True
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code", "")
        if code in ("404", "NoSuchKey", "NotFound"):
            return False
        raise


def run_one(s3, bucket: str, ac_no: int, year: int = ELECTION_YEAR, skip_existing: bool = True) -> dict:
    idx = ac_index()
    if ac_no not in idx:
        return {"ac_no": ac_no, "ok": False, "error": "not in index"}
    district, ac_name = idx[ac_no]

    if skip_existing and _curated_exists(s3, bucket, ac_no, year):
        return {"ac_no": ac_no, "ac_name": ac_name, "ok": True, "skipped": True, "candidates": 0, "booths": 0, "vote_rows": 0}

    try:
        pdf_bytes = fetch_pdf(district, ac_no)
    except (httpx.HTTPStatusError, httpx.RequestError) as e:
        return {"ac_no": ac_no, "ok": False, "error": f"fetch: {type(e).__name__}: {str(e)[:50]}"}

    put_raw(s3, bucket, ac_no, year, pdf_bytes)
    candidates, votes, summary = parse_form20(pdf_bytes)

    meta = {"state": "TN", "ac_no": ac_no, "ac_name": ac_name, "year": year}
    for r in votes:
        r.update(meta)
    for r in summary:
        r.update(meta)

    if votes:
        put_parquet(s3, bucket, f"form20/curated/year={year}/ac={ac_no}/votes.parquet", pl.DataFrame(votes))
    if summary:
        put_parquet(s3, bucket, f"form20/curated/year={year}/ac={ac_no}/booth_summary.parquet", pl.DataFrame(summary))

    return {
        "ac_no": ac_no,
        "ac_name": ac_name,
        "ok": True,
        "candidates": len(candidates),
        "booths": len(summary),
        "vote_rows": len(votes),
    }


def run(ac: int | str = 13, year: int = ELECTION_YEAR, sleep: float = 0.5) -> None:
    s3 = s3_client()
    bucket = os.environ["S3_BUCKET"]
    acs = list(range(1, TN_AC_MAX + 1)) if str(ac).lower() == "all" else [int(ac)]

    print(f"running form20 spike for {len(acs)} AC(s), year={year}")
    for ac_no in acs:
        try:
            r = run_one(s3, bucket, ac_no, year)
        except Exception as e:
            r = {"ac_no": ac_no, "ok": False, "error": f"{type(e).__name__}: {str(e)[:80]}"}
        if r["ok"]:
            if r.get("skipped"):
                print(f"  AC {ac_no:>3} {r.get('ac_name','?'):<25} skipped (already in S3)")
            else:
                print(f"  AC {r['ac_no']:>3} {r['ac_name']:<25} cands={r['candidates']:>2} booths={r['booths']:>3} vote_rows={r['vote_rows']:>5}")
        else:
            print(f"  AC {ac_no:>3} FAILED: {r['error']}")
        if sleep and ac_no != acs[-1] and not r.get("skipped"):
            time.sleep(sleep)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ac", default="13", help="AC number 1..234 or 'all'")
    p.add_argument("--year", type=int, default=ELECTION_YEAR)
    p.add_argument("--sleep", type=float, default=0.5)
    a = p.parse_args()
    run(a.ac, a.year, a.sleep)
