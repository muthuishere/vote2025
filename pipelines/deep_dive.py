"""
deep_dive.py — Beyond the headline numbers, what does our data actually show?

Every metric here is computed from parquets already in S3. No new sources.
Goal: find the patterns news commentary doesn't surface.

Outputs:
  docs/insights/deep_dive.json
  docs/insights/deep_dive.md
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


# Party-norm short list — used to bucket the long tail
PARTY_NORM_2026: dict[str, str] = {
    "Dravida Munnetra Kazhagam": "DMK",
    "All India Anna Dravida Munnetra Kazhagam": "AIADMK",
    "Tamilaga Vettri Kazhagam": "TVK",
    "Bharatiya Janata Party": "BJP",
    "Indian National Congress": "INC",
    "Pattali Makkal Katchi": "PMK",
    "Naam Tamilar Katchi": "NTK",
    "Viduthalai Chiruthaigal Katchi": "VCK",
    "Communist Party of India  (Marxist)": "CPI(M)",
    "Communist Party of India": "CPI",
    "Indian Union Muslim League": "IUML",
    "Amma Makkal Munnettra Kazagam": "AMMK",
    "Desiya Murpokku Dravida Kazhagam": "DMDK",
    "Marumalarchi Dravida Munnetra Kazhagam": "MDMK",
    "Makkal Needhi Maiam": "MNM",
}

PARTY_NORM_2021: dict[str, str] = {
    "Dravida Munnetra Kazhagam": "DMK",
    "All India Anna Dravida Munnetra Kazhagam": "AIADMK",
    "Bharatiya Janata Party": "BJP",
    "Indian National Congress": "INC",
    "Pattali Makkal Katchi": "PMK",
    "Naam Tamilar Katchi": "NTK",
    "Viduthalai Chiruthaigal Katchi": "VCK",
    "Communist Party of India  (Marxist)": "CPI(M)",
    "Communist Party of India": "CPI",
    "Indian Union Muslim League": "IUML",
    "Amma Makkal Munnettra Kazagam": "AMMK",
    "Desiya Murpokku Dravida Kazhagam": "DMDK",
    "Marumalarchi Dravida Munnetra Kazhagam": "MDMK",
    "Makkal Needhi Maiam": "MNM",
}


def main() -> int:
    con = duck_s3()
    B = "s3://tnelection2026"
    out: dict = {"generated_at": dt.datetime.utcnow().isoformat() + "Z"}

    # --- Load 2026 candidate_totals once ---
    df26 = con.execute(f"""
        SELECT ac_no, ac_name, candidate, party, evm_votes, postal_votes, total_votes, pct_votes
        FROM read_parquet('{B}/results/curated/year=2026/ac=*/candidate_totals.parquet', hive_partitioning=true)
        WHERE ac_no IS NOT NULL
    """).pl()
    df21 = con.execute(f"""
        SELECT ac_no, ac_name, Candidate AS candidate, Party AS party,
               evm_votes, postal_votes, total_votes, pct_votes, district_name, constituency_type
        FROM read_parquet('{B}/historical/curated/year=2021/kracekumar_detailed.parquet')
    """).pl()

    # ============================================================
    # 1. VOTE-SHARE-TO-SEATS CONVERSION
    # ============================================================
    # For each major 2026 party: how many ACs did they contest,
    # how many did they win, what was the median share when they
    # WON, vs when they LOST.
    df26 = df26.with_columns(
        pl.col("party").replace_strict(PARTY_NORM_2026, default=pl.col("party")).alias("party_norm")
    )
    winners = df26.sort(["ac_no", "total_votes"], descending=[False, True]).group_by("ac_no").first()
    winners_set = winners.select(["ac_no", "party_norm", "candidate"]).rename({"party_norm": "winner_party", "candidate": "winner"})

    df26j = df26.join(winners_set, on="ac_no")
    df26j = df26j.with_columns((pl.col("party_norm") == pl.col("winner_party")).alias("is_winner"))

    conversion = []
    for p in ["TVK", "DMK", "AIADMK", "BJP", "INC", "PMK", "NTK", "VCK", "CPI(M)", "CPI", "IUML"]:
        rows = df26j.filter(pl.col("party_norm") == p)
        n_contested = rows["ac_no"].n_unique()
        if n_contested == 0:
            continue
        winning_rows = rows.filter(pl.col("is_winner"))
        losing_rows = rows.filter(~pl.col("is_winner"))
        conversion.append({
            "party": p,
            "n_contested": n_contested,
            "n_won": len(winning_rows),
            "win_rate_pct": round(100 * len(winning_rows) / n_contested, 1),
            "median_pct_when_won": round(winning_rows["pct_votes"].median(), 2) if len(winning_rows) else None,
            "median_pct_when_lost": round(losing_rows["pct_votes"].median(), 2) if len(losing_rows) else None,
            "min_pct_when_won": round(winning_rows["pct_votes"].min(), 2) if len(winning_rows) else None,
            "max_pct_when_lost": round(losing_rows["pct_votes"].max(), 2) if len(losing_rows) else None,
        })
    out["vote_to_seat_conversion"] = conversion

    # ============================================================
    # 2. MARGIN DISTRIBUTION — how many cliffhangers?
    # ============================================================
    top2 = df26.sort(["ac_no", "total_votes"], descending=[False, True]).group_by("ac_no").agg(
        pl.col("total_votes").head(2).alias("top2_votes"),
        pl.col("party_norm").head(2).alias("top2_parties"),
        pl.col("candidate").head(2).alias("top2_candidates"),
    ).with_columns([
        pl.col("top2_votes").list.get(0).alias("v1"),
        pl.col("top2_votes").list.get(1).alias("v2"),
        pl.col("top2_parties").list.get(0).alias("p1"),
        pl.col("top2_parties").list.get(1).alias("p2"),
        pl.col("top2_candidates").list.get(0).alias("c1"),
        pl.col("top2_candidates").list.get(1).alias("c2"),
    ]).with_columns([
        (pl.col("v1") - pl.col("v2")).alias("margin"),
    ])

    margin_buckets = [
        ("under 500", 500),
        ("500-1k", 1_000),
        ("1k-2k", 2_000),
        ("2k-5k", 5_000),
        ("5k-10k", 10_000),
        ("10k-25k", 25_000),
        ("25k-50k", 50_000),
        ("50k+", float("inf")),
    ]
    bucket_counts = []
    prev = 0
    for label, hi in margin_buckets:
        n = len(top2.filter((pl.col("margin") >= prev) & (pl.col("margin") < hi)))
        bucket_counts.append({"bucket": label, "n_acs": n})
        prev = hi
    out["margin_distribution"] = bucket_counts

    # Closest 15 races
    out["closest_15_races_2026"] = top2.sort("margin").head(15).select([
        "ac_no", "p1", "c1", "v1", "p2", "c2", "v2", "margin"
    ]).rename({"p1": "winner_party", "c1": "winner", "v1": "winner_votes",
               "p2": "runnerup_party", "c2": "runnerup", "v2": "runnerup_votes"}).to_dicts()

    # Median margin by winning party
    margin_by_party = top2.group_by("p1").agg([
        pl.col("margin").median().round(0).alias("median_margin"),
        pl.col("margin").min().alias("min_margin"),
        pl.col("margin").max().alias("max_margin"),
        pl.len().alias("n_won"),
    ]).sort("n_won", descending=True)
    out["margin_by_winning_party"] = margin_by_party.head(12).to_dicts()

    # ============================================================
    # 3. TVK CEILING — when did TVK fail?
    # ============================================================
    tvk_rows = df26j.filter(pl.col("party_norm") == "TVK")
    tvk_winning = tvk_rows.filter(pl.col("is_winner"))
    tvk_losing = tvk_rows.filter(~pl.col("is_winner"))
    out["tvk_performance_distribution"] = {
        "n_contested": len(tvk_rows),
        "n_won": len(tvk_winning),
        "win_rate_pct": round(100 * len(tvk_winning) / len(tvk_rows), 1) if len(tvk_rows) else 0,
        "median_pct_winning_seats": round(tvk_winning["pct_votes"].median(), 2) if len(tvk_winning) else None,
        "median_pct_losing_seats": round(tvk_losing["pct_votes"].median(), 2) if len(tvk_losing) else None,
        "min_pct_winning": round(tvk_winning["pct_votes"].min(), 2) if len(tvk_winning) else None,
    }

    # Top 10 ACs TVK lost worst (lowest TVK %)
    out["tvk_worst_15_acs"] = tvk_losing.sort("pct_votes").head(15).select(
        ["ac_no", "ac_name", "candidate", "pct_votes", "total_votes", "winner_party", "winner"]
    ).to_dicts()

    # ============================================================
    # 4. POSTAL vs EVM divergence per party
    # ============================================================
    # For each party in 2026: aggregate postal vs EVM totals statewide,
    # compute postal-share-of-vote vs EVM-share-of-vote.
    pe = df26.group_by("party_norm").agg([
        pl.col("evm_votes").sum().alias("evm_total"),
        pl.col("postal_votes").sum().alias("postal_total"),
    ])
    total_evm = pe["evm_total"].sum()
    total_postal = pe["postal_total"].sum()
    pe = pe.with_columns([
        (100.0 * pl.col("evm_total") / total_evm).round(2).alias("pct_of_evm"),
        (100.0 * pl.col("postal_total") / total_postal).round(2).alias("pct_of_postal"),
    ]).with_columns([
        (pl.col("pct_of_postal") - pl.col("pct_of_evm")).round(2).alias("postal_minus_evm")
    ]).sort("evm_total", descending=True).head(12)
    out["postal_vs_evm_swing"] = pe.to_dicts()
    out["statewide_postal_vs_evm"] = {
        "total_evm_votes": int(total_evm),
        "total_postal_votes": int(total_postal),
        "postal_share_of_all": round(100.0 * total_postal / (total_evm + total_postal), 2),
    }

    # ============================================================
    # 5. THIRD-FRONT COLLAPSE — where did MNM / AMMK / DMDK voters go?
    # ============================================================
    df21 = df21.with_columns(
        pl.col("party").replace_strict(PARTY_NORM_2021, default=pl.col("party")).alias("party_norm")
    )
    # For each AC: 2021 MNM% + 2021 AMMK% + 2021 DMDK% → 2026 TVK%
    third_front = df21.filter(pl.col("party_norm").is_in(["MNM", "AMMK", "DMDK"])).group_by("ac_no").agg(
        pl.col("pct_votes").sum().alias("third_front_2021_pct")
    )
    tvk_2026 = df26.filter(pl.col("party_norm") == "TVK").select(["ac_no", "pct_votes"]).rename({"pct_votes": "tvk_2026_pct"})
    third_to_tvk = third_front.join(tvk_2026, on="ac_no", how="inner").filter(pl.col("third_front_2021_pct") > 1)
    # Pearson r between 2021 third-front % and 2026 TVK %
    if len(third_to_tvk) > 5:
        xs = third_to_tvk["third_front_2021_pct"].to_list()
        ys = third_to_tvk["tvk_2026_pct"].to_list()
        n = len(xs)
        mx = sum(xs) / n
        my = sum(ys) / n
        sxx = sum((x - mx) ** 2 for x in xs)
        syy = sum((y - my) ** 2 for y in ys)
        sxy = sum((xs[i] - mx) * (ys[i] - my) for i in range(n))
        corr = round(sxy / ((sxx * syy) ** 0.5), 3) if sxx and syy else None
    else:
        corr = None
    out["third_front_to_tvk"] = {
        "n_acs": len(third_to_tvk),
        "median_third_front_2021_pct": round(third_to_tvk["third_front_2021_pct"].median(), 2) if len(third_to_tvk) else None,
        "median_tvk_2026_pct": round(third_to_tvk["tvk_2026_pct"].median(), 2) if len(third_to_tvk) else None,
        "pearson_r_third_front_2021_vs_tvk_2026": corr,
    }

    # ============================================================
    # 6. ROUND-WISE DRAMA — ACs where lead changed in last 3 rounds
    # ============================================================
    rounds = con.execute(f"""
        SELECT ac_no, ac_name, round_no, candidate, party, total
        FROM read_parquet('{B}/results/curated/year=2026/ac=*/round_votes.parquet', hive_partitioning=true)
        WHERE ac_no IS NOT NULL
    """).pl()
    # Per AC, find the leader at each round
    leader_per_round = rounds.sort(["ac_no", "round_no", "total"], descending=[False, False, True]).group_by(["ac_no", "round_no"]).agg(
        pl.col("candidate").first().alias("leader"),
        pl.col("party").first().alias("leader_party"),
    )
    # Count lead changes per AC
    lead_changes_per_ac = (
        leader_per_round.sort(["ac_no", "round_no"])
        .with_columns(pl.col("leader").shift(1).over("ac_no").alias("prev_leader"))
        .with_columns((pl.col("leader") != pl.col("prev_leader")).alias("change"))
        .filter(pl.col("prev_leader").is_not_null())
        .group_by("ac_no").agg(pl.col("change").sum().alias("lead_changes"))
    )
    drama_dist = lead_changes_per_ac.group_by("lead_changes").agg(pl.len().alias("n_acs")).sort("lead_changes")
    out["round_lead_changes_distribution"] = drama_dist.to_dicts()
    # Top 10 most-volatile ACs (most lead changes)
    most_volatile = lead_changes_per_ac.sort("lead_changes", descending=True).head(10)
    out["most_volatile_acs_by_lead_changes"] = most_volatile.to_dicts()

    # ============================================================
    # 7. NOTA + Independent share
    # ============================================================
    nota = df26.filter(pl.col("party") == "None of the Above").group_by("ac_no").agg(
        pl.col("pct_votes").sum().alias("nota_pct")
    )
    ind = df26.filter(pl.col("party") == "Independent").group_by("ac_no").agg(
        pl.col("pct_votes").sum().alias("ind_pct_total")
    )
    out["nota_summary"] = {
        "median_nota_pct": round(nota["nota_pct"].median(), 2) if len(nota) else None,
        "max_nota_pct": round(nota["nota_pct"].max(), 2) if len(nota) else None,
        "top_5_nota_acs": nota.sort("nota_pct", descending=True).head(5).to_dicts(),
    }
    out["ind_summary"] = {
        "median_ind_pct_total": round(ind["ind_pct_total"].median(), 2) if len(ind) else None,
        "max_ind_pct_total": round(ind["ind_pct_total"].max(), 2) if len(ind) else None,
        "top_5_ind_acs": ind.sort("ind_pct_total", descending=True).head(5).to_dicts(),
    }

    # ============================================================
    # 8. WHERE DMK HELD vs LOST
    # ============================================================
    dmk_2026 = df26.filter(pl.col("party_norm") == "DMK").select(["ac_no", "pct_votes"]).rename({"pct_votes": "dmk_2026"})
    dmk_2021 = df21.filter(pl.col("party_norm") == "DMK").select(["ac_no", "pct_votes"]).rename({"pct_votes": "dmk_2021"})
    dmk_winners = winners.filter(pl.col("party_norm") == "DMK").select("ac_no").with_columns(pl.lit(True).alias("dmk_won_2026"))
    dmk_combo = dmk_2026.join(dmk_2021, on="ac_no", how="inner").join(dmk_winners, on="ac_no", how="left").with_columns(
        pl.col("dmk_won_2026").fill_null(False)
    ).with_columns((pl.col("dmk_2026") - pl.col("dmk_2021")).alias("dmk_true_swing"))
    dmk_held = dmk_combo.filter(pl.col("dmk_won_2026"))
    dmk_lost = dmk_combo.filter(~pl.col("dmk_won_2026"))
    out["dmk_held_vs_lost"] = {
        "n_held": len(dmk_held),
        "n_lost": len(dmk_lost),
        "median_2021_pct_in_held_seats": round(dmk_held["dmk_2021"].median(), 2) if len(dmk_held) else None,
        "median_2021_pct_in_lost_seats": round(dmk_lost["dmk_2021"].median(), 2) if len(dmk_lost) else None,
        "median_2026_pct_in_held_seats": round(dmk_held["dmk_2026"].median(), 2) if len(dmk_held) else None,
        "median_2026_pct_in_lost_seats": round(dmk_lost["dmk_2026"].median(), 2) if len(dmk_lost) else None,
        "median_swing_in_held_seats": round(dmk_held["dmk_true_swing"].median(), 2) if len(dmk_held) else None,
        "median_swing_in_lost_seats": round(dmk_lost["dmk_true_swing"].median(), 2) if len(dmk_lost) else None,
    }

    # ============================================================
    # 9. KOLATHUR — round-by-round Stalin v Babu
    # ============================================================
    kol = rounds.filter(pl.col("ac_no") == 13)
    # Get leader at each round + Stalin's running gap
    kol_pivoted = kol.pivot(on="candidate", index="round_no", values="total", aggregate_function="first")
    babu_col = next((c for c in kol_pivoted.columns if "BABU" in c.upper()), None)
    stalin_col = next((c for c in kol_pivoted.columns if "STALIN" in c.upper()), None)
    if babu_col and stalin_col:
        kol_diff = kol_pivoted.select(["round_no", babu_col, stalin_col]).rename({babu_col: "babu", stalin_col: "stalin"}).with_columns(
            (pl.col("babu") - pl.col("stalin")).alias("babu_lead_over_stalin")
        ).sort("round_no")
        # When did Babu overtake Stalin (or did he ever trail)?
        first_lead = kol_diff.filter(pl.col("babu_lead_over_stalin") > 0).head(1)
        out["kolathur_round_by_round"] = {
            "n_rounds": len(kol_diff),
            "final_babu": int(kol_diff[-1, "babu"]) if len(kol_diff) else None,
            "final_stalin": int(kol_diff[-1, "stalin"]) if len(kol_diff) else None,
            "final_margin": int(kol_diff[-1, "babu_lead_over_stalin"]) if len(kol_diff) else None,
            "first_round_where_babu_led": int(first_lead[0, "round_no"]) if len(first_lead) else None,
            "max_stalin_lead_round": int(kol_diff.sort("babu_lead_over_stalin")[0, "round_no"]) if len(kol_diff) else None,
            "max_stalin_lead": int(-kol_diff.sort("babu_lead_over_stalin")[0, "babu_lead_over_stalin"]) if len(kol_diff) else None,
            "round_by_round": kol_diff.to_dicts(),
        }

    # ============================================================
    # 10. PARTY COMPACTNESS — variance in vote share across ACs
    # ============================================================
    out["vote_share_compactness_2026"] = []
    for p in ["TVK", "DMK", "AIADMK", "BJP", "PMK", "INC", "NTK"]:
        rows = df26.filter(pl.col("party_norm") == p)["pct_votes"]
        if len(rows) > 5:
            out["vote_share_compactness_2026"].append({
                "party": p,
                "n_acs": len(rows),
                "median_pct": round(rows.median(), 2),
                "stddev_pct": round(rows.std(), 2),
                "p10_pct": round(rows.quantile(0.10), 2),
                "p90_pct": round(rows.quantile(0.90), 2),
                "spread_p10_to_p90": round(rows.quantile(0.90) - rows.quantile(0.10), 2),
            })

    # ============================================================
    # Write outputs
    # ============================================================
    repo = Path(__file__).resolve().parent.parent
    out_dir = repo / "docs" / "insights"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "deep_dive.json").write_text(json.dumps(out, indent=2, default=str))
    print(f"wrote {out_dir / 'deep_dive.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
