"""
path_a_build.py — AC-level analyser using only free open data.

Inputs (downloaded under /tmp/path_a_data/):
  - census_tn_religion.xls         (Census 2011 C-01, TN sub-district)
  - kracekumar_2021_detailed_results.csv  (TN 2021 AE results, candidate-level)
  - existing S3: results/curated/year=2026/ac=N/candidate_totals.parquet

Outputs (S3):
  - demographics/curated/district_religion.parquet
  - demographics/curated/ac_demographics.parquet (district religion applied to ACs)
  - insights/curated/ac_swing_2021_to_2026.parquet
  - insights/curated/swing_vs_religion.parquet
  - docs/insights/path_a_summary.json (key headline numbers)
  - docs/insights/path_a_summary.md   (readable summary)

Strategy:
  Census 2011 → district-level religion %
  kracekumar 2021 → AC → district mapping + 2021 vote shares
  S3 2026 results → 2026 vote shares
  Join → swing analysis × demographic mix
"""

from __future__ import annotations

import datetime as dt
import io
import json
import os
import re
import sys
from pathlib import Path

import boto3
import polars as pl
from botocore.client import Config

DATA = Path("/tmp/path_a_data")
REPO = Path(__file__).resolve().parent.parent
INSIGHTS = REPO / "docs" / "insights"
INSIGHTS.mkdir(parents=True, exist_ok=True)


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
    print(f"  wrote s3://{bucket}/{key}  ({len(df)} rows)")


# ---------- Step 1: parse Census 2011 TN religion at district level ----------

# Religion column groups in DDW33C-01 (positions in the 34-col XLS):
# After 7 header cols (Table, State, District, Tehsil, Area, Town/Village, Level)
# Each religion has 3 cols (Persons/Males/Females).
# Order: Total Population, Hindu, Muslim, Christian, Sikh, Buddhist, Jain, Other, Not Stated
# So: cols 7-9 = total persons/m/f, 10-12 = hindu p/m/f, 13-15 = muslim p/m/f,
#   16-18 = christian, 19-21 = sikh, 22-24 = buddhist, 25-27 = jain, 28-30 = other,
#   31-33 = not stated.

CENSUS_RELIGIONS = {
    "Total": 7,
    "Hindu": 10,
    "Muslim": 13,
    "Christian": 16,
    "Sikh": 19,
    "Buddhist": 22,
    "Jain": 25,
    "Other": 28,
    "NotStated": 31,
}


def parse_census_religion() -> pl.DataFrame:
    """Returns one row per (district_code, district_name) with religion total population."""
    df = pl.read_excel(DATA / "census_tn_religion.xls", engine="calamine")
    # Skip first 4 header rows; columns are __UNNAMED__0..__UNNAMED__33
    df = df.slice(4, len(df) - 4)

    # Useful columns (raw int):
    # 1 = state code, 2 = district code, 3 = tehsil code, 4 = area name, 5 = total/rural/urban marker
    # We want only rows where tehsil_code == '00000' (district aggregate) AND
    # the area marker indicates Total (not just rural or urban).

    rows = []
    for r in df.iter_rows(named=True):
        cols = list(r.values())
        try:
            state_code = cols[1]
            dist_code = cols[2]
            tehsil_code = cols[3]
            town_code = cols[4]
            area_name = cols[5]
            tru_marker = cols[6]
        except IndexError:
            continue
        # District aggregate = tehsil 00000 AND town 000000 AND Total only
        if str(tehsil_code) != "00000":
            continue
        if str(town_code) != "000000":
            continue
        if str(tru_marker).strip().upper() != "TOTAL":
            continue
        if str(dist_code) == "000":
            continue  # state aggregate
        # district name is in cols[5], format: "District - XXX"
        area = str(area_name).strip()
        if area.startswith("District - "):
            area = area[len("District - "):]

        row = {
            "district_code": str(dist_code),
            "district_name": area,
        }
        for religion, col_idx in CENSUS_RELIGIONS.items():
            try:
                row[f"{religion}_persons"] = int(cols[col_idx])
            except (ValueError, TypeError, IndexError):
                row[f"{religion}_persons"] = 0
        rows.append(row)

    df_out = pl.DataFrame(rows)
    # Compute percentages
    total_col = "Total_persons"
    for religion in CENSUS_RELIGIONS:
        if religion == "Total":
            continue
        df_out = df_out.with_columns(
            (100.0 * pl.col(f"{religion}_persons") / pl.col(total_col)).round(2).alias(f"{religion}_pct")
        )
    print(f"Census 2011 TN district-level: {len(df_out)} districts")
    return df_out


