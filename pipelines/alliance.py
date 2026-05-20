"""
alliance.py — party→alliance mapping per election year.

v1 strategy: vendor a hand-curated seed (verified against the existing
insights.ts and Wikipedia) and store a raw Wikipedia HTML snapshot per
year for future enrichment. Reliable rows now, scraper improvements later.

Usage (deemwar-app1):
    set -a; . /root/.config/tnelection2026/env; set +a
    uv run python pipelines/alliance.py --year 2026
    uv run python pipelines/alliance.py --year all
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import os
import time

import boto3
import httpx
import polars as pl
from botocore.client import Config

UA = "tnelection2026-bot (muthuishere@gmail.com)"

WIKI = {
    2026: "https://en.wikipedia.org/wiki/2026_Tamil_Nadu_Legislative_Assembly_election",
    2021: "https://en.wikipedia.org/wiki/2021_Tamil_Nadu_Legislative_Assembly_election",
    2016: "https://en.wikipedia.org/wiki/2016_Tamil_Nadu_Legislative_Assembly_election",
    2011: "https://en.wikipedia.org/wiki/2011_Tamil_Nadu_Legislative_Assembly_election",
}

# Seed verified against insights.ts (2026) and Wikipedia (2021/2016/2011).
# Party names use the ECI canonical spelling so they join cleanly with
# results/candidate_totals.party.
SEED: dict[int, dict[str, list[str]]] = {
    2026: {
        "DMK-led SPA": [
            "Dravida Munnetra Kazhagam",
            "Indian National Congress",
            "Viduthalai Chiruthaigal Katchi",
            "Communist Party of India",
            "Communist Party of India  (Marxist)",
            "Indian Union Muslim League",
            "Desiya Murpokku Dravida Kazhagam",
            "Marumalarchi Dravida Munnetra Kazhagam",
            "Kongunadu Makkal Desia Katchi",
        ],
        "AIADMK-led NDA": [
            "All India Anna Dravida Munnetra Kazhagam",
            "Bharatiya Janata Party",
            "Pattali Makkal Katchi",
            "Amma Makkal Munnettra Kazagam",
        ],
        "TVK": ["Tamilaga Vettri Kazhagam"],
        "NTK": ["Naam Tamilar Katchi"],
    },
    2021: {
        "DMK-led SPA": [
            "Dravida Munnetra Kazhagam",
            "Indian National Congress",
            "Viduthalai Chiruthaigal Katchi",
            "Communist Party of India",
            "Communist Party of India  (Marxist)",
            "Indian Union Muslim League",
            "Marumalarchi Dravida Munnetra Kazhagam",
            "Manithaneya Makkal Katchi",
        ],
        "AIADMK-led NDA": [
            "All India Anna Dravida Munnetra Kazhagam",
            "Bharatiya Janata Party",
            "Pattali Makkal Katchi",
            "Tamil Maanila Congress (Moopanar)",
        ],
        "AMMK": ["Amma Makkal Munnettra Kazagam"],
        "MNM": ["Makkal Needhi Maiam"],
        "NTK": ["Naam Tamilar Katchi"],
    },
    2016: {
        "AIADMK": ["All India Anna Dravida Munnetra Kazhagam"],
        "DMK-INC": ["Dravida Munnetra Kazhagam", "Indian National Congress"],
        "DMDK-People's Welfare Front": [
            "Desiya Murpokku Dravida Kazhagam",
            "Marumalarchi Dravida Munnetra Kazhagam",
            "Communist Party of India",
            "Communist Party of India  (Marxist)",
            "Viduthalai Chiruthaigal Katchi",
            "Tamil Maanila Congress (Moopanar)",
        ],
        "BJP-led NDA": ["Bharatiya Janata Party", "Pattali Makkal Katchi"],
    },
    2011: {
        "AIADMK+": [
            "All India Anna Dravida Munnetra Kazhagam",
            "Desiya Murpokku Dravida Kazhagam",
            "Communist Party of India",
            "Communist Party of India  (Marxist)",
        ],
        "DMK+": [
            "Dravida Munnetra Kazhagam",
            "Indian National Congress",
            "Viduthalai Chiruthaigal Katchi",
            "Puthiya Tamilagam",
        ],
    },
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


def put_parquet(s3, bucket: str, key: str, df: pl.DataFrame) -> None:
    buf = io.BytesIO()
    df.write_parquet(buf, compression="zstd")
    s3.put_object(Bucket=bucket, Key=key, Body=buf.getvalue(), ContentType="application/x-parquet")


def fetch_wiki(year: int) -> tuple[str, str]:
    url = WIKI[year]
    try:
        with httpx.Client(headers={"User-Agent": UA}, timeout=30.0) as c:
            r = c.get(url)
            r.raise_for_status()
            return url, r.text
    except Exception as e:
        return url, f"<!-- fetch failed: {type(e).__name__}: {e} -->"


def run_one(s3, bucket: str, year: int) -> dict:
    if year not in SEED:
        return {"year": year, "ok": False, "error": "no seed"}
    url, html = fetch_wiki(year)
    s3.put_object(
        Bucket=bucket,
        Key=f"alliance/raw/year={year}/wikipedia.html",
        Body=html.encode("utf-8"),
        ContentType="text/html",
    )
    rows = []
    now = dt.datetime.utcnow().isoformat() + "Z"
    for alliance, parties in SEED[year].items():
        for p in parties:
            rows.append({
                "state": "TN",
                "year": year,
                "party": p,
                "alliance": alliance,
                "source": "seed_verified_against_wikipedia",
                "source_url": url,
                "fetched_at": now,
            })
    put_parquet(s3, bucket, f"alliance/curated/year={year}/alliance.parquet", pl.DataFrame(rows))
    return {"year": year, "ok": True, "rows": len(rows), "alliances": len(SEED[year])}


def run(year: int | str = "all", sleep: float = 1.0) -> None:
    s3 = s3_client()
    bucket = os.environ["S3_BUCKET"]
    years = list(SEED.keys()) if str(year).lower() == "all" else [int(year)]
    print(f"running alliance for {len(years)} year(s)")
    for y in years:
        r = run_one(s3, bucket, y)
        print(f"  year={y} alliances={r.get('alliances','-')} rows={r.get('rows','-')} ok={r['ok']}")
        if sleep and y != years[-1]:
            time.sleep(sleep)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--year", default="all")
    p.add_argument("--sleep", type=float, default=1.0)
    a = p.parse_args()
    run(a.year, a.sleep)
