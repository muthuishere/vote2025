"""
caste.py — Per-AC caste / reservation context.

v1 captures two things:
  1. Reservation status (General / SC / ST), derived deterministically
     from the AC name (ECI tags reserved seats with " (SC)" / " (ST)").
     This is HARD official data.
  2. Wikipedia AC page prose, if a "Demographics" or "Caste" section
     exists. Most TN AC pages won't — flagged as gap rather than
     silently empty.

User has accepted unverified estimates; every row carries source +
confidence + fetched_at so an analyst can pick what to trust.

Usage (deemwar-app1):
    set -a; . /root/.config/tnelection2026/env; set +a
    uv run python pipelines/caste.py --ac 13
    uv run python pipelines/caste.py --ac all
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import os
import re
import time
import urllib.parse

import boto3
import duckdb
import httpx
import polars as pl
from botocore.client import Config
from selectolax.parser import HTMLParser

UA = "tnelection2026-bot (muthuishere@gmail.com)"
TN_AC_MAX = 234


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


def duck_s3() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs;")
    con.execute(f"SET s3_endpoint='{os.environ['S3_ENDPOINT']}'")
    con.execute(f"SET s3_access_key_id='{os.environ['S3_ACCESS_KEY']}'")
    con.execute(f"SET s3_secret_access_key='{os.environ['S3_SECRET_KEY']}'")
    con.execute("SET s3_url_style='path'")
    con.execute(f"SET s3_region='{os.environ.get('S3_REGION', 'hel1')}'")
    return con


def ac_name_from_results(con, bucket: str, ac_no: int, year: int) -> str | None:
    try:
        row = con.execute(
            f"SELECT ac_name FROM read_parquet('s3://{bucket}/results/curated/year={year}/ac={ac_no}/candidate_totals.parquet') LIMIT 1"
        ).fetchone()
        return row[0] if row else None
    except Exception:
        return None


def derive_reservation(ac_name: str) -> str:
    s = (ac_name or "").upper()
    if "(SC)" in s:
        return "SC"
    if "(ST)" in s:
        return "ST"
    return "General"


def fetch_wikipedia(ac_name_cleaned: str) -> tuple[str, str]:
    """Try a couple of canonical title variants."""
    base = "https://en.wikipedia.org/wiki/"
    title_candidates = [
        f"{ac_name_cleaned}_(state_assembly_constituency)",
        f"{ac_name_cleaned}_Assembly_constituency",
        f"{ac_name_cleaned.replace(' ', '_')}",
    ]
    last_err = ""
    with httpx.Client(headers={"User-Agent": UA}, timeout=30.0, follow_redirects=True) as c:
        for title in title_candidates:
            url = base + urllib.parse.quote(title.replace(" ", "_"))
            try:
                r = c.get(url)
                if r.status_code == 200:
                    return url, r.text
                last_err = f"HTTP {r.status_code}"
            except Exception as e:
                last_err = f"{type(e).__name__}"
    return "", f"<!-- wiki fetch failed: {last_err} -->"


def extract_caste_prose(html: str) -> str:
    """Pull paragraphs under headings that mention caste/demographics."""
    tree = HTMLParser(html)
    out: list[str] = []
    keywords = ("caste", "demograph", "community", "communities")
    for h in tree.css("h2, h3"):
        title = h.text(strip=True).lower()
        if not any(k in title for k in keywords):
            continue
        n = h.next
        while n is not None and n.tag not in ("h2", "h3"):
            if n.tag in ("p", "ul"):
                txt = n.text(strip=True)
                if txt:
                    out.append(txt)
            n = n.next
    return "\n\n".join(out)


def run_one(s3, con, bucket: str, ac_no: int, year: int = 2026, sleep: float = 1.0) -> dict:
    ac_name_raw = ac_name_from_results(con, bucket, ac_no, year) or ""
    reservation = derive_reservation(ac_name_raw)
    ac_name_clean = re.sub(r"\s*\((SC|ST)\)\s*$", "", ac_name_raw, flags=re.IGNORECASE).strip().title()

    rows: list[dict] = []
    now = dt.datetime.utcnow().isoformat() + "Z"

    rows.append({
        "state": "TN", "year": year,
        "ac_no": ac_no, "ac_name": ac_name_raw,
        "reservation_status": reservation,
        "caste_or_group": None, "pct": None, "notes": None,
        "source": "ECI_ac_name_tag",
        "source_url": "https://results.eci.gov.in/ResultAcGenMay2026/",
        "confidence": "high",
        "fetched_at": now,
    })

    wiki_url, wiki_html = ("", "")
    if ac_name_clean:
        wiki_url, wiki_html = fetch_wikipedia(ac_name_clean)
        if wiki_url:
            s3.put_object(
                Bucket=bucket,
                Key=f"caste/raw/year={year}/ac={ac_no}/wikipedia.html",
                Body=wiki_html.encode("utf-8"),
                ContentType="text/html",
            )
            prose = extract_caste_prose(wiki_html)
            if prose:
                rows.append({
                    "state": "TN", "year": year,
                    "ac_no": ac_no, "ac_name": ac_name_raw,
                    "reservation_status": reservation,
                    "caste_or_group": None, "pct": None,
                    "notes": prose[:2000],
                    "source": "wikipedia_ac_page",
                    "source_url": wiki_url,
                    "confidence": "low",
                    "fetched_at": now,
                })
    if sleep:
        time.sleep(sleep)

    df = pl.DataFrame(rows)
    buf = io.BytesIO()
    df.write_parquet(buf, compression="zstd")
    s3.put_object(
        Bucket=bucket,
        Key=f"caste/curated/year={year}/ac={ac_no}/caste.parquet",
        Body=buf.getvalue(),
        ContentType="application/x-parquet",
    )
    return {
        "ac_no": ac_no, "ac_name": ac_name_raw, "reservation": reservation,
        "rows": len(rows), "wiki": bool(wiki_url),
        "wiki_prose_found": any(r.get("notes") for r in rows),
        "ok": True,
    }


def run(ac: int | str = 13, year: int = 2026, sleep: float = 1.0) -> None:
    s3 = s3_client()
    con = duck_s3()
    bucket = os.environ["S3_BUCKET"]
    acs = list(range(1, TN_AC_MAX + 1)) if str(ac).lower() == "all" else [int(ac)]
    print(f"running caste spike for {len(acs)} AC(s)")
    for ac_no in acs:
        try:
            r = run_one(s3, con, bucket, ac_no, year, sleep)
        except Exception as e:
            r = {"ac_no": ac_no, "ok": False, "error": f"{type(e).__name__}: {str(e)[:60]}"}
        if r["ok"]:
            prose_flag = "+wiki" if r.get("wiki_prose_found") else ""
            print(f"  AC {ac_no:>3} {r.get('ac_name','?'):<25} {r['reservation']:<8} rows={r['rows']} {prose_flag}")
        else:
            print(f"  AC {ac_no:>3} FAILED: {r['error']}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ac", default="13")
    p.add_argument("--year", type=int, default=2026)
    p.add_argument("--sleep", type=float, default=1.0)
    a = p.parse_args()
    run(a.ac, a.year, a.sleep)