# ---------- Step 2: parse kracekumar 2021 ----------

def parse_kk_2021() -> pl.DataFrame:
    df = pl.read_csv(DATA / "kracekumar_2021_detailed_results.csv")
    df = df.rename({
        "O.S.N.": "sn",
        "Total Votes": "total_votes",
        "EVM Votes": "evm_votes",
        "Postal Votes": "postal_votes",
        "% of Votes": "pct_votes",
        "Constituency Type": "constituency_type",
        "constituency": "ac_name",
        "constituency_id": "ac_no",
        "District": "district_name",
    })
    print(f"kk 2021 detailed: {len(df)} candidate rows × {df['ac_no'].n_unique()} ACs")
    return df


# ---------- Step 3: parse 2026 results from S3 ----------

def fetch_2026_results(s3, bucket: str) -> pl.DataFrame:
    """All AC candidate-totals concatenated from S3."""
    paginator = s3.get_paginator("list_objects_v2")
    keys = []
    for page in paginator.paginate(Bucket=bucket, Prefix="results/curated/year=2026/"):
        for o in page.get("Contents", []):
            if o["Key"].endswith("candidate_totals.parquet"):
                keys.append(o["Key"])
    print(f"  2026 result parquets in S3: {len(keys)}")
    dfs = []
    for k in keys:
        body = s3.get_object(Bucket=bucket, Key=k)["Body"].read()
        dfs.append(pl.read_parquet(io.BytesIO(body)))
    return pl.concat(dfs, how="diagonal_relaxed")


# ---------- Step 4: AC swing 2021 → 2026 ----------

PARTY_NORM = {
    "DRAVIDA MUNNETRA KAZHAGAM": "DMK",
    "ALL INDIA ANNA DRAVIDA MUNNETRA KAZHAGAM": "AIADMK",
    "TAMILAGA VETTRI KAZHAGAM": "TVK",
    "BHARATIYA JANATA PARTY": "BJP",
    "INDIAN NATIONAL CONGRESS": "INC",
    "PATTALI MAKKAL KATCHI": "PMK",
    "NAAM TAMILAR KATCHI": "NTK",
    "VIDUTHALAI CHIRUTHAIGAL KATCHI": "VCK",
    "AMMA MAKKAL MUNNETTRA KAZAGAM": "AMMK",
    "MARUMALARCHI DRAVIDA MUNNETRA KAZHAGAM": "MDMK",
    "DESIYA MURPOKKU DRAVIDA KAZHAGAM": "DMDK",
    "INDIAN UNION MUSLIM LEAGUE": "IUML",
    "MAKKAL NEEDHI MAIAM": "MNM",
    "INDEPENDENT": "IND",
}


def _norm_party(p: str) -> str:
    if p is None:
        return "OTHER"
    return PARTY_NORM.get(p.upper().strip(), p.upper().strip()[:20])


def compute_swing(df_2021: pl.DataFrame, df_2026: pl.DataFrame) -> pl.DataFrame:
    """Compute per-AC vote shares 2021 + 2026 + swing for each major party."""
    # AC metadata from 2021 (authoritative — has district, constituency_type)
    ac_meta = df_2021.select(["ac_no", "ac_name", "district_name", "constituency_type"]).unique().with_columns(
        pl.col("ac_no").cast(pl.Int64)
    )

    # 2021: aggregate vote shares per AC×party
    s21 = df_2021.with_columns(
        pl.col("Party").map_elements(_norm_party, return_dtype=pl.String).alias("party_norm"),
        pl.col("ac_no").cast(pl.Int64),
    )
    s21_party = s21.group_by(["ac_no", "party_norm"]).agg(pl.col("total_votes").sum().alias("votes_2021"))
    s21_total = s21.group_by("ac_no").agg(pl.col("total_votes").sum().alias("total_2021"))
    s21_pct = s21_party.join(s21_total, on="ac_no").with_columns(
        (100.0 * pl.col("votes_2021") / pl.col("total_2021")).round(2).alias("pct_2021")
    )

    # 2026
    s26 = df_2026.with_columns(
        pl.col("party").map_elements(_norm_party, return_dtype=pl.String).alias("party_norm")
    ).filter(pl.col("ac_no").is_not_null())
    s26_party = s26.group_by(["ac_no", "party_norm"]).agg(pl.col("total_votes").sum().alias("votes_2026"))
    s26_total = s26.group_by("ac_no").agg(pl.col("total_votes").sum().alias("total_2026"))
    s26_pct = s26_party.join(s26_total, on="ac_no").with_columns(
        (100.0 * pl.col("votes_2026") / pl.col("total_2026")).round(2).alias("pct_2026")
    )

    # Full join on (ac_no, party_norm) — neither has metadata so we add it later
    swing = s21_pct.join(s26_pct, on=["ac_no", "party_norm"], how="full", coalesce=True).with_columns(
        (pl.col("pct_2026").fill_null(0.0) - pl.col("pct_2021").fill_null(0.0)).round(2).alias("swing_pct")
    )
    # Attach metadata from 2021 (left join — TVK still gets ac_name)
    swing = swing.join(ac_meta, on="ac_no", how="left")
    return swing


