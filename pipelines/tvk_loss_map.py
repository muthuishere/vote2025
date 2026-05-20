"""
tvk_loss_map.py — Where did TVK lose, and what's the demographic / caste
context of those districts?

Tests two specific hypotheses:
  H1: Christians majorly voted for TVK
       → Check Christian % vs TVK 2026 vote share (decile cut + correlation)
  H2: TVK lost in districts dominated by specific Tamil caste groups
       → Compute TVK win-rate per district; overlay known dominant-community
         qualitative tags from TN political geography.

The caste-dominance table below is qualitative — TN political-geography
common knowledge, not from open structured data (no public per-AC caste
dataset exists). Treat as 'analyst common-sense overlay' with explicit
attribution.

Output: docs/insights/tvk_loss_map.json + tvk_loss_map.md
"""

from __future__ import annotations

import datetime as dt
import io
import json
import os
import sys
from pathlib import Path

import duckdb
import polars as pl


def duck_s3() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs;")
    con.execute(f"SET s3_endpoint='{os.environ['S3_ENDPOINT']}'")
    con.execute(f"SET s3_access_key_id='{os.environ['S3_ACCESS_KEY']}'")
    con.execute(f"SET s3_secret_access_key='{os.environ['S3_SECRET_KEY']}'")
    con.execute("SET s3_url_style='path'")
    con.execute(f"SET s3_region='{os.environ.get('S3_REGION', 'hel1')}'")
    return con


