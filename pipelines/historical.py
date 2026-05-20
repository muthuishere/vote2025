"""
historical.py — Past TN Assembly election winners per AC.

v1 strategy: scrape the "Results by constituency" / per-AC tables from
Wikipedia's TN election year pages. Stores Wikipedia HTML to raw/, writes
a parquet of (ac_no, winner, party, runner_up) rows to curated/. TCPD's
fuller dataset is a v2 follow-up — for now we have a workable comparison
baseline against 2026.

Usage (deemwar-app1):
    set -a; . /root/.config/tnelection2026/env; set +a
    uv run python pipelines/historical.py --year 2021
    uv run python pipelines/historical.py --year all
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

UA = "tnelection2026-bot (muthuishere@gmail.com)"

WIKI = {
    2021: "https://en.wikipedia.org/wiki/2021_Tamil_Nadu_Legislative_Assembly_election",
    2016: "https://en.wikipedia.org/wiki/2016_Tamil_Nadu_Legislative_Assembly_election",
    2011: "https://en.wikipedia.org/wiki/2011_Tamil_Nadu_Legislative_Assembly_election",
}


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
    with httpx.Client(headers={"User-Agent": UA}, timeout=60.0, follow_redirects=True) as c:
        r = c.get(url)
        r.raise_for_status()
    return r.text


def parse_results_table(html: str) -> list[dict]:
    """
    Walks every table in the page. Returns rows where a leading column is
    an integer 1..234 (= AC number) and the row also looks like it contains
    candidate + party text.
    """
    tree = HTMLParser(html)
    rows: list[dict] = []
    for table in tree.css("table"):
        for tr in table.css("tr"):
            cells = [td.text(strip=True) for td in tr.css("td")]
            if len(cells) < 4:
                continue
            # Detect: cell 0 is an AC number 1..234, cell 1 looks like an AC name
            try:
                ac_no = int(cells[0])
            except ValueError:
                continue
            if not (1 <= ac_no <= 234):
                continue
            ac_name = cells[1]
            # Locate winner / party / runner-up heuristically. Wikipedia
            # tables for TN list: AC#, Name, Winner, Party, Runner-up, Party,
            # Margin (column order varies year to year).
            winner = cells[2] if len(cells) > 2 else ""
            winner_party = cells[3] if len(cells) > 3 else ""
            runner_up = cells[4] if len(cells) > 4 else ""
            runner_up_party = cells[5] if len(cells) > 5 else ""
            margin = ""
            for c in cells[6:]:
                if re.fullmatch(r"[0-9,]+", c):
                    margin = c
                    break
            rows.append({
                "ac_no": ac_no,
                "ac_name": ac_name,
                "winner": winner,
                "winner_party": winner_party,
                "runner_up": runner_up,
                "runner_up_party": runner_up_party,
                "margin": int(margin.replace(",", "")) if margin else None,
            })
    # Dedup by ac_no — keep first occurrence (constituency table usually wins over summary tables)
    seen = set()
    uniq = []
    for r in rows:
        if r["ac_no"] in seen:
            continue
        seen.add(r["ac_no"])
        uniq.append(r)
    return uniq


def run_one(s3, bucket: str, year: int) -> dict:
    if year not in WIKI:
        return {"year": year, "ok": False, "error": "no source"}
    url = WIKI[year]
    try:
        html = fetch(url)
    except Exception as e:
        return {"year": year, "ok": False, "error": f"fetch: {type(e).__name__}"}
    s3.put_object(
        Bucket=bucket,
        Key=f"historical/raw/year={year}/wikipedia.html",
        Body=html.encode("utf-8"),
        ContentType="text/html",
    )
    rows = parse_results_table(html)
    now = dt.datetime.utcnow().isoformat() + "Z"
    for r in rows:
        r["state"] = "TN"
        r["year"] = year
        r["source"] = "wikipedia"
        r["source_url"] = url
        r["fetched_at"] = now

    if rows:
        df = pl.DataFrame(rows)
        buf = io.BytesIO()
        df.write_parquet(buf, compression="zstd")
        s3.put_object(
            Bucket=bucket,
            Key=f"historical/curated/year={year}/results.parquet",
            Body=buf.getvalue(),
            ContentType="application/x-parquet",
        )
    return {"year": year, "ok": True, "rows": len(rows)}


def run(year: int | str = "all", sleep: float = 1.5) -> None:
    s3 = s3_client()
    bucket = os.environ["S3_BUCKET"]
    years = list(WIKI.keys()) if str(year).lower() == "all" else [int(year)]
    print(f"running historical for {len(years)} year(s)")
    for y in years:
        r = run_one(s3, bucket, y)
        print(f"  year={y} rows={r.get('rows','-')} ok={r['ok']}")
        if sleep and y != years[-1]:
            time.sleep(sleep)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--year", default="all")
    p.add_argument("--sleep", type=float, default=1.5)
    a = p.parse_args()
    run(a.year, a.sleep)
