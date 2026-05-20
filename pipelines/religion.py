"""
religion.py — Per-AC religion composition (state-level baseline + optional
Wikipedia AC prose).

v1: TN state-level religion percentages (Census 2011 / Pew 2021 figures,
vendored) applied as a baseline to every AC. The state-level baseline
gets clearly labelled `confidence=low` because it's not AC-resolved. v2
follow-up: integrate Census C-01 at sub-district + area-weighted to AC.

Usage (deemwar-app1):
    set -a; . /root/.config/tnelection2026/env; set +a
    uv run python pipelines/religion.py --ac 13
    uv run python pipelines/religion.py --ac all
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

UA = "tnelection2026-bot (muthuishere@gmail.com)"
TN_AC_MAX = 234

# Census 2011 religion shares for Tamil Nadu (round to nearest 0.1%).
# Source: Census 2011 C-01 state table — same numbers reported by Pew 2021.
TN_RELIGION_2011: list[tuple[str, float]] = [
    ("Hindu", 87.6),
    ("Christian", 6.1),
    ("Muslim", 5.9),
    ("Jain", 0.1),
    ("Sikh", 0.0),
    ("Buddhist", 0.0),
    ("Other", 0.3),
]
SOURCE_URL = "https://censusindia.gov.in/2011-Common/C-01.html"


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


def fetch_wikipedia(ac_name_clean: str) -> tuple[str, str]:
    base = "https://en.wikipedia.org/wiki/"
    title_candidates = [
        f"{ac_name_clean}_(state_assembly_constituency)",
        f"{ac_name_clean}_Assembly_constituency",
        ac_name_clean,
    ]
    with httpx.Client(headers={"User-Agent": UA}, timeout=30.0, follow_redirects=True) as c:
        for title in title_candidates:
            url = base + urllib.parse.quote(title.replace(" ", "_"))
            try:
                r = c.get(url)
                if r.status_code == 200:
                    return url, r.text
            except Exception:
                pass
    return "", ""


def run_one(s3, con, bucket: str, ac_no: int, year: int = 2026, sleep: float = 1.0) -> dict:
    ac_name_raw = ac_name_from_results(con, bucket, ac_no, year) or ""
    ac_name_clean = re.sub(r"\s*\((SC|ST)\)\s*$", "", ac_name_raw, flags=re.IGNORECASE).strip().title()

    rows: list[dict] = []
    now = dt.datetime.utcnow().isoformat() + "Z"

    # State-level baseline rows (one per religion)
    for religion, pct in TN_RELIGION_2011:
        rows.append({
            "state": "TN", "year": year,
            "ac_no": ac_no, "ac_name": ac_name_raw,
            "religion": religion,
            "pct": pct,
            "notes": None,
            "source": "TN_state_baseline_census_2011",
            "source_url": SOURCE_URL,
            "confidence": "low",
            "fetched_at": now,
        })

    # Optional Wikipedia prose — keep raw, don't try to extract numbers
    if ac_name_clean:
        wiki_url, wiki_html = fetch_wikipedia(ac_name_clean)
        if wiki_url:
            s3.put_object(
                Bucket=bucket,
                Key=f"religion/raw/year={year}/ac={ac_no}/wikipedia.html",
                Body=wiki_html.encode("utf-8"),
                ContentType="text/html",
            )
    if sleep:
        time.sleep(sleep)

    df = pl.DataFrame(rows)
    buf = io.BytesIO()
    df.write_parquet(buf, compression="zstd")
    s3.put_object(
        Bucket=bucket,
        Key=f"religion/curated/year={year}/ac={ac_no}/religion.parquet",
        Body=buf.getvalue(),
        ContentType="application/x-parquet",
    )
    return {"ac_no": ac_no, "ac_name": ac_name_raw, "rows": len(rows), "ok": True}


def run(ac: int | str = 13, year: int = 2026, sleep: float = 1.0) -> None:
    s3 = s3_client()
    con = duck_s3()
    bucket = os.environ["S3_BUCKET"]
    acs = list(range(1, TN_AC_MAX + 1)) if str(ac).lower() == "all" else [int(ac)]
    print(f"running religion spike for {len(acs)} AC(s)")
    for ac_no in acs:
        try:
            r = run_one(s3, con, bucket, ac_no, year, sleep)
        except Exception as e:
            r = {"ac_no": ac_no, "ok": False, "error": f"{type(e).__name__}: {str(e)[:60]}"}
        if r["ok"]:
            print(f"  AC {ac_no:>3} {r.get('ac_name','?'):<25} rows={r['rows']}")
        else:
            print(f"  AC {ac_no:>3} FAILED: {r['error']}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ac", default="13")
    p.add_argument("--year", type=int, default=2026)
    p.add_argument("--sleep", type=float, default=1.0)
    a = p.parse_args()
    run(a.ac, a.year, a.sleep)
