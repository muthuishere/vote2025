"""
voters_ocr.py — OCR + parse TN electoral roll PDFs from S3, write parquet.

Runs on deemwar-app1 (12 cores, fast tesseract + poppler). The PDFs were
uploaded by `voters.py` from the laptop. This is the compute-heavy half:

  s3://tnelection2026/voters/raw/year=YYYY/ac=NN/booth=BBB/roll.pdf
      │
      │  pdftoppm → PNG per page (300 DPI)
      │  tesseract → text per page (English)
      │  regex → voter names
      │  _name_inference.classify_name → religion + caste
      ▼
  s3://tnelection2026/voters/curated/year=YYYY/ac=NN/voter_list.parquet
  s3://tnelection2026/voters/curated/year=YYYY/ac=NN/booth_composition.parquet

Parallel across booths (multiprocessing.Pool). Each booth's pages are
OCR'd serially within the worker — tesseract is itself multi-threaded.

Usage:
    cd /root/tnelection2026
    set -a; . /root/.config/tnelection2026/env; set +a
    uv run python pipelines/voters_ocr.py --ac 13 --workers 8
"""

from __future__ import annotations

import argparse
import io
import multiprocessing as mp
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import boto3
import polars as pl
from botocore.client import Config

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _name_inference import classify_name  # noqa: E402

ELECTION_YEAR = 2026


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


# ---------- OCR ----------

def ocr_pdf(pdf_bytes: bytes, workdir: Path) -> str:
    """Render PDF to PNGs and OCR each page. Returns concatenated text."""
    pdf_path = workdir / "in.pdf"
    pdf_path.write_bytes(pdf_bytes)
    # Render at 250 DPI (300 is overkill for our needs, 250 is ~2x faster)
    subprocess.run(
        ["pdftoppm", "-r", "250", "-png", str(pdf_path), str(workdir / "p")],
        check=True, capture_output=True,
    )
    pngs = sorted(workdir.glob("p-*.png"))
    texts: list[str] = []
    for png in pngs:
        out = png.with_suffix("")
        subprocess.run(
            ["tesseract", str(png), str(out), "-l", "eng", "--psm", "6"],
            check=True, capture_output=True,
        )
        texts.append(out.with_suffix(".txt").read_text(errors="ignore"))
        png.unlink(missing_ok=True)
        out.with_suffix(".txt").unlink(missing_ok=True)
    return "\n".join(texts)


# ---------- Parser ----------

# Each "Name : XXX" introduces one voter. The OCR layout has 3 columns
# side-by-side: "Name : A - Name : B - Name : C" on one line, etc.
NAME_RE = re.compile(
    r"Name\s*[:|]\s*([A-Z][A-Za-z .]{1,55}?)(?=\s*[-•]?\s*(?:Name\s*[:|]|$|\n))",
    re.MULTILINE,
)

# Sometimes OCR mangles ":" to "+" or "I" — accept variants
AGE_RE = re.compile(r"Age\s*[:+]?\s*(\d{1,3})")
GENDER_RE = re.compile(r"Gender\s*[:+]?\s*(Male|Female|male|female|Fernale)")


def parse_voter_names(text: str) -> list[str]:
    """Extract voter names from OCR'd page text."""
    names: list[str] = []
    for m in NAME_RE.finditer(text):
        n = m.group(1).strip().rstrip("-").rstrip(",").strip()
        # Filter obvious junk: too short, all caps single word, or contains digit
        if len(n) < 3 or re.search(r"\d", n):
            continue
        if n.lower() in ("name", "father", "husband", "mother", "other"):
            continue
        names.append(n)
    return names


# ---------- Per-booth job ----------

def process_booth(args: tuple) -> dict:
    """
    Worker function — runs in a child process. Each worker has its own
    s3 client.
    """
    ac_no, booth_no, year = args
    bucket = os.environ["S3_BUCKET"]
    s3 = s3_client()

    raw_key = f"voters/raw/year={year}/ac={ac_no}/booth={booth_no:03d}/roll.pdf"
    out_key = f"voters/curated/year={year}/ac={ac_no}/booth={booth_no:03d}/voters.parquet"

    # Skip if already OCR'd
    try:
        s3.head_object(Bucket=bucket, Key=out_key)
        return {"ac_no": ac_no, "booth_no": booth_no, "ok": True, "skipped": True, "voters": 0}
    except Exception:
        pass

    try:
        pdf = s3.get_object(Bucket=bucket, Key=raw_key)["Body"].read()
    except Exception as e:
        return {"ac_no": ac_no, "booth_no": booth_no, "ok": False, "error": f"raw fetch: {e}"}

    t0 = time.time()
    with tempfile.TemporaryDirectory() as td:
        try:
            text = ocr_pdf(pdf, Path(td))
        except Exception as e:
            return {"ac_no": ac_no, "booth_no": booth_no, "ok": False, "error": f"ocr: {e}"}

    names = parse_voter_names(text)
    t_ocr = time.time() - t0

    rows = []
    for n in names:
        cls = classify_name(n)
        rows.append({
            "ac_no": ac_no, "booth_no": booth_no,
            "name": n,
            "inferred_religion": cls["religion"],
            "inferred_caste": cls["caste"],
            "religion_confidence": cls["religion_confidence"],
            "caste_confidence": cls["caste_confidence"],
        })

    if rows:
        df = pl.DataFrame(rows)
        buf = io.BytesIO()
        df.write_parquet(buf, compression="zstd")
        s3.put_object(Bucket=bucket, Key=out_key, Body=buf.getvalue(),
                      ContentType="application/x-parquet")

    return {
        "ac_no": ac_no, "booth_no": booth_no, "ok": True,
        "voters": len(rows),
        "ocr_seconds": round(t_ocr, 1),
    }


