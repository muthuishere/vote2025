"""
mega_insights.py — 100+ specific data-driven insights, all from existing parquets.

Themes (numbered sections written to JSON):
  S1  Closest races deep
  S2  Blowouts deep
  S3  Margin geography by district
  S4  Multi-corner contests
  S5  Round-wise narratives
  S6  Postal vs EVM per party + per AC
  S7  Vote efficiency per party
  S8  DMK deep dive
  S9  AIADMK deep dive
  S10 TVK deep dive
  S11 BJP / smaller parties
  S12 Reserved seats deep
  S13 NOTA + Independents
  S14 Party-flip patterns 2021 → 2026
  S15 Concentration / variance per party
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
from pathlib import Path

import duckdb
import polars as pl


PARTY_NORM_2026 = {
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
    "Independent": "IND",
    "None of the Above": "NOTA",
}
PARTY_NORM_2021 = {k: v for k, v in PARTY_NORM_2026.items() if k != "Tamilaga Vettri Kazhagam"}


def duck_s3():
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs;")
    con.execute(f"SET s3_endpoint='{os.environ['S3_ENDPOINT']}'")
    con.execute(f"SET s3_access_key_id='{os.environ['S3_ACCESS_KEY']}'")
    con.execute(f"SET s3_secret_access_key='{os.environ['S3_SECRET_KEY']}'")
    con.execute("SET s3_url_style='path'")
    con.execute(f"SET s3_region='{os.environ.get('S3_REGION', 'hel1')}'")
    return con


def main() -> int:
    con = duck_s3()
    B = "s3://tnelection2026"
    out = {"generated_at": dt.datetime.utcnow().isoformat() + "Z"}

    # --- Base frames ---
    df26 = con.execute(f"""
        SELECT ac_no, ac_name, candidate, party, evm_votes, postal_votes, total_votes, pct_votes
        FROM read_parquet('{B}/results/curated/year=2026/ac=*/candidate_totals.parquet', hive_partitioning=true)
        WHERE ac_no IS NOT NULL
    """).pl().with_columns(
        pl.col("party").replace_strict(PARTY_NORM_2026, default=pl.col("party")).alias("party_norm")
    )
    df21 = con.execute(f"""
        SELECT ac_no, ac_name, Candidate AS candidate, Party AS party,
               evm_votes, postal_votes, total_votes, pct_votes, district_name, constituency_type
        FROM read_parquet('{B}/historical/curated/year=2021/kracekumar_detailed.parquet')
    """).pl().with_columns(
        pl.col("party").replace_strict(PARTY_NORM_2021, default=pl.col("party")).alias("party_norm")
    )
    rounds26 = con.execute(f"""
        SELECT ac_no, ac_name, round_no, candidate, party, total
        FROM read_parquet('{B}/results/curated/year=2026/ac=*/round_votes.parquet', hive_partitioning=true)
        WHERE ac_no IS NOT NULL
    """).pl()
    ac_meta = df21.select(["ac_no", "ac_name", "district_name", "constituency_type"]).unique()

    # Winners 2026
    winners26 = (
        df26.sort(["ac_no", "total_votes"], descending=[False, True])
        .group_by("ac_no").first()
        .select(["ac_no", "ac_name", "candidate", "party", "party_norm", "total_votes", "pct_votes"])
        .rename({"candidate": "winner", "party_norm": "winner_party_norm",
                 "total_votes": "winner_votes", "pct_votes": "winner_pct"})
    )
    winners21 = (
        df21.sort(["ac_no", "total_votes"], descending=[False, True])
        .group_by("ac_no").first()
        .select(["ac_no", "candidate", "party_norm", "total_votes", "pct_votes"])
        .rename({"candidate": "winner_21", "party_norm": "winner_party_21",
                 "total_votes": "winner_votes_21", "pct_votes": "winner_pct_21"})
    )

    # =====================================================================
    # S1 — Closest races deep (30 closest)
    # =====================================================================
    top2 = (
        df26.sort(["ac_no", "total_votes"], descending=[False, True])
        .group_by("ac_no").agg(
            pl.col("total_votes").head(2).alias("top2_votes"),
            pl.col("party_norm").head(2).alias("top2_parties"),
            pl.col("candidate").head(2).alias("top2_candidates"),
        ).with_columns([
            pl.col("top2_votes").list.get(0).alias("w_votes"),
            pl.col("top2_votes").list.get(1).alias("r_votes"),
            pl.col("top2_parties").list.get(0).alias("w_party"),
            pl.col("top2_parties").list.get(1).alias("r_party"),
            pl.col("top2_candidates").list.get(0).alias("w_cand"),
            pl.col("top2_candidates").list.get(1).alias("r_cand"),
        ])
        .with_columns((pl.col("w_votes") - pl.col("r_votes")).alias("margin"))
        .join(ac_meta, on="ac_no", how="left")
    )

    out["S1_closest_30_races"] = (
        top2.sort("margin").head(30).select(
            ["ac_no", "ac_name", "district_name", "constituency_type",
             "w_party", "w_cand", "w_votes", "r_party", "r_cand", "r_votes", "margin"]
        ).to_dicts()
    )

    # Sub-1K races
    sub_1k = top2.filter(pl.col("margin") < 1000)
    out["S1_sub_1k_summary"] = {
        "n_races": len(sub_1k),
        "by_winning_party": sub_1k.group_by("w_party").agg(pl.len().alias("n")).sort("n", descending=True).to_dicts(),
        "by_runnerup_party": sub_1k.group_by("r_party").agg(pl.len().alias("n")).sort("n", descending=True).to_dicts(),
    }

    # =====================================================================
    # S2 — Blowouts (largest margins)
    # =====================================================================
    out["S2_top_20_blowouts"] = top2.sort("margin", descending=True).head(20).select(
        ["ac_no", "ac_name", "district_name", "w_party", "w_cand", "w_votes", "r_party", "r_cand", "r_votes", "margin"]
    ).to_dicts()
    out["S2_blowouts_by_party"] = top2.filter(pl.col("margin") >= 50000).group_by("w_party").agg(
        pl.len().alias("n_blowouts"),
        pl.col("margin").median().alias("median_blowout_margin"),
    ).sort("n_blowouts", descending=True).to_dicts()

    # =====================================================================
    # S3 — Margin geography per district
    # =====================================================================
    by_dist = (
        top2.group_by("district_name").agg([
            pl.len().alias("n_acs"),
            pl.col("margin").median().round(0).alias("median_margin"),
            pl.col("margin").min().alias("min_margin"),
            pl.col("margin").max().alias("max_margin"),
        ])
        .sort("median_margin")
        .to_dicts()
    )
    out["S3_district_margin_summary"] = by_dist

    # =====================================================================
    # S4 — Multi-corner contests (effective number of parties)
    # =====================================================================
    # Define multi-corner: top-3 candidates all >20% AND 4th >10%
    # Compute effective number of parties (Laakso-Taagepera) per AC: 1 / sum(s_i^2)
    enp = (
        df26.filter(pl.col("party_norm").is_in(["DMK", "AIADMK", "TVK", "BJP", "INC", "PMK", "NTK", "VCK", "CPI", "CPI(M)", "IUML", "AMMK", "DMDK", "IND"]))
        .with_columns((pl.col("pct_votes") / 100).pow(2).alias("s_sq"))
        .group_by("ac_no").agg(pl.col("s_sq").sum().alias("sum_sq"))
        .with_columns((1.0 / pl.col("sum_sq")).round(2).alias("enp"))
    )
    out["S4_enp_distribution"] = {
        "median_enp": round(enp["enp"].median(), 2),
        "min_enp": round(enp["enp"].min(), 2),
        "max_enp": round(enp["enp"].max(), 2),
        "top_10_most_fragmented_acs": enp.sort("enp", descending=True).head(10).to_dicts(),
        "top_10_most_consolidated_acs": enp.sort("enp").head(10).to_dicts(),
    }
    # Three-corner: top 3 each >20%
    top3 = (
        df26.sort(["ac_no", "total_votes"], descending=[False, True])
        .group_by("ac_no").agg(pl.col("pct_votes").head(3).alias("top3_pct"))
        .with_columns([
            pl.col("top3_pct").list.get(0).alias("p1"),
            pl.col("top3_pct").list.get(1).alias("p2"),
            pl.col("top3_pct").list.get(2).alias("p3"),
        ])
    )
    out["S4_three_corner_summary"] = {
        "all_top3_above_20pct": len(top3.filter((pl.col("p1") >= 20) & (pl.col("p2") >= 20) & (pl.col("p3") >= 20))),
        "all_top3_above_25pct": len(top3.filter((pl.col("p1") >= 25) & (pl.col("p2") >= 25) & (pl.col("p3") >= 25))),
        "all_top3_above_30pct": len(top3.filter((pl.col("p1") >= 30) & (pl.col("p2") >= 30) & (pl.col("p3") >= 30))),
    }

    # =====================================================================
    # S5 — Round-wise narratives
    # =====================================================================
    # Find ACs where round-1 leader was different from final winner
    final_leaders = rounds26.sort(["ac_no", "round_no", "total"], descending=[False, False, True]).group_by(["ac_no", "round_no"]).first()
    round1_leaders = final_leaders.filter(pl.col("round_no") == 1).select(["ac_no", "candidate"]).rename({"candidate": "round1_leader"})
    last_round = final_leaders.group_by("ac_no").agg(pl.col("round_no").max().alias("last_round"))
    final_round_leaders = final_leaders.join(last_round, on="ac_no").filter(pl.col("round_no") == pl.col("last_round")).select(["ac_no", "candidate"]).rename({"candidate": "final_winner"})

    flipped = round1_leaders.join(final_round_leaders, on="ac_no").filter(pl.col("round1_leader") != pl.col("final_winner"))
    out["S5_round1_vs_final_diff"] = {
        "n_acs_where_round1_leader_did_not_win": len(flipped),
        "examples": flipped.head(20).to_dicts(),
    }

    # =====================================================================
    # S6 — Postal vs EVM deep — per AC postal-share variance + biggest gaps
    # =====================================================================
    pe_per_ac = df26.group_by(["ac_no", "party_norm"]).agg([
        pl.col("evm_votes").sum().alias("evm"),
        pl.col("postal_votes").sum().alias("postal"),
        pl.col("total_votes").sum().alias("total"),
    ])
    # AC-level postal share
    ac_postal = df26.group_by("ac_no").agg([
        pl.col("evm_votes").sum().alias("evm_ac"),
        pl.col("postal_votes").sum().alias("postal_ac"),
    ]).with_columns([(100.0 * pl.col("postal_ac") / (pl.col("evm_ac") + pl.col("postal_ac"))).round(3).alias("postal_share_pct")])
    out["S6_postal_share_per_ac"] = {
        "median_postal_pct": round(ac_postal["postal_share_pct"].median(), 3),
        "min_postal_pct": round(ac_postal["postal_share_pct"].min(), 3),
        "max_postal_pct": round(ac_postal["postal_share_pct"].max(), 3),
        "top_10_highest_postal_share_acs": ac_postal.sort("postal_share_pct", descending=True).head(10).to_dicts(),
        "top_10_lowest_postal_share_acs": ac_postal.sort("postal_share_pct").head(10).to_dicts(),
    }

    # TVK postal vs EVM gap per AC
    tvk_pe = pe_per_ac.filter(pl.col("party_norm") == "TVK").join(ac_postal, on="ac_no").with_columns([
        (100.0 * pl.col("evm") / pl.col("evm_ac")).alias("tvk_evm_share"),
        (100.0 * pl.col("postal") / pl.col("postal_ac")).alias("tvk_postal_share"),
    ]).with_columns((pl.col("tvk_postal_share") - pl.col("tvk_evm_share")).round(2).alias("postal_minus_evm_pct"))
    out["S6_tvk_postal_gap_per_ac"] = {
        "median_gap_pct": round(tvk_pe["postal_minus_evm_pct"].median(), 2),
        "top_10_worst_postal_for_tvk": tvk_pe.sort("postal_minus_evm_pct").head(10).select(["ac_no", "tvk_evm_share", "tvk_postal_share", "postal_minus_evm_pct"]).to_dicts(),
        "top_10_best_postal_for_tvk": tvk_pe.sort("postal_minus_evm_pct", descending=True).head(10).select(["ac_no", "tvk_evm_share", "tvk_postal_share", "postal_minus_evm_pct"]).to_dicts(),
    }

    # =====================================================================
    # S7 — Vote efficiency expanded
    # =====================================================================
    party_totals_26 = df26.group_by("party_norm").agg([
        pl.col("total_votes").sum().alias("total_votes_party"),
        pl.col("ac_no").n_unique().alias("n_acs_contested"),
    ])
    grand_total = df26["total_votes"].sum()
    party_totals_26 = party_totals_26.with_columns([
        (100.0 * pl.col("total_votes_party") / grand_total).round(2).alias("statewide_vote_pct")
    ])
    # Join with winners count
    winners_count = winners26.group_by("winner_party_norm").agg(pl.len().alias("seats_won")).rename({"winner_party_norm": "party_norm"})
    party_eff = party_totals_26.join(winners_count, on="party_norm", how="left").with_columns([
        pl.col("seats_won").fill_null(0),
    ]).with_columns([
        (100.0 * pl.col("seats_won") / pl.col("n_acs_contested")).round(1).alias("win_rate"),
        (pl.col("total_votes_party") / pl.col("seats_won")).round(0).alias("votes_per_seat"),
    ]).sort("statewide_vote_pct", descending=True).head(15)
    out["S7_vote_efficiency"] = party_eff.to_dicts()
    # Wasted votes (votes in lost ACs)
    df26_with_winners = df26.join(winners26.select(["ac_no", "winner_party_norm"]), on="ac_no")
    wasted = df26_with_winners.filter(pl.col("party_norm") != pl.col("winner_party_norm")).group_by("party_norm").agg(
        pl.col("total_votes").sum().alias("wasted_votes")
    )
    out["S7_wasted_votes_by_party"] = wasted.sort("wasted_votes", descending=True).head(15).to_dicts()

    # =====================================================================
    # S8 — DMK deep dive
    # =====================================================================
    dmk_26 = df26.filter(pl.col("party_norm") == "DMK").join(winners26.select(["ac_no", "winner_party_norm"]), on="ac_no")
    dmk_winning = dmk_26.filter(pl.col("party_norm") == pl.col("winner_party_norm"))
    dmk_losing = dmk_26.filter(pl.col("party_norm") != pl.col("winner_party_norm"))
    out["S8_dmk_deep"] = {
        "n_contested": len(dmk_26),
        "n_won": len(dmk_winning),
        "median_pct_won": round(dmk_winning["pct_votes"].median(), 2),
        "median_pct_lost": round(dmk_losing["pct_votes"].median(), 2),
        "top_10_strongest_dmk_2026": dmk_winning.sort("pct_votes", descending=True).head(10).select(["ac_no", "ac_name", "candidate", "pct_votes", "total_votes"]).to_dicts(),
        "top_10_weakest_dmk_2026": dmk_losing.sort("pct_votes").head(10).select(["ac_no", "ac_name", "candidate", "pct_votes"]).to_dicts(),
    }
    # DMK biggest victory margins
    dmk_winners_with_margin = top2.filter(pl.col("w_party") == "DMK").sort("margin", descending=True).head(10)
    out["S8_dmk_biggest_wins"] = dmk_winners_with_margin.select(["ac_no", "ac_name", "district_name", "w_cand", "w_votes", "r_party", "margin"]).to_dicts()
    # DMK biggest losses
    dmk_losers = top2.filter(pl.col("r_party") == "DMK").sort("margin", descending=True).head(10)
    out["S8_dmk_biggest_losses"] = dmk_losers.select(["ac_no", "ac_name", "district_name", "w_party", "w_cand", "w_votes", "r_cand", "r_votes", "margin"]).to_dicts()

    # =====================================================================
    # S9 — AIADMK deep dive
    # =====================================================================
    aiadmk_26 = df26.filter(pl.col("party_norm") == "AIADMK").join(winners26.select(["ac_no", "winner_party_norm"]), on="ac_no")
    aiadmk_winning = aiadmk_26.filter(pl.col("party_norm") == pl.col("winner_party_norm"))
    aiadmk_losing = aiadmk_26.filter(pl.col("party_norm") != pl.col("winner_party_norm"))
    out["S9_aiadmk_deep"] = {
        "n_contested": len(aiadmk_26),
        "n_won": len(aiadmk_winning),
        "median_pct_won": round(aiadmk_winning["pct_votes"].median(), 2),
        "median_pct_lost": round(aiadmk_losing["pct_votes"].median(), 2),
        "top_10_strongest": aiadmk_winning.sort("pct_votes", descending=True).head(10).select(["ac_no", "ac_name", "candidate", "pct_votes"]).to_dicts(),
        "top_10_weakest": aiadmk_losing.sort("pct_votes").head(10).select(["ac_no", "ac_name", "candidate", "pct_votes"]).to_dicts(),
    }
    aiadmk_winners_margin = top2.filter(pl.col("w_party") == "AIADMK").sort("margin", descending=True).head(10)
    out["S9_aiadmk_biggest_wins"] = aiadmk_winners_margin.select(["ac_no", "ac_name", "district_name", "w_cand", "w_votes", "r_party", "margin"]).to_dicts()

    # =====================================================================
    # S10 — TVK deep dive
    # =====================================================================
    tvk_26 = df26.filter(pl.col("party_norm") == "TVK").join(winners26.select(["ac_no", "winner_party_norm"]), on="ac_no")
    tvk_winning = tvk_26.filter(pl.col("party_norm") == pl.col("winner_party_norm"))
    tvk_losing = tvk_26.filter(pl.col("party_norm") != pl.col("winner_party_norm"))
    out["S10_tvk_deep"] = {
        "n_contested": len(tvk_26),
        "n_won": len(tvk_winning),
        "median_pct_won": round(tvk_winning["pct_votes"].median(), 2),
        "median_pct_lost": round(tvk_losing["pct_votes"].median(), 2),
        "top_15_strongest_tvk": tvk_winning.sort("pct_votes", descending=True).head(15).select(["ac_no", "ac_name", "candidate", "pct_votes", "total_votes"]).to_dicts(),
        "top_15_closest_tvk_losses": top2.filter(pl.col("r_party") == "TVK").sort("margin").head(15).select(["ac_no", "ac_name", "district_name", "w_party", "w_cand", "r_cand", "margin"]).to_dicts(),
        "tvk_50pct_plus_acs": len(tvk_winning.filter(pl.col("pct_votes") >= 50)),
    }
    tvk_winners_margin = top2.filter(pl.col("w_party") == "TVK").sort("margin", descending=True).head(15)
    out["S10_tvk_biggest_wins"] = tvk_winners_margin.select(["ac_no", "ac_name", "district_name", "w_cand", "w_votes", "r_party", "margin"]).to_dicts()
    # TVK 50%+ candidates
    out["S10_tvk_50pct_winners"] = tvk_winning.filter(pl.col("pct_votes") >= 50).sort("pct_votes", descending=True).head(20).select(["ac_no", "ac_name", "candidate", "pct_votes", "total_votes"]).to_dicts()

    # =====================================================================
    # S11 — BJP + smaller parties
    # =====================================================================
    bjp_26 = df26.filter(pl.col("party_norm") == "BJP").join(winners26.select(["ac_no", "winner_party_norm"]), on="ac_no")
    out["S11_bjp_contests"] = bjp_26.sort("pct_votes", descending=True).select([
        "ac_no", "ac_name", "candidate", "pct_votes", "total_votes",
        pl.col("winner_party_norm").alias("won_by")
    ]).to_dicts()
    out["S11_smaller_parties_winners"] = winners26.filter(
        ~pl.col("winner_party_norm").is_in(["TVK", "DMK", "AIADMK"])
    ).select(["ac_no", "ac_name", "winner", "winner_party_norm", "winner_pct"]).to_dicts()

    # =====================================================================
    # S12 — Reserved seats deep
    # =====================================================================
    # 44 SC + 2 ST (with Yercaud/Senthamangalam fix)
    reserved_acs = ac_meta.with_columns(
        pl.col("ac_no").replace_strict({83: "SC", 93: "SC"}, default=pl.col("constituency_type")).alias("cons_fix")
    ).filter(pl.col("cons_fix").is_in(["SC", "ST"]))
    reserved_winners = winners26.join(reserved_acs.select(["ac_no", "cons_fix"]), on="ac_no")
    out["S12_reserved_winners_by_party"] = (
        reserved_winners.group_by("winner_party_norm").agg(pl.len().alias("seats_won")).sort("seats_won", descending=True).to_dicts()
    )
    out["S12_reserved_winners_full_list"] = reserved_winners.sort("ac_no").select(
        ["ac_no", "ac_name", "cons_fix", "winner", "winner_party_norm", "winner_pct"]
    ).to_dicts()
    # TVK winning margins in reserved
    reserved_top2 = top2.join(reserved_acs.select(["ac_no", "cons_fix"]), on="ac_no")
    tvk_reserved_top2 = reserved_top2.filter(pl.col("w_party") == "TVK")
    out["S12_tvk_reserved_wins_with_margins"] = tvk_reserved_top2.sort("margin", descending=True).head(15).select(
        ["ac_no", "ac_name", "cons_fix", "w_cand", "w_votes", "r_party", "r_cand", "margin"]
    ).to_dicts()

    # =====================================================================
    # S13 — NOTA + Independents
    # =====================================================================
    nota = df26.filter(pl.col("party") == "None of the Above").select(["ac_no", "ac_name", "pct_votes"]).rename({"pct_votes": "nota_pct"}).sort("nota_pct", descending=True)
    out["S13_top_15_nota_acs"] = nota.head(15).to_dicts()
    out["S13_nota_summary"] = {
        "median_nota_pct": round(nota["nota_pct"].median(), 3),
        "p25_nota_pct": round(nota["nota_pct"].quantile(0.25), 3),
        "p75_nota_pct": round(nota["nota_pct"].quantile(0.75), 3),
    }
    # Aggregate IND
    ind = df26.filter(pl.col("party") == "Independent").group_by("ac_no").agg([
        pl.col("pct_votes").sum().alias("ind_pct_total"),
        pl.col("total_votes").sum().alias("ind_votes_total"),
        pl.len().alias("n_ind_candidates"),
    ]).join(ac_meta, on="ac_no", how="left").sort("ind_pct_total", descending=True)
    out["S13_top_15_ind_heavy_acs"] = ind.head(15).select(["ac_no", "ac_name", "district_name", "n_ind_candidates", "ind_pct_total"]).to_dicts()

    # =====================================================================
    # S14 — Party flip patterns 2021 → 2026
    # =====================================================================
    flips = winners21.join(winners26.select(["ac_no", "winner_party_norm"]).rename({"winner_party_norm": "winner_party_26"}), on="ac_no")
    flip_pairs = flips.filter(pl.col("winner_party_21") != pl.col("winner_party_26")).group_by(["winner_party_21", "winner_party_26"]).agg(pl.len().alias("n_acs"))
    out["S14_flip_matrix"] = flip_pairs.sort("n_acs", descending=True).head(20).to_dicts()
    out["S14_stayed_with_party"] = flips.filter(pl.col("winner_party_21") == pl.col("winner_party_26")).group_by("winner_party_21").agg(pl.len().alias("n_held")).sort("n_held", descending=True).to_dicts()
    # AC-specific: DMK 2021 → TVK 2026 — biggest flips by margin
    dmk_to_tvk = flips.filter((pl.col("winner_party_21") == "DMK") & (pl.col("winner_party_26") == "TVK"))
    dmk_to_tvk_with_margin = dmk_to_tvk.join(top2.select(["ac_no", "margin"]), on="ac_no")
    out["S14_top_10_dmk_to_tvk_by_margin"] = dmk_to_tvk_with_margin.sort("margin", descending=True).head(10).select(["ac_no", "winner_pct_21", "winner_party_21", "margin"]).to_dicts()
    aiadmk_to_tvk = flips.filter((pl.col("winner_party_21") == "AIADMK") & (pl.col("winner_party_26") == "TVK"))
    out["S14_n_aiadmk_to_tvk"] = len(aiadmk_to_tvk)
    out["S14_n_dmk_to_tvk"] = len(dmk_to_tvk)

    # =====================================================================
    # S15 — Concentration: how lopsided was the vote?
    # =====================================================================
    # Vote share spread per district
    per_dist_spread = (
        df26.filter(pl.col("party_norm").is_in(["TVK", "DMK", "AIADMK"]))
        .join(ac_meta, on="ac_no", how="left")
        .group_by("district_name").agg([
            pl.col("pct_votes").std().round(2).alias("std_pct"),
            pl.len().alias("n_rows"),
        ]).sort("std_pct", descending=True).head(10)
    )
    out["S15_districts_with_most_variable_top3_share"] = per_dist_spread.to_dicts()

    # AC with most spread between #1 and #2
    spread_per_ac = top2.with_columns((pl.col("w_votes") - pl.col("r_votes")).alias("votes_spread"))
    out["S15_biggest_w_r_gap_acs"] = spread_per_ac.sort("votes_spread", descending=True).head(10).select(
        ["ac_no", "ac_name", "district_name", "w_party", "w_cand", "w_votes", "r_party", "r_votes", "votes_spread"]
    ).to_dicts()

    # =====================================================================
    # Write
    # =====================================================================
    repo = Path(__file__).resolve().parent.parent
    out_dir = repo / "docs" / "insights"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "mega_insights.json").write_text(json.dumps(out, indent=2, default=str))
    print(f"wrote {out_dir / 'mega_insights.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