# ---------- Step 5: join religion to ACs via district name ----------

# Census district name → AC kracekumar district name mismatches need a normaliser
def _norm_district(s: str) -> str:
    if s is None:
        return ""
    s = re.sub(r"[^A-Za-z]+", "", s.lower())
    # Handle common spelling variants
    aliases = {
        "kanniyakumari": "kanyakumari",
        "thiruvallur": "tiruvallur",
        "thiruvarur": "tiruvarur",
        "thirunelveli": "tirunelveli",
        "thiruvannamalai": "tiruvannamalai",
        "viluppuram": "villupuram",
        "tutucorin": "thoothukkudi",
        "tuticorin": "thoothukkudi",
        "thoothukudi": "thoothukkudi",
        "kallakkurichi": "kallakurichi",
        "kallakurichi": "kallakurichi",
        "sivagangai": "sivaganga",
    }
    return aliases.get(s, s)


def ac_demographics(census: pl.DataFrame, results_2021: pl.DataFrame) -> pl.DataFrame:
    # Build AC list with district from 2021 results
    ac_list = results_2021.select(["ac_no", "ac_name", "district_name", "constituency_type"]).unique()
    # Normalise district names
    ac_list = ac_list.with_columns(
        pl.col("district_name").map_elements(_norm_district, return_dtype=pl.String).alias("dist_norm")
    )
    census = census.with_columns(
        pl.col("district_name").map_elements(_norm_district, return_dtype=pl.String).alias("dist_norm")
    )
    joined = ac_list.join(census, on="dist_norm", how="left", suffix="_census")
    return joined


# ---------- Step 6: derive insights ----------

