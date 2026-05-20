"""
geo.py — TN Assembly Constituency polygons from DataMeet.

Fetches DataMeet's India_AC shapefile, filters to TN, writes one parquet
of AC polygons (as WKT) to s3://tnelection2026/geo/curated/.

Run-once-for-all (no --ac flag).

Usage (deemwar-app1):
    set -a; . /root/.config/tnelection2026/env; set +a
    uv run python pipelines/geo.py
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import os
import tempfile

import boto3
import httpx
import polars as pl
import shapefile
from botocore.client import Config

UA = "tnelection2026-bot (muthuishere@gmail.com)"
RAW_BASE = "https://raw.githubusercontent.com/datameet/maps/master/assembly-constituencies"
COMPONENTS = ["shp", "dbf", "shx", "prj"]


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


def fetch_shapefile(workdir: str) -> dict[str, str]:
    """Download all four shapefile components into workdir. Returns path map."""
    paths: dict[str, str] = {}
    with httpx.Client(headers={"User-Agent": UA}, timeout=120.0, follow_redirects=True) as c:
        for ext in COMPONENTS:
            url = f"{RAW_BASE}/India_AC.{ext}"
            r = c.get(url)
            r.raise_for_status()
            local = os.path.join(workdir, f"India_AC.{ext}")
            with open(local, "wb") as fp:
                fp.write(r.content)
            paths[ext] = local
    return paths


def upload_raw(s3, bucket: str, paths: dict[str, str]) -> None:
    for ext, local in paths.items():
        with open(local, "rb") as fp:
            body = fp.read()
        s3.put_object(
            Bucket=bucket,
            Key=f"geo/raw/datameet/India_AC.{ext}",
            Body=body,
            ContentType="application/octet-stream",
        )


def points_to_wkt(points: list[tuple[float, float]]) -> str:
    return "(" + ", ".join(f"{x:.6f} {y:.6f}" for x, y in points) + ")"


def shape_to_wkt(shape) -> str:
    """Convert pyshp polygon/multipolygon to WKT."""
    pts = list(shape.points)
    parts = list(shape.parts) + [len(pts)]
    rings = [pts[parts[i]:parts[i + 1]] for i in range(len(parts) - 1)]
    rings_wkt = [points_to_wkt(r) for r in rings if len(r) >= 3]
    if len(rings_wkt) == 1:
        return f"POLYGON ({rings_wkt[0]})"
    return "MULTIPOLYGON ((" + "), (".join(rings_wkt) + "))"


def find_field(field_names: list[str], candidates: list[str]) -> str | None:
    upper = {f.upper(): f for f in field_names}
    for c in candidates:
        if c.upper() in upper:
            return upper[c.upper()]
    return None


def run() -> None:
    s3 = s3_client()
    bucket = os.environ["S3_BUCKET"]

    with tempfile.TemporaryDirectory() as workdir:
        print(f"downloading DataMeet shapefile into {workdir}")
        paths = fetch_shapefile(workdir)
        upload_raw(s3, bucket, paths)
        print(f"  raw uploaded: 4 components to geo/raw/datameet/")

        reader = shapefile.Reader(paths["shp"])
        fields = [f[0] for f in reader.fields if f[0] != "DeletionFlag"]
        print(f"  shapefile fields: {fields}")

        f_state = find_field(fields, ["ST_NAME", "STATE", "ST_NM", "STATE_NAME"])
        f_ac_no = find_field(fields, ["AC_NO", "AC_NUM", "AC_ID", "AC_CODE", "AC"])
        f_ac_name = find_field(fields, ["AC_NAME", "AC_NM", "NAME", "AC_LABEL"])

        if not f_state:
            raise RuntimeError(f"could not find state field in {fields}")

        rows = []
        now = dt.datetime.utcnow().isoformat() + "Z"
        for sr in reader.iterShapeRecords():
            rec = sr.record.as_dict()
            state_val = str(rec.get(f_state, ""))
            if "TAMIL NADU" not in state_val.upper() and state_val.upper() != "TN":
                continue
            ac_no_raw = rec.get(f_ac_no) if f_ac_no else None
            try:
                ac_no = int(ac_no_raw) if ac_no_raw is not None else None
            except (TypeError, ValueError):
                ac_no = None
            ac_name = str(rec.get(f_ac_name, "")) if f_ac_name else ""
            try:
                wkt = shape_to_wkt(sr.shape)
            except Exception as e:
                wkt = f"INVALID({type(e).__name__})"
            rows.append({
                "state": "TN",
                "year": 2026,
                "ac_no": ac_no,
                "ac_name": ac_name,
                "wkt": wkt,
                "source": "datameet",
                "source_url": f"{RAW_BASE}/India_AC.shp",
                "fetched_at": now,
            })

    df = pl.DataFrame(rows)
    buf = io.BytesIO()
    df.write_parquet(buf, compression="zstd")
    s3.put_object(
        Bucket=bucket,
        Key="geo/curated/year=2026/ac_polygons.parquet",
        Body=buf.getvalue(),
        ContentType="application/x-parquet",
    )

    print(f"  TN polygons: {len(rows)} (expected 234)")
    print(f"  curated: s3://{bucket}/geo/curated/year=2026/ac_polygons.parquet")


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    run()
