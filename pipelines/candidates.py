"""
candidates.py — MyNeta candidate-level data for TN 2026.

For each AC, scrape MyNeta's constituency index then each candidate page,
extracting party, age, education, profession, criminal cases, assets,
liabilities. Builds the ac_no -> myneta_constituency_id mapping once and
caches it in S3.

Usage (deemwar-app1):
    set -a; . /root/.config/tnelection2026/env; set +a
    uv run python pipelines/candidates.py --ac 13
    uv run python pipelines/candidates.py --ac all
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import os
import re
import time

import boto3
import duckdb
import httpx
import polars as pl
from botocore.client import Config
from botocore.exceptions import ClientError
from selectolax.parser import HTMLParser

UA = "tnelection2026-bot (muthuishere@gmail.com)"
BASE = "https://www.myneta.info/TamilNadu2026"
# Home page lists all 234 ACs with constituency_id in unquoted hrefs.
INDEX = f"{BASE}/"
TN_AC_MAX = 234
MAP_KEY = "candidates/raw/myneta_ac_map.json"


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


def _norm_ac_name(s: str) -> str:
    """Uppercase, strip (SC)/(ST) tags + whitespace + punctuation noise."""
    s = re.sub(r"\s*\((SC|ST)\)\s*", " ", s or "", flags=re.IGNORECASE)
    s = re.sub(r"[^A-Z0-9]+", "", s.upper())
    return s


def _eci_ac_index(bucket: str, year: int) -> dict[int, str]:
    """ac_no -> ac_name from results.curated.candidate_totals (S3)."""
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs;")
    con.execute(f"SET s3_endpoint='{os.environ['S3_ENDPOINT']}'")
    con.execute(f"SET s3_access_key_id='{os.environ['S3_ACCESS_KEY']}'")
    con.execute(f"SET s3_secret_access_key='{os.environ['S3_SECRET_KEY']}'")
    con.execute("SET s3_url_style='path'")
    con.execute(f"SET s3_region='{os.environ.get('S3_REGION', 'hel1')}'")
    rows = con.execute(
        f"SELECT DISTINCT ac_no, ac_name "
        f"FROM read_parquet('s3://{bucket}/results/curated/year={year}/ac=*/candidate_totals.parquet', hive_partitioning=true) "
        f"WHERE ac_name IS NOT NULL AND ac_name != ''"
    ).fetchall()
    return {int(r[0]): str(r[1]) for r in rows}


def build_ac_map(s3, bucket: str, year: int = 2026) -> dict[int, dict]:
    """ac_no -> {myneta_id, ac_name}. Cached in S3."""
    try:
        obj = s3.get_object(Bucket=bucket, Key=MAP_KEY)
        cached = json.loads(obj["Body"].read())
        if cached:
            return {int(k): v for k, v in cached.items()}
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") not in ("404", "NoSuchKey"):
            raise

    print("  scraping MyNeta TN 2026 home for ac map ...")
    html = fetch(INDEX)
    s3.put_object(Bucket=bucket, Key="candidates/raw/index.html", Body=html.encode("utf-8"), ContentType="text/html")

    # MyNeta uses UNQUOTED href values:
    #   href=index.php?action=show_candidates&constituency_id=6  title='...'>KOLATHUR</a>
    myneta_pairs: list[tuple[int, str]] = []
    for m in re.finditer(
        r"constituency_id=(\d+)[^>]*>\s*([A-Z][A-Z .'()&\-]+?)\s*</a>",
        html,
    ):
        myneta_pairs.append((int(m.group(1)), m.group(2).strip()))
    print(f"  myneta links parsed: {len(myneta_pairs)}")

    eci_map = _eci_ac_index(bucket, year)
    print(f"  eci ac index: {len(eci_map)}")

    # Match by normalized name
    myneta_by_name = {_norm_ac_name(n): (mid, n) for mid, n in myneta_pairs}
    out: dict[int, dict] = {}
    for ac_no, ac_name in eci_map.items():
        key = _norm_ac_name(ac_name)
        if key in myneta_by_name:
            mid, mname = myneta_by_name[key]
            out[ac_no] = {"myneta_id": mid, "ac_name": ac_name, "myneta_name": mname}

    s3.put_object(
        Bucket=bucket,
        Key=MAP_KEY,
        Body=json.dumps({str(k): v for k, v in out.items()}, indent=2).encode("utf-8"),
        ContentType="application/json",
    )
    print(f"  ac map built: {len(out)} / {len(eci_map)} ECI ACs matched to MyNeta")
    return out


def parse_rupee(s: str) -> int | None:
    if not s:
        return None
    m = re.search(r"Rs\s*([0-9,]+)", s)
    if m:
        try:
            return int(m.group(1).replace(",", ""))
        except ValueError:
            return None
    m = re.search(r"([0-9,]+)", s)
    if m:
        try:
            return int(m.group(1).replace(",", ""))
        except ValueError:
            return None
    return None


def parse_int(s: str) -> int | None:
    if not s:
        return None
    m = re.search(r"\d+", s)
    return int(m.group(0)) if m else None


def parse_candidate_list(html: str) -> list[tuple[int, str]]:
    """Returns list of (myneta_candidate_id, candidate_label_text) from the AC index page."""
    tree = HTMLParser(html)
    out = []
    for a in tree.css("a"):
        href = a.attributes.get("href", "")
        m = re.search(r"candidate_id=(\d+)", href)
        if not m:
            continue
        cid = int(m.group(1))
        text = a.text(strip=True)
        if text:
            out.append((cid, text))
    # Dedup
    seen = set()
    uniq = []
    for cid, label in out:
        if cid in seen:
            continue
        seen.add(cid)
        uniq.append((cid, label))
    return uniq


def parse_candidate_page(html: str) -> dict:
    """Best-effort extraction of MyNeta's per-candidate page fields."""
    tree = HTMLParser(html)
    text = tree.text(separator="\n")

    def grab(label_patterns: list[str]) -> str:
        for pat in label_patterns:
            m = re.search(pat + r"\s*[:\-]?\s*(.+?)(?:\n|$)", text, re.IGNORECASE)
            if m:
                return m.group(1).strip()
        return ""

    return {
        "candidate": grab([r"Name\s*$", r"Candidate Name"]) or (tree.css_first("h1, h2, h3").text(strip=True) if tree.css_first("h1, h2, h3") else ""),
        "party": grab([r"Party"]),
        "age": parse_int(grab([r"Age"])),
        "education": grab([r"Educational Details", r"Education"]),
        "profession": grab([r"Profession", r"Self Profession"]),
        "criminal_cases": parse_int(grab([r"Criminal Cases", r"No\.? of Criminal Cases"])),
        "total_assets_inr": parse_rupee(grab([r"Total Assets", r"Assets"])),
        "total_liabilities_inr": parse_rupee(grab([r"Total Liabilities", r"Liabilities"])),
    }