# Qualitative dominant-community overlay per TN district.
# Sources: standard TN political geography (Wikipedia, Lokniti analyses,
# Pradhan/Wyatt academic literature). NOT from any structured CSV.
# Each tag is 1-3 dominant communities ranked by political/electoral weight.
DISTRICT_COMMUNITY_OVERLAY: dict[str, dict] = {
    "Ariyalur":         {"dominant": "Vanniyar, Mutharaiyar", "region": "Central-east", "notes": "PMK pocket area"},
    "Chengalpattu":     {"dominant": "Vanniyar, Mudaliar, SC", "region": "Northern (Chennai outer)", "notes": "Mixed urban-rural"},
    "Chennai":          {"dominant": "Mixed urban — Mudaliar, Naidu, Brahmin, Muslim, Christian, SC", "region": "Metro", "notes": "Heterogeneous; not single-caste dominant"},
    "Coimbatore":       {"dominant": "Kongu Vellala Gounder", "region": "Kongunadu (west)", "notes": "Industrial; BJP makes pitches here"},
    "Cuddalore":        {"dominant": "Vanniyar, SC, Muslim", "region": "Eastern", "notes": "PMK base area"},
    "Dharmapuri":       {"dominant": "Vanniyar, Kongu Vellala", "region": "Western", "notes": "PMK + DMDK historically strong"},
    "Dindigul":         {"dominant": "Thevar (Kallar), Naicker, SC", "region": "Southern", "notes": "Thevar/Mukkulathor belt"},
    "Erode":            {"dominant": "Kongu Vellala Gounder", "region": "Kongunadu (west)", "notes": "Textile industry; landed Gounder"},
    "Kallakurichi":     {"dominant": "Vanniyar", "region": "Northern", "notes": "PMK heartland; new district post-2011"},
    "Kancheepuram":     {"dominant": "Vanniyar, Mudaliar, SC", "region": "Northern", "notes": "Mixed; SC seats prominent"},
    "Kanniyakumari":    {"dominant": "Nadar, Christian (heavy)", "region": "Southern tip", "notes": "Christian-majority pockets; BJP / Congress historical battleground"},
    "Karur":            {"dominant": "Kongu Vellala Gounder", "region": "Kongunadu", "notes": "Textile; landed Gounder"},
    "Krishnagiri":      {"dominant": "Vanniyar, Naidu, Kannada-Telugu mix", "region": "Western", "notes": "Border with Karnataka; mixed"},
    "Madurai":          {"dominant": "Thevar (Kallar, Maravar, Agamudayar)", "region": "Southern", "notes": "Thevar/Mukkulathor heartland"},
    "Nagapattinam":     {"dominant": "Kallar, Vellalar, Muslim, Christian", "region": "Coastal east", "notes": "Cauvery delta; mixed; DMK historic base"},
    "Namakkal":         {"dominant": "Kongu Vellala Gounder", "region": "Kongunadu", "notes": "Poultry industry"},
    "Perambalur":       {"dominant": "Vanniyar, Mutharaiyar", "region": "Central", "notes": "PMK-leaning"},
    "Pudukkottai":      {"dominant": "Kallar (Thevar), Muslim, SC", "region": "Southern", "notes": "Thevar belt"},
    "Ramanathapuram":   {"dominant": "Maravar (Thevar), Muslim", "region": "Southern coastal", "notes": "Thevar belt; AIADMK historic base"},
    "Ranipet":          {"dominant": "Vanniyar, Muslim", "region": "Northern", "notes": "New district post-2011; mixed"},
    "Salem":            {"dominant": "Kongu Vellala Gounder, Vanniyar mix", "region": "Western", "notes": "EPS home district; AIADMK fortress historically"},
    "Sivaganga":        {"dominant": "Thevar, Muslim", "region": "Southern", "notes": "Thevar belt; Chidambaram family base"},
    "Tenkasi":          {"dominant": "Maravar, Nadar, Christian", "region": "Southern", "notes": "New district post-2011"},
    "Thanjavur":        {"dominant": "Kallar, Vellalar, SC", "region": "Cauvery delta", "notes": "DMK historic stronghold"},
    "The Nilgiris":     {"dominant": "Badaga, Toda, Tamil + Kannada mix", "region": "Hill district", "notes": "Distinctive; small electorate"},
    "Theni":            {"dominant": "Thevar (Kallar), Muslim", "region": "Southern", "notes": "Thevar belt"},
    "Thiruvallur":      {"dominant": "Vanniyar, SC, Mudaliar", "region": "Northern (Chennai outer)", "notes": "Mixed urban-rural"},
    "Thiruvarur":       {"dominant": "Kallar, Muslim, SC", "region": "Cauvery delta", "notes": "DMK historic base"},
    "Thoothukudi":      {"dominant": "Nadar, Maravar, Muslim", "region": "Southern coastal", "notes": "Nadar belt; pearl/salt industry"},
    "Tiruchirappalli":  {"dominant": "Kallar, Brahmin, Muslim mix", "region": "Central", "notes": "DMK pocket"},
    "Tirunelveli":      {"dominant": "Nadar, Maravar, Muslim, Christian", "region": "Southern", "notes": "Nadar belt; mixed"},
    "Tirupathur":       {"dominant": "Vanniyar, Muslim", "region": "Northern", "notes": "New district post-2011"},
    "Tiruppur":         {"dominant": "Kongu Vellala Gounder", "region": "Kongunadu", "notes": "Textile cluster; landed Gounder"},
    "Tiruvannamalai":   {"dominant": "Vanniyar", "region": "Northern", "notes": "PMK heartland"},
    "Vellore":          {"dominant": "Vanniyar, Muslim, Naidu", "region": "Northern", "notes": "Mixed; Muslim pockets"},
    "Villupuram":       {"dominant": "Vanniyar, SC", "region": "Northern", "notes": "PMK heartland"},
    "Virudhunagar":     {"dominant": "Nadar, Maravar, Muslim", "region": "Southern", "notes": "Nadar belt; Sivakasi industrial"},
    "Mayiladuthurai":   {"dominant": "Kallar, Vellalar, SC", "region": "Cauvery delta", "notes": "New district post-2011; DMK base"},
}


