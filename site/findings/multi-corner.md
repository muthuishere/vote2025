# Finding — Multi-corner contests: TN 2026 was a true 3-party fight

> *The median effective number of parties (Laakso-Taagepera) per AC was 3.24. 180 ACs (77%) had top-3 candidates each above 20%. 19 ACs had all top-3 above 30% — true coin-flip three-corner battles.*

## Effective number of parties (ENP)

ENP measures how competitively votes are split across parties in a contest. ENP = 1 / Σ(s_i²) where s_i is each party's vote share.

- ENP = 1 → single party gets 100% (no contest)
- ENP = 2 → two equal parties (classic two-party)
- ENP = 3 → three equal parties
- ENP = 5+ → highly fragmented

**TN 2026:**

| Metric | Value |
|---|---|
| **Median ENP** | **3.24** |
| Min ENP | 2.20 |
| Max ENP | 6.60 (AC 232 Padmanabhapuram) |

::: tip TN 2026 was a 3-party state
The median ENP of 3.24 means a typical TN AC saw the equivalent of three near-equal competing parties — that's the genuine **three-major-party** structure of DMK, AIADMK, and TVK splitting roughly evenly.
:::

## How many ACs had genuine 3-corner fights?

| Threshold (each of top-3 must clear) | # ACs |
|---|---|
| 20% | **180** (77%) |
| 25% | **113** (48%) |
| 30% | **19** (8%) |

A 3-corner where all three candidates get ≥30% is a coin-flip — small swings determine outcomes. 19 such ACs in TN 2026.

## Most fragmented ACs (highest ENP)

| AC | Constituency | ENP |
|---|---|---|
| 232 | Padmanabhapuram | 6.60 |
| 164 | (high fragmentation) | 5.80 |
| 212 | (high fragmentation) | 5.49 |
| 127 | Palani | 4.88 |
| 178 | Gandarvakkottai | 4.81 |

These are the genuinely-many-party ACs — typically smaller parties (NTK, AMMK, DMDK, multiple INDs) drawing meaningful shares from the main 3.

## Most consolidated ACs (lowest ENP)

Lowest ENPs are typically two-party clones — DMK vs TVK or AIADMK vs TVK direct fights with smaller parties at the margins.

ENP < 2.5 means effectively a two-party contest.

## What this says about TN 2026

Indian elections often default to either:
- **Two-party** (Maharashtra MVA vs Mahayuti, West Bengal TMC vs BJP)
- **One-party dominant** (Telangana 2018 BRS, MP 2023 BJP)
- **Multi-party fragmented** (Kerala routinely)

TN historically was **two-front dual-Dravidian** — DMK alliance vs AIADMK alliance. TVK's entry shifted it to a **three-front structure** in 2026 with a median ENP near 3.

::: warning But it could revert
TVK is a single-leader celebrity party. If Vijay loses energy, retires, or fails to deliver, the 3-party structure could collapse back to 2-party. The structural-ENP shift is real but **conditional on TVK's persistence**.
:::

## ENP × seat conversion — the surprise

A higher-ENP fight should mathematically lead to lower winning vote share (since votes are split more). But:

- **TVK's median winning share was 40.5%** — well above the 1/3 minimum that 3-equal-parties would imply
- This means **even in 3-party fights, TVK won by margins of 4-8 percentage points** in their winning seats
- The implication: TVK's 34% statewide vote share converted to 108 seats partly because of three-way splits — they got plurality wins in many close races where DMK and AIADMK voters split

## Cross-check

ENP computation:
```python
df.with_columns((pl.col('pct_votes') / 100).pow(2).alias('s_sq'))
  .group_by('ac_no').agg(pl.col('s_sq').sum().alias('sum_sq'))
  .with_columns((1.0 / pl.col('sum_sq')).alias('enp'))
```

Three-corner thresholds: take top-3 candidates per AC by total_votes, filter to all-above-N%.

Source: `s3://tnelection2026/results/curated/year=2026/ac=*/candidate_totals.parquet`. See `pipelines/mega_insights.py` (S4 section).