# ---------- Driver ----------

def list_booths(s3, bucket: str, ac_no: int, year: int) -> list[int]:
    prefix = f"voters/raw/year={year}/ac={ac_no}/"
    booths = []
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            m = re.search(r"booth=(\d+)/roll\.pdf", obj["Key"])
            if m:
                booths.append(int(m.group(1)))
    return sorted(set(booths))


def aggregate_ac(s3, bucket: str, ac_no: int, year: int) -> None:
    """Read all booth voter parquets, write AC-level voter_list +
    booth_composition rollups."""
    prefix = f"voters/curated/year={year}/ac={ac_no}/booth="
    keys = []
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            if obj["Key"].endswith("voters.parquet"):
                keys.append(obj["Key"])
    if not keys:
        return
    dfs = []
    for k in keys:
        body = s3.get_object(Bucket=bucket, Key=k)["Body"].read()
        dfs.append(pl.read_parquet(io.BytesIO(body)))
    voters_df = pl.concat(dfs)
    buf = io.BytesIO()
    voters_df.write_parquet(buf, compression="zstd")
    s3.put_object(Bucket=bucket, Key=f"voters/curated/year={year}/ac={ac_no}/voter_list.parquet",
                  Body=buf.getvalue(), ContentType="application/x-parquet")

    # Booth-level composition
    comp = (
        voters_df.group_by(["ac_no", "booth_no", "inferred_religion"])
        .agg(pl.len().alias("count"))
        .with_columns([
            pl.col("count").sum().over(["ac_no", "booth_no"]).alias("total"),
        ])
        .with_columns([(100.0 * pl.col("count") / pl.col("total")).round(2).alias("pct")])
        .rename({"inferred_religion": "category"})
        .with_columns(pl.lit("religion").alias("kind"))
    )
    comp_caste = (
        voters_df.filter(pl.col("inferred_caste").is_not_null())
        .group_by(["ac_no", "booth_no", "inferred_caste"])
        .agg(pl.len().alias("count"))
        .with_columns([
            pl.col("count").sum().over(["ac_no", "booth_no"]).alias("total"),
        ])
        .with_columns([(100.0 * pl.col("count") / pl.col("total")).round(2).alias("pct")])
        .rename({"inferred_caste": "category"})
        .with_columns(pl.lit("caste").alias("kind"))
    )
    composition_df = pl.concat([comp, comp_caste])
    buf = io.BytesIO()
    composition_df.write_parquet(buf, compression="zstd")
    s3.put_object(Bucket=bucket, Key=f"voters/curated/year={year}/ac={ac_no}/booth_composition.parquet",
                  Body=buf.getvalue(), ContentType="application/x-parquet")


def run(ac: int, year: int = ELECTION_YEAR, workers: int = 8,
        max_booths: int | None = None) -> None:
    s3 = s3_client()
    bucket = os.environ["S3_BUCKET"]
    booths = list_booths(s3, bucket, ac, year)
    if not booths:
        print(f"no PDFs in s3://{bucket}/voters/raw/year={year}/ac={ac}/")
        return
    if max_booths:
        booths = booths[:max_booths]

    jobs = [(ac, b, year) for b in booths]
    print(f"OCR {len(jobs)} booths for AC {ac} using {workers} workers")
    t0 = time.time()
    results = []
    with mp.Pool(workers) as pool:
        for r in pool.imap_unordered(process_booth, jobs):
            results.append(r)
            tag = "skipped" if r.get("skipped") else "ok" if r["ok"] else "FAIL"
            print(f"  AC {r['ac_no']} booth {r['booth_no']:>3} {tag} voters={r.get('voters', 0)} ocr={r.get('ocr_seconds','-')}s {r.get('error','')}")
    t_total = time.time() - t0
    ok = sum(1 for r in results if r["ok"] and not r.get("skipped"))
    print(f"\nfinished {ok}/{len(results)} new in {t_total:.1f}s "
          f"({t_total/max(ok,1):.1f}s per booth, {ok*60/max(t_total,1):.0f} booths/min)")

    print("aggregating AC-level parquets ...")
    aggregate_ac(s3, bucket, ac, year)
    print("done.")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ac", type=int, default=13)
    p.add_argument("--year", type=int, default=ELECTION_YEAR)
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--max-booths", type=int, default=None)
    a = p.parse_args()
    run(a.ac, a.year, a.workers, max_booths=a.max_booths)