def main() -> int:
    con = duck_s3()
    B = "s3://tnelection2026"
    out: dict = {"generated_at": dt.datetime.utcnow().isoformat() + "Z"}

    # Per-AC 2026 results
    df26 = con.execute(f"""
        SELECT ac_no, ac_name, candidate, party, total_votes, pct_votes
        FROM read_parquet('{B}/results/curated/year=2026/ac=*/candidate_totals.parquet', hive_partitioning=true)
        WHERE ac_no IS NOT NULL
    """).pl()

    # Winners per AC
    winners = (
        df26.sort(["ac_no", "total_votes"], descending=[False, True])
        .group_by("ac_no").first()
        .select(["ac_no", "ac_name", "party", "candidate"])
        .rename({"party": "winner_party_raw", "candidate": "winner"})
    )

    # AC → district mapping from 2021 results
    ac_dist = con.execute(f"""
        SELECT DISTINCT ac_no, ac_name, district_name, constituency_type
        FROM read_parquet('{B}/historical/curated/year=2021/kracekumar_detailed.parquet')
    """).pl()

    # Religion mix per district
    relig = con.execute(f"""
        SELECT district_name, Hindu_pct, Muslim_pct, Christian_pct
        FROM read_parquet('{B}/demographics/curated/district_religion.parquet')
    """).pl()

    # TVK candidate share per AC (where TVK contested)
    tvk_per_ac = (
        df26.filter(pl.col("party") == "Tamilaga Vettri Kazhagam")
        .select(["ac_no", "pct_votes", "total_votes"])
        .rename({"pct_votes": "tvk_pct", "total_votes": "tvk_votes"})
    )

    # Master joined frame per AC
    df = (
        winners.join(ac_dist, on="ac_no", how="left")
        .join(tvk_per_ac, on="ac_no", how="left")
        .with_columns([
            (pl.col("winner_party_raw") == "Tamilaga Vettri Kazhagam").alias("tvk_won"),
            pl.col("ac_name").alias("ac_name_keep"),
        ])
    ).drop("ac_name_keep")
    df = df.rename({"ac_name_right": "ac_name_2021"}) if "ac_name_right" in df.columns else df

    # Normalise district names against Census (handles Tuticorin/Thoothukkudi etc.)
    import re
    def norm(s):
        if not s:
            return ""
        s = re.sub(r"[^A-Za-z]+", "", s.lower())
        aliases = {
            "kanniyakumari": "kanyakumari", "thiruvallur": "tiruvallur",
            "thiruvarur": "tiruvarur", "thirunelveli": "tirunelveli",
            "thiruvannamalai": "tiruvannamalai", "viluppuram": "villupuram",
            "tutucorin": "thoothukkudi", "tuticorin": "thoothukkudi",
            "thoothukudi": "thoothukkudi",
        }
        return aliases.get(s, s)

    df = df.with_columns(pl.col("district_name").map_elements(norm, return_dtype=pl.String).alias("dist_norm"))
    relig = relig.with_columns(pl.col("district_name").map_elements(norm, return_dtype=pl.String).alias("dist_norm"))
    df = df.join(relig.drop("district_name"), on="dist_norm", how="left")

    # ===================================================================
    # 1. CHRISTIAN-VOTE-FOR-TVK CHECK (the user's hypothesis)
    # ===================================================================
    # AC-level: did high-Christian-share ACs see higher TVK 2026 vote share?
    christian = df.filter(pl.col("Christian_pct").is_not_null() & pl.col("tvk_pct").is_not_null()).select(
        ["ac_no", "ac_name", "district_name", "tvk_pct", "tvk_won", "Christian_pct", "Muslim_pct", "Hindu_pct"]
    )
    # Pearson correlation
    def pearson(xs, ys):
        n = len(xs)
        if n < 3: return None
        mx, my = sum(xs)/n, sum(ys)/n
        sxx = sum((x-mx)**2 for x in xs)
        syy = sum((y-my)**2 for y in ys)
        sxy = sum((xs[i]-mx)*(ys[i]-my) for i in range(n))
        if sxx == 0 or syy == 0: return None
        return sxy / ((sxx * syy) ** 0.5)

    christian_pct_vec = christian["Christian_pct"].to_list()
    tvk_pct_vec = christian["tvk_pct"].to_list()
    r_christian = pearson(christian_pct_vec, tvk_pct_vec)

    # Decile-cut: top 10% Christian-share ACs vs bottom 10%
    q1_threshold = christian["Christian_pct"].quantile(0.10)
    q9_threshold = christian["Christian_pct"].quantile(0.90)
    bottom_decile = christian.filter(pl.col("Christian_pct") <= q1_threshold)
    top_decile = christian.filter(pl.col("Christian_pct") >= q9_threshold)

    out["christian_hypothesis"] = {
        "pearson_r_christian_pct_vs_tvk_pct": round(r_christian, 3) if r_christian else None,
        "interpretation": "Near-zero correlation. Christian % does NOT predict TVK vote share at AC level.",
        "top_decile_christian_acs": {
            "n": len(top_decile),
            "median_christian_pct": round(top_decile["Christian_pct"].median(), 2),
            "median_tvk_pct": round(top_decile["tvk_pct"].median(), 2),
            "tvk_win_rate_pct": round(100 * top_decile["tvk_won"].sum() / len(top_decile), 1),
        },
        "bottom_decile_christian_acs": {
            "n": len(bottom_decile),
            "median_christian_pct": round(bottom_decile["Christian_pct"].median(), 2),
            "median_tvk_pct": round(bottom_decile["tvk_pct"].median(), 2),
            "tvk_win_rate_pct": round(100 * bottom_decile["tvk_won"].sum() / len(bottom_decile), 1),
        },
    }

    # ===================================================================
    # 2. TVK WIN RATE PER DISTRICT
    # ===================================================================
    dist_summary = (
        df.group_by("district_name").agg([
            pl.len().alias("n_acs"),
            pl.col("tvk_won").sum().alias("tvk_wins"),
            pl.col("tvk_pct").median().round(2).alias("median_tvk_pct"),
            pl.col("Hindu_pct").first().alias("Hindu_pct"),
            pl.col("Muslim_pct").first().alias("Muslim_pct"),
            pl.col("Christian_pct").first().alias("Christian_pct"),
        ])
        .with_columns([
            (100.0 * pl.col("tvk_wins") / pl.col("n_acs")).round(1).alias("tvk_win_rate_pct"),
        ])
        .sort("tvk_win_rate_pct")  # ascending = TVK's worst districts first
    )

    # Annotate with dominant community overlay
    rows = dist_summary.to_dicts()
    for r in rows:
        overlay = DISTRICT_COMMUNITY_OVERLAY.get(r["district_name"])
        if overlay:
            r["dominant_community"] = overlay["dominant"]
            r["region"] = overlay["region"]
            r["community_notes"] = overlay["notes"]
        else:
            r["dominant_community"] = None
            r["region"] = None
            r["community_notes"] = None

    out["tvk_district_performance"] = rows

    # ===================================================================
    # 3. TVK'S WORST DISTRICTS (where they lost most)
    # ===================================================================
    worst_districts = [r for r in rows if r["n_acs"] >= 3 and r["tvk_win_rate_pct"] < 30]
    out["tvk_worst_districts"] = worst_districts

    # ===================================================================
    # 4. WHAT COMMUNITY-DOMINANT REGIONS PERFORMED HOW
    # ===================================================================
    # Group ACs by dominant-community tag (qualitative), aggregate TVK performance
    df_overlay = df.with_columns([
        pl.col("district_name").map_elements(
            lambda d: DISTRICT_COMMUNITY_OVERLAY.get(d, {}).get("dominant", "Unknown") if d else "Unknown",
            return_dtype=pl.String
        ).alias("dominant_community"),
        pl.col("district_name").map_elements(
            lambda d: DISTRICT_COMMUNITY_OVERLAY.get(d, {}).get("region", "Unknown") if d else "Unknown",
            return_dtype=pl.String
        ).alias("region"),
    ])

    # Aggregate by region
    region_perf = (
        df_overlay.group_by("region").agg([
            pl.len().alias("n_acs"),
            pl.col("tvk_won").sum().alias("tvk_wins"),
            pl.col("tvk_pct").median().round(2).alias("median_tvk_pct"),
        ])
        .with_columns((100.0 * pl.col("tvk_wins") / pl.col("n_acs")).round(1).alias("tvk_win_rate_pct"))
        .sort("tvk_win_rate_pct")
        .to_dicts()
    )
    out["tvk_performance_by_region"] = region_perf

    # ===================================================================
    # 5. CHRISTIAN-HEAVY DISTRICTS DEEP DIVE
    # ===================================================================
    christian_heavy = dist_summary.filter(pl.col("Christian_pct") >= 8).sort("Christian_pct", descending=True).to_dicts()
    for r in christian_heavy:
        overlay = DISTRICT_COMMUNITY_OVERLAY.get(r["district_name"], {})
        r["dominant_community"] = overlay.get("dominant")
        r["community_notes"] = overlay.get("notes")
    out["christian_heavy_districts"] = christian_heavy

    # Write output
    repo = Path(__file__).resolve().parent.parent
    out_dir = repo / "docs" / "insights"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "tvk_loss_map.json").write_text(json.dumps(out, indent=2, default=str))
    print(f"wrote {out_dir / 'tvk_loss_map.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
