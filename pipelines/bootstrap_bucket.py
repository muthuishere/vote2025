"""
Bootstrap the tnelection2026 bucket on Hetzner Object Storage.

Idempotent. Re-running is safe.
  - Creates the bucket if missing.
  - Locks it down to private (best-effort; Hetzner is private by default).
  - Drops a .keep placeholder under <dataset>/raw/ and <dataset>/curated/
    for every dataset so listings are tidy from day one.

Usage on deemwar-app1:
    set -a; . ~/.config/tnelection2026/env; set +a
    uv run python pipelines/bootstrap_bucket.py
"""

import os
import sys

import boto3
from botocore.client import Config
from botocore.exceptions import ClientError

DATASETS = [
    "results",
    "form20",
    "voters",
    "candidates",
    "historical",
    "caste",
    "religion",
    "alliance",
    "geo",
]


def _client():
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


def ensure_bucket(s3, bucket: str) -> None:
    try:
        s3.head_bucket(Bucket=bucket)
        print(f"[ok]  bucket exists: {bucket}")
        return
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code", "")
        if code not in ("404", "NoSuchBucket", "NotFound"):
            raise
    s3.create_bucket(Bucket=bucket)
    print(f"[new] created bucket: {bucket}")


def check_private(s3, bucket: str) -> None:
    # Hetzner Object Storage is private-by-default; do NOT call
    # put_public_access_block — it succeeds but then blocks the access
    # key itself from PutObject. Just confirm there's no public ACL/policy.
    try:
        acl = s3.get_bucket_acl(Bucket=bucket)
        for g in acl.get("Grants", []):
            grantee = g.get("Grantee", {})
            if grantee.get("URI", "").endswith("AllUsers") or grantee.get("URI", "").endswith("AuthenticatedUsers"):
                print(f"[warn] public ACL grant present on {bucket}: {g}")
                return
        print(f"[ok]  no public ACL grants on {bucket}")
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code", "?")
        print(f"[skip] could not read ACL ({code}) — Hetzner is private by default anyway")


def seed_folders(s3, bucket: str) -> None:
    for ds in DATASETS:
        for phase in ("raw", "curated"):
            key = f"{ds}/{phase}/.keep"
            s3.put_object(Bucket=bucket, Key=key, Body=b"")
        print(f"[ok]  skeleton ready: {ds}/{{raw,curated}}/")


def main() -> int:
    required = ("S3_ENDPOINT", "S3_BUCKET", "S3_ACCESS_KEY", "S3_SECRET_KEY")
    missing = [k for k in required if not os.environ.get(k)]
    if missing:
        print(f"missing env vars: {', '.join(missing)}", file=sys.stderr)
        print("source ~/.config/tnelection2026/env first", file=sys.stderr)
        return 1

    bucket = os.environ["S3_BUCKET"]
    s3 = _client()

    ensure_bucket(s3, bucket)
    check_private(s3, bucket)
    seed_folders(s3, bucket)

    print()
    print("done.")
    print(f"  endpoint : {os.environ['S3_ENDPOINT']}")
    print(f"  bucket   : s3://{bucket}/")
    print(f"  datasets : {', '.join(DATASETS)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