def run_one(s3, bucket: str, ac_no: int, year: int = 2026, sleep: float = 0.5) -> dict:
    ac_map = build_ac_map(s3, bucket)
    if ac_no not in ac_map:
        return {"ac_no": ac_no, "ok": False, "error": "not in myneta map"}
    myneta_id = ac_map[ac_no]["myneta_id"]
    ac_name = ac_map[ac_no]["ac_name"]

    ac_url = f"{BASE}/index.php?action=show_candidates&constituency_id={myneta_id}"
    ac_html = fetch(ac_url)
    s3.put_object(
        Bucket=bucket,
        Key=f"candidates/raw/year={year}/ac={ac_no}/ac_index.html",
        Body=ac_html.encode("utf-8"),
        ContentType="text/html",
    )
    candidates = parse_candidate_list(ac_html)

    rows: list[dict] = []
    now = dt.datetime.utcnow().isoformat() + "Z"
    for cid, _label in candidates:
        cand_url = f"{BASE}/candidate.php?candidate_id={cid}"
        try:
            chtml = fetch(cand_url)
        except httpx.HTTPError:
            continue
        s3.put_object(
            Bucket=bucket,
            Key=f"candidates/raw/year={year}/ac={ac_no}/candidate_{cid}.html",
            Body=chtml.encode("utf-8"),
            ContentType="text/html",
        )
        fields = parse_candidate_page(chtml)
        rows.append({
            "state": "TN", "year": year,
            "ac_no": ac_no, "ac_name": ac_name,
            "myneta_constituency_id": myneta_id,
            "myneta_candidate_id": cid,
            **fields,
            "source_url": cand_url,
            "fetched_at": now,
        })
        if sleep:
            time.sleep(sleep)

    if rows:
        df = pl.DataFrame(rows)
        buf = io.BytesIO()
        df.write_parquet(buf, compression="zstd")
        s3.put_object(
            Bucket=bucket,
            Key=f"candidates/curated/year={year}/ac={ac_no}/candidates.parquet",
            Body=buf.getvalue(),
            ContentType="application/x-parquet",
        )

    return {
        "ac_no": ac_no, "ac_name": ac_name, "ok": True,
        "candidates": len(rows),
    }


def run(ac: int | str = 13, year: int = 2026, sleep: float = 0.5) -> None:
    s3 = s3_client()
    bucket = os.environ["S3_BUCKET"]
    acs = list(range(1, TN_AC_MAX + 1)) if str(ac).lower() == "all" else [int(ac)]
    print(f"running candidates spike for {len(acs)} AC(s)")
    for ac_no in acs:
        try:
            r = run_one(s3, bucket, ac_no, year, sleep)
        except Exception as e:
            r = {"ac_no": ac_no, "ok": False, "error": f"{type(e).__name__}: {str(e)[:60]}"}
        if r["ok"]:
            print(f"  AC {ac_no:>3} {r.get('ac_name','?'):<25} candidates={r['candidates']}")
        else:
            print(f"  AC {ac_no:>3} FAILED: {r['error']}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ac", default="13")
    p.add_argument("--year", type=int, default=2026)
    p.add_argument("--sleep", type=float, default=0.5)
    a = p.parse_args()
    run(a.ac, a.year, a.sleep)