def derive_insights(swing: pl.DataFrame, demo: pl.DataFrame) -> dict:
    # Restrict to major parties + a single row per (ac, party) — pivot
    major = ["DMK", "AIADMK", "TVK", "BJP", "INC", "PMK", "NTK"]
    swing_major = swing.filter(pl.col("party_norm").is_in(major))
    # Pivot: one row per AC × {pct_2021, pct_2026, swing} for each major party
    pvt = swing_major.pivot(
        on="party_norm",
        index=["ac_no", "ac_name", "district_name", "constituency_type"],
        values="swing_pct",
        aggregate_function="first",
    )

    # Attach religion mix from demo
    demo_keep = demo.select(["ac_no", "Hindu_pct", "Muslim_pct", "Christian_pct"])
    full = pvt.join(demo_keep, on="ac_no", how="left")

    insights = {
        "summary": {
            "n_acs_2021_join_2026": pvt.shape[0],
            "n_acs_with_religion": full.filter(pl.col("Hindu_pct").is_not_null()).shape[0],
            "generated_at": dt.datetime.utcnow().isoformat() + "Z",
        }
    }

    # Median swing per party — overall TN
    insights["median_swing_pct_overall"] = {}
    for p in major:
        if p in pvt.columns:
            med = pvt[p].drop_nulls().median()
            mean = pvt[p].drop_nulls().mean()
            insights["median_swing_pct_overall"][p] = {
                "median": round(med, 2) if med is not None else None,
                "mean": round(mean, 2) if mean is not None else None,
                "n_acs": int(pvt[p].drop_nulls().len()),
            }

    def pearson(xs: list, ys: list) -> float | None:
        n = len(xs)
        if n < 3:
            return None
        mx = sum(xs) / n
        my = sum(ys) / n
        sxx = sum((x - mx) ** 2 for x in xs)
        syy = sum((y - my) ** 2 for y in ys)
        sxy = sum((xs[i] - mx) * (ys[i] - my) for i in range(n))
        if sxx == 0 or syy == 0:
            return None
        return sxy / ((sxx * syy) ** 0.5)

    # Religion correlations with major-party swings
    correlations = {}
    for religion in ("Hindu_pct", "Muslim_pct", "Christian_pct"):
        correlations[religion] = {}
        for p in major:
            if p in full.columns:
                pair = full.select([religion, p]).drop_nulls()
                if len(pair) > 5:
                    xs = pair[religion].to_list()
                    ys = pair[p].to_list()
                    r_val = pearson(xs, ys)
                    correlations[religion][p] = round(r_val, 3) if r_val is not None else None
    insights["religion_vs_swing_correlation_acwise"] = correlations

    # Reservation effect on swing
    reserved = full.filter(pl.col("constituency_type").is_in(["SC", "ST"]))
    general = full.filter(pl.col("constituency_type") == "General")
    insights["reservation_vs_swing"] = {}
    for p in major:
        if p in full.columns:
            r_med = reserved[p].drop_nulls().median() if len(reserved) else None
            g_med = general[p].drop_nulls().median() if len(general) else None
            insights["reservation_vs_swing"][p] = {
                "median_swing_reserved": round(r_med, 2) if r_med is not None else None,
                "median_swing_general": round(g_med, 2) if g_med is not None else None,
                "n_reserved": int(reserved[p].drop_nulls().len()),
                "n_general": int(general[p].drop_nulls().len()),
            }

    # Muslim-share quintile vs TVK / DMK / AIADMK swing
    if "Muslim_pct" in full.columns:
        m = full.filter(pl.col("Muslim_pct").is_not_null())
        if len(m) > 10:
            m = m.with_columns(
                pl.col("Muslim_pct").qcut(5, labels=["Q1 (lowest Muslim%)", "Q2", "Q3", "Q4", "Q5 (highest Muslim%)"]).alias("muslim_q")
            )
            agg_cols = [pl.col(p).median().round(2).alias(f"median_{p}_swing") for p in major if p in m.columns]
            agg_cols.append(pl.len().alias("n_acs"))
            mq = m.group_by("muslim_q").agg(agg_cols).sort("muslim_q")
            insights["muslim_quintile_vs_swing"] = mq.to_dicts()

    # Top swings (TVK gain, DMK loss)
    if "TVK" in full.columns:
        top_tvk = full.sort("TVK", descending=True).head(10).select(["ac_no", "ac_name", "district_name", "TVK", "DMK", "AIADMK", "Muslim_pct", "Christian_pct"]).to_dicts()
        insights["top_10_tvk_gain_acs"] = top_tvk
    if "DMK" in full.columns:
        top_dmk_drop = full.sort("DMK", descending=False).head(10).select(["ac_no", "ac_name", "district_name", "DMK", "TVK", "AIADMK", "Muslim_pct"]).to_dicts()
        insights["top_10_dmk_loss_acs"] = top_dmk_drop

    return insights


# ---------- Main ----------

