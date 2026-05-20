"""
results.py — Phase 1 + Phase 2 for the `results` dataset.

For each AC: fetch ECI's Constituencywise + Roundwise HTML pages, archive
them to s3://tnelection2026/results/raw/, parse to Polars dataframes,
write parquet to s3://tnelection2026/results/curated/.

Usage (on deemwar-app1):
    set -a; . ~/.config/tnelection2026/env; set +a
    uv run python pipelines/results.py --ac 13       # Kolathur
    uv run python pipelines/results.py --ac all
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import os
import re
import time

import boto3
import httpx
import polars as pl
from botocore.client import Config
from selectolax.parser import HTMLParser

STATE_CODE = "S22"
ELECTION_SLUG = "ResultAcGenMay2026"
ELECTION_YEAR = 2026
BASE = f"https://results.eci.gov.in/{ELECTION_SLUG}"
UA = "curl/8.4.0"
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


def fetch(url: str) -> str:
    with httpx.Client(headers={"User-Agent": UA}, timeout=30.0, follow_redirects=True) as c:
        r = c.get(url)
        r.raise_for_status()
        return r.text


def _to_int(s: str) -> int | None:
    s = (s or "").strip().replace(",", "")
    return int(s) if s.lstrip("-").isdigit() else None


def _to_float(s: str) -> float | None:
    try:
        return float((s or "").strip())
    except ValueError:
        return None


def parse_constituencywise(html: str) -> tuple[str, list[dict]]:
    """Returns (ac_name, rows). One row per candidate."""
    tree = HTMLParser(html)
    ac_name = ""
    h2 = tree.css_first("h2")
    if h2:
        m = re.search(r"\d+\s*-\s*([A-Z][A-Z .'()\-]+?)\s*\(", h2.text(strip=False))
        if m:
            ac_name = m.group(1).strip()

    rows: list[dict] = []
    table = tree.css_first("table.table-striped")
    if not table:
        return ac_name, rows
    for tr in table.css("tbody tr"):
        tds = tr.css("td")
        if len(tds) < 7:
            continue
        rows.append({
            "sn": _to_int(tds[0].text()),
            "candidate": tds[1].text(strip=True),
            "party": tds[2].text(strip=True),
            "evm_votes": _to_int(tds[3].text()),
            "postal_votes": _to_int(tds[4].text()),
            "total_votes": _to_int(tds[5].text()),
            "pct_votes": _to_float(tds[6].text()),
        })
    return ac_name, rows


def parse_roundwise(html: str) -> list[dict]:
    """Returns one row per (round, candidate)."""
    tree = HTMLParser(html)
    rows: list[dict] = []
    for table in tree.css("table.table-striped"):
        header = table.css_first("th[colspan]")
        if not header:
            continue
        m = re.search(r"Round\s+(\d+)", header.text())
        if not m:
            continue
        round_no = int(m.group(1))
        for tr in table.css("tbody tr"):
            tds = tr.css("td")
            if len(tds) < 5:
                continue
            rows.append({
                "round_no": round_no,
                "candidate": tds[0].text(strip=True),
                "party": tds[1].text(strip=True),
                "brought_forward": _to_int(tds[2].text()),
                "current_round": _to_int(tds[3].text()),
                "total": _to_int(tds[4].text()),
            })
    return rows


def put_raw(s3, bucket: str, ac: int, name: str, content: str, run_date: str) -> str:
    key = f"results/raw/year={ELECTION_YEAR}/ac={ac}/run_date={run_date}/{name}"
    s3.put_object(Bucket=bucket, Key=key, Body=content.encode("utf-8"), ContentType="text/html")
    return key


def put_parquet(s3, bucket: str, key: str, df: pl.DataFrame) -> None:
    buf = io.BytesIO()
    df.write_parquet(buf, compression="zstd")
    s3.put_object(Bucket=bucket, Key=key, Body=buf.getvalue(), ContentType="application/x-parquet")


def run_one(s3, bucket: str, ac_no: int, year: int, run_date: str) -> dict:
    cw_url = f"{BASE}/ConstituencywiseS22{ac_no}.htm"
    rw_url = f"{BASE}/RoundwiseS22{ac_no}.htm"

    try:
        cw_html = fetch(cw_url)
        rw_html = fetch(rw_url)
    except httpx.HTTPStatusError as e:
        return {"ac_no": ac_no, "ok": False, "error": f"{e.response.status_code} {e.request.url}"}

    put_raw(s3, bucket, ac_no, "constituencywise.html", cw_html, run_date)
    put_raw(s3, bucket, ac_no, "roundwise.html", rw_html, run_date)

    ac_name, cw_rows = parse_constituencywise(cw_html)
    rw_rows = parse_roundwise(rw_html)

    meta = {"state": "TN", "ac_no": ac_no, "ac_name": ac_name, "year": year, "run_date": run_date}
    for r in cw_rows:
        r.update(meta)
    for r in rw_rows:
        r.update(meta)

    if cw_rows:
        df = pl.DataFrame(cw_rows)
        put_parquet(s3, bucket, f"results/curated/year={year}/ac={ac_no}/candidate_totals.parquet", df)
    if rw_rows:
        df = pl.DataFrame(rw_rows)
        put_parquet(s3, bucket, f"results/curated/year={year}/ac={ac_no}/round_votes.parquet", df)

    return {
        "ac_no": ac_no,
        "ac_name": ac_name,
        "ok": True,
        "candidates": len(cw_rows),
        "round_rows": len(rw_rows),
    }


def run(ac: int | str = 13, year: int = ELECTION_YEAR, sleep: float = 0.2) -> None:
    s3 = s3_client()
    bucket = os.environ["S3_BUCKET"]
    run_date = dt.date.today().isoformat()
    acs = list(range(1, TN_AC_MAX + 1)) if str(ac).lower() == "all" else [int(ac)]

    print(f"running results spike for {len(acs)} AC(s), year={year}, run_date={run_date}")
    for ac_no in acs:
        r = run_one(s3, bucket, ac_no, year, run_date)
        if r["ok"]:
            print(f"  AC {ac_no:>3} {r['ac_name']:<20} candidates={r['candidates']:>2}  round_rows={r['round_rows']:>4}")
        else:
            print(f"  AC {ac_no:>3} FAILED: {r['error']}")
        if sleep and ac_no != acs[-1]:
            time.sleep(sleep)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ac", default="13", help="AC number 1..234 or 'all'")
    p.add_argument("--year", type=int, default=ELECTION_YEAR)
    p.add_argument("--sleep", type=float, default=0.2, help="seconds between AC requests")
    a = p.parse_args()
    run(a.ac, a.year, a.sleep)
