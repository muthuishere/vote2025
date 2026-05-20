"""
phase_b_analysis.py — Booth-level voting-by-caste/religion join.

Joins form20 (booth × candidate votes) × voters (booth × inferred religion/caste %)
for a given AC. Writes the answer to docs/insights/ac=NN.json + a Markdown summary.

Question answered: "Within this AC, did booths with different caste/religion
mixes vote differently?"

Usage:
    set -a; . /root/.config/tnelection2026/env; set +a    (or laptop env)
    uv run python pipelines/phase_b_analysis.py --ac 13
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import datetime as dt
from pathlib import Path

import duckdb


def duck_s3() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs;")
    con.execute(f"SET s3_endpoint='{os.environ['S3_ENDPOINT']}'")
    con.execute(f"SET s3_access_key_id='{os.environ['S3_ACCESS_KEY']}'")
    con.execute(f"SET s3_secret_access_key='{os.environ['S3_SECRET_KEY']}'")
    con.execute("SET s3_url_style='path'")
    con.execute(f"SET s3_region='{os.environ.get('S3_REGION', 'hel1')}'")
    return con


def analyze(ac: int, year: int = 2026) -> dict:
    con = duck_s3()
    B = os.environ["S3_BUCKET"]

    # Form20: booth × candidate votes
    f20 = f"s3://{B}/form20/curated/year={year}/ac={ac}/votes.parquet"
    # Voters: booth × inferred religion/caste counts (one row per voter)
    vlist = f"s3://{B}/voters/curated/year={year}/ac={ac}/voter_list.parquet"
    # Booth composition: booth × religion/caste with pct
    bcomp = f"s3://{B}/voters/curated/year={year}/ac={ac}/booth_composition.parquet"

    # Sanity: row counts
    f20_n = con.execute(f"SELECT COUNT(*), COUNT(DISTINCT booth_no), COUNT(DISTINCT candidate) FROM read_parquet('{f20}')").fetchone()
    vl_n = con.execute(f"SELECT COUNT(*), COUNT(DISTINCT booth_no) FROM read_parquet('{vlist}')").fetchone()

    # Top candidates per AC
    top_candidates = con.execute(f"""
        SELECT candidate, SUM(votes) AS total
        FROM read_parquet('{f20}')
        GROUP BY candidate
        ORDER BY total DESC
        LIMIT 5
    """).fetchall()
    top2 = [c[0] for c in top_candidates[:2]]

    # Religion % per booth
    rel_table = con.execute(f"""
        SELECT booth_no, category AS religion, pct
        FROM read_parquet('{bcomp}')
        WHERE kind = 'religion'
    """).pl()

    # Booth votes per top-2 candidates
    votes_q = f"""
        SELECT booth_no, candidate, votes
        FROM read_parquet('{f20}')
        WHERE candidate IN ({", ".join(f"'{c}'" for c in top2)})
    """
    votes_df = con.execute(votes_q).pl()

    # Pivot votes: booth × winner_share
    import polars as pl
    booth_totals = con.execute(f"""
        SELECT booth_no, SUM(votes) AS total_votes
        FROM read_parquet('{f20}')
        GROUP BY booth_no
    """).pl()
    votes_pivot = votes_df.pivot(on="candidate", index="booth_no", values="votes", aggregate_function="first").join(booth_totals, on="booth_no")
    # Compute vote share for each top candidate
    for c in top2:
        if c in votes_pivot.columns:
            votes_pivot = votes_pivot.with_columns(
                (pl.col(c) / pl.col("total_votes") * 100).round(2).alias(f"{c}_pct")
            )

    # Religion pivot: booth × hindu_pct, muslim_pct, etc.
    rel_pivot = rel_table.pivot(on="religion", index="booth_no", values="pct", aggregate_function="first")
    joined = votes_pivot.join(rel_pivot, on="booth_no", how="inner")

    # Correlation: for each religion column, correlate with top2[0]_pct
    correlations = {}
    candidate0_col = f"{top2[0]}_pct"
    candidate1_col = f"{top2[1]}_pct" if len(top2) > 1 else None
    rel_cols = [c for c in rel_pivot.columns if c != "booth_no"]
    rel_summary = {}
    for rc in rel_cols:
        col_data = joined.select([rc, candidate0_col]).drop_nulls()
        if len(col_data) > 5:
            corr = col_data.corr().to_dicts()
            try:
                c_val = corr[0][candidate0_col]
                correlations[rc] = round(c_val, 3) if c_val is not None else None
            except Exception:
                correlations[rc] = None
        rel_summary[rc] = {
            "mean_pct": round(rel_pivot[rc].mean(), 2),
            "min_pct": round(rel_pivot[rc].min(), 2),
            "max_pct": round(rel_pivot[rc].max(), 2),
        }

    # Booths grouped by Muslim quintile vs top2 candidate share (if Muslim col exists)
    quintile_table = {}
    if "Muslim" in rel_pivot.columns:
        q = joined.with_columns(
            pl.col("Muslim").qcut(5, labels=["Q1 (lowest Muslim%)", "Q2", "Q3", "Q4", "Q5 (highest Muslim%)"]).alias("muslim_quintile")
        )
        if candidate0_col in q.columns:
            grp = q.group_by("muslim_quintile").agg([
                pl.col(candidate0_col).mean().round(2).alias(f"avg_{top2[0]}_pct"),
                (pl.col(candidate1_col).mean().round(2).alias(f"avg_{top2[1]}_pct")) if candidate1_col else pl.lit(None).alias("ignore"),
                pl.len().alias("n_booths"),
            ]).sort("muslim_quintile")
            quintile_table = {"muslim_quintile_vs_topcandidates": grp.to_dicts()}

    out = {
        "ac": ac,
        "year": year,
        "generated_at": dt.datetime.utcnow().isoformat() + "Z",
        "row_counts": {
            "form20_vote_rows": f20_n[0],
            "form20_booths": f20_n[1],
            "form20_candidates": f20_n[2],
            "voter_rows": vl_n[0],
            "voter_booths": vl_n[1],
        },
        "top_candidates_by_total_votes": [
            {"candidate": c[0], "total_votes": int(c[1])} for c in top_candidates
        ],
        "religion_summary": rel_summary,
        "religion_vs_winner_correlation": {
            "winner": top2[0],
            "method": "Pearson correlation between religion% and candidate vote share at booth-level",
            "correlations": correlations,
        },
        "religion_quintile_breakdown": quintile_table,
    }
    return out


def write_outputs(out: dict, ac: int) -> tuple[Path, Path]:
    repo_root = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    insights_dir = repo_root / "docs" / "insights"
    insights_dir.mkdir(parents=True, exist_ok=True)
    json_path = insights_dir / f"ac={ac}.json"
    md_path = insights_dir / f"ac={ac}.md"

    json_path.write_text(json.dumps(out, indent=2, default=str))

    md = []
    md.append(f"# AC {ac} — booth-level voting-by-religion ({out['year']})")
    md.append("")
    md.append(f"_Generated {out['generated_at']}_")
    md.append("")
    md.append(f"**Data scope:** {out['row_counts']['form20_booths']} booths from form20, "
              f"{out['row_counts']['voter_booths']} booths from voter rolls, "
              f"{out['row_counts']['voter_rows']} voters with inferred religion.")
    md.append("")
    md.append("## Top candidates")
    md.append("")
    for c in out["top_candidates_by_total_votes"]:
        md.append(f"- {c['candidate']}: {c['total_votes']:,} votes")
    md.append("")
    md.append("## Religion mix (AC-wide, voter-roll-inferred)")
    md.append("")
    md.append("| Religion | mean % | min % | max % |")
    md.append("|---|---|---|---|")
    for rel, st in sorted(out["religion_summary"].items(), key=lambda x: -x[1]["mean_pct"]):
        md.append(f"| {rel} | {st['mean_pct']} | {st['min_pct']} | {st['max_pct']} |")
    md.append("")
    md.append(f"## Religion% vs **{out['religion_vs_winner_correlation']['winner']}** vote-share (Pearson r, booth-level)")
    md.append("")
    md.append("| Religion | r |")
    md.append("|---|---|")
    for rel, r in sorted(out["religion_vs_winner_correlation"]["correlations"].items(), key=lambda x: -(x[1] or 0)):
        md.append(f"| {rel} | {r if r is not None else '—'} |")
    md.append("")
    if out.get("religion_quintile_breakdown"):
        md.append("## Muslim-% quintile vs candidate vote-share")
        md.append("")
        rows = out["religion_quintile_breakdown"].get("muslim_quintile_vs_topcandidates", [])
        if rows:
            cols = [k for k in rows[0].keys() if k != "ignore"]
            md.append("| " + " | ".join(cols) + " |")
            md.append("|" + "|".join(["---"] * len(cols)) + "|")
            for row in rows:
                md.append("| " + " | ".join(str(row.get(c, "")) for c in cols) + " |")
        md.append("")

    md_path.write_text("\n".join(md))
    return json_path, md_path


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ac", type=int, default=13)
    p.add_argument("--year", type=int, default=2026)
    a = p.parse_args()
    out = analyze(a.ac, a.year)
    j, m = write_outputs(out, a.ac)
    print(f"insights JSON: {j}")
    print(f"insights MD:   {m}")
    print()
    # Echo headline correlations to stdout
    corrs = out["religion_vs_winner_correlation"]["correlations"]
    winner = out["religion_vs_winner_correlation"]["winner"]
    print(f"Booth-level correlations of religion% vs {winner} vote-share:")
    for k, v in sorted(corrs.items(), key=lambda x: -(x[1] or 0)):
        print(f"  {k:<12} r = {v if v is not None else '—'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