def main() -> int:
    s3 = s3_client()
    bucket = os.environ["S3_BUCKET"]

    print("[1/6] parsing Census 2011 religion at district level ...")
    census_df = parse_census_religion()
    put_parquet(s3, bucket, "demographics/curated/district_religion.parquet", census_df)

    print("[2/6] parsing kracekumar 2021 detailed results ...")
    df_2021 = parse_kk_2021()
    # Persist raw 2021
    put_parquet(s3, bucket, "historical/curated/year=2021/kracekumar_detailed.parquet", df_2021)

    print("[3/6] reading 2026 results from S3 ...")
    df_2026 = fetch_2026_results(s3, bucket)
    print(f"  2026 candidates: {len(df_2026)}, unique ACs: {df_2026['ac_no'].n_unique()}")

    print("[4/6] computing AC swing 2021 → 2026 ...")
    swing = compute_swing(df_2021, df_2026)
    put_parquet(s3, bucket, "insights/curated/swing_2021_to_2026.parquet", swing)

    print("[5/6] building AC × demographics join ...")
    demo = ac_demographics(census_df, df_2021)
    put_parquet(s3, bucket, "demographics/curated/ac_demographics.parquet", demo)

    print("[6/6] deriving insights ...")
    insights = derive_insights(swing, demo)

    json_path = INSIGHTS / "path_a_summary.json"
    json_path.write_text(json.dumps(insights, indent=2, default=str))
    print(f"  wrote {json_path}")

    # Build a readable markdown
    md = ["# Path A — TN 2026 Assembly Election AC-Level Analyser", ""]
    md.append(f"_Generated {insights['summary']['generated_at']}_")
    md.append("")
    md.append(f"**Scope:** {insights['summary']['n_acs_2021_join_2026']} ACs with 2021↔2026 join, "
              f"{insights['summary']['n_acs_with_religion']} with religion mix attached.")
    md.append("")
    md.append("## Median swing 2021 → 2026 (% points)")
    md.append("")
    md.append("| Party | Median swing | Mean swing | # ACs |")
    md.append("|---|---|---|---|")
    for p, v in insights["median_swing_pct_overall"].items():
        md.append(f"| {p} | {v['median']} | {v['mean']} | {v['n_acs']} |")
    md.append("")
    md.append("## Religion % vs party swing — booth-AC Pearson r")
    md.append("")
    for rel, party_corrs in insights["religion_vs_swing_correlation_acwise"].items():
        md.append(f"### {rel}")
        md.append("")
        md.append("| Party | r (correlation with swing) |")
        md.append("|---|---|")
        for p, r_val in party_corrs.items():
            md.append(f"| {p} | {r_val} |")
        md.append("")
    md.append("## Reservation status vs swing")
    md.append("")
    md.append("| Party | median swing (Reserved SC/ST) | median swing (General) | n_reserved | n_general |")
    md.append("|---|---|---|---|---|")
    for p, v in insights["reservation_vs_swing"].items():
        md.append(f"| {p} | {v['median_swing_reserved']} | {v['median_swing_general']} | {v['n_reserved']} | {v['n_general']} |")
    md.append("")
    if insights.get("muslim_quintile_vs_swing"):
        md.append("## Muslim-share quintile vs median swing")
        md.append("")
        cols = ["muslim_q", "n_acs"] + [f"median_{p}_swing" for p in ("DMK", "AIADMK", "TVK", "BJP", "PMK", "NTK", "INC")]
        cols = [c for c in cols if c in insights["muslim_quintile_vs_swing"][0]]
        md.append("| " + " | ".join(cols) + " |")
        md.append("|" + "|".join(["---"] * len(cols)) + "|")
        for row in insights["muslim_quintile_vs_swing"]:
            md.append("| " + " | ".join(str(row.get(c, "")) for c in cols) + " |")
        md.append("")
    md.append("## Top 10 ACs where TVK gained the most")
    md.append("")
    if insights.get("top_10_tvk_gain_acs"):
        md.append("| ac_no | name | district | TVK swing | DMK swing | AIADMK swing | Muslim% | Christian% |")
        md.append("|---|---|---|---|---|---|---|---|")
        for r in insights["top_10_tvk_gain_acs"]:
            md.append(f"| {r['ac_no']} | {r['ac_name']} | {r['district_name']} | {r.get('TVK','')} | {r.get('DMK','')} | {r.get('AIADMK','')} | {r.get('Muslim_pct','')} | {r.get('Christian_pct','')} |")
        md.append("")
    md.append("## Top 10 ACs where DMK dropped the most")
    md.append("")
    if insights.get("top_10_dmk_loss_acs"):
        md.append("| ac_no | name | district | DMK swing | TVK swing | AIADMK swing | Muslim% |")
        md.append("|---|---|---|---|---|---|---|")
        for r in insights["top_10_dmk_loss_acs"]:
            md.append(f"| {r['ac_no']} | {r['ac_name']} | {r['district_name']} | {r.get('DMK','')} | {r.get('TVK','')} | {r.get('AIADMK','')} | {r.get('Muslim_pct','')} |")
        md.append("")

    md_path = INSIGHTS / "path_a_summary.md"
    md_path.write_text("\n".join(md))
    print(f"  wrote {md_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
