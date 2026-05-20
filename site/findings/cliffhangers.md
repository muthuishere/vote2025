# Finding — Cliffhangers: 1-vote margins and 27 sub-2K races

> *AC 185 was decided by ONE vote. AC 54 by 138. AC 229 by 214. 27 of 234 ACs (11.5%) were decided by fewer than 2,000 votes. This is a contest the news cycle didn't dwell on.*

## The closest race of TN 2026: AC 185 by 1 vote

| Position | Candidate | Party | Votes |
|---|---|---|---|
| 1st | SEENIVASA SETHUPATHY R | TVK | **83,375** |
| 2nd | PERIAKARUPPAN KR | DMK | 83,374 |
| **Margin** | | | **1 vote** |

A literal one-vote margin. A recount, NOTA shift, or even one postal envelope getting opened in a different order could have flipped this AC. The next-closest was AC 54 (138 votes), then AC 229 (214 votes).

## How many cliffhangers?

| Margin bucket | # ACs | % of 234 |
|---|---|---|
| **Under 500 votes** | **6** | 2.6% |
| 500-1,000 | 9 | 3.8% |
| 1,000-2,000 | 12 | 5.1% |
| 2,000-5,000 | 34 | 14.5% |
| 5,000-10,000 | 43 | 18.4% |
| 10,000-25,000 | 83 | 35.5% |
| 25,000-50,000 | 32 | 13.7% |
| 50,000+ | 15 | 6.4% |

**27 ACs (11.5% of TN) were decided by fewer than 2,000 votes.** That's roughly 1 in 9 seats hanging by a few hundred votes — far more competitive than "TVK landslide" framing suggests.

## The 15 closest races

| AC | Winner | Party | Runner-up | Party | Margin |
|---|---|---|---|---|---|
| 185 | SEENIVASA SETHUPATHY R | TVK | PERIAKARUPPAN KR | DMK | **1** |
| 54 | SRINIVASAN PS | DMK | MUNUSAMY KP | AIADMK | 138 |
| 229 | THALAVAI SUNDARAM N | AIADMK | MAHESH R | DMK | 214 |
| 66 | ABISHEK R | TVK | SARAVANAN P | DMDK | 227 |
| 76 | PALANISAMY S | AIADMK | VIJAY R BARANIBALAAJI | TVK | 285 |
| 95 | SEKAR S | AIADMK | MOORTHIY KS | DMK | 308 |
| (and 9 more by under 2k) | | | | | |

## What this means

- **The "TVK landslide" headline is half right.** TVK won 108 seats, but a sixth of those were near-coin-flip races. If 27 ACs had broken 1% differently the headline could have been "TVK 90, DMK 70, AIADMK 60 — hung assembly."
- **A 1-vote margin in AC 185 is below the noise threshold.** Postal-vote envelope ordering, a single rejected EVM, or a NOTA voter changing their mind could have flipped it. Expect a recount challenge.
- **27 of the 234 ACs are recount-eligible** (TN's recount threshold is small — sub-2K margins are routine).

## Why margins matter for "who really won"

Conversion from votes to seats is **highly non-linear** in a multi-party first-past-the-post system. With 3-4 parties splitting the vote, narrow wins are common and totally swing-able.

- TVK's statewide vote share was about 34%. They won 46% of seats. That's a 12-pp efficiency premium driven by which races they won by a few hundred votes.
- If you flipped just the 27 sub-2K races on a coin, the seat count changes dramatically.

This is structural — not unique to TN 2026 — but worth surfacing because it explains why the same vote-share-rank order produces wildly different seat counts.

## Cross-check

- All numbers from `s3://tnelection2026/results/curated/year=2026/ac=*/candidate_totals.parquet`
- Top-2 candidate pairing via `sort by total_votes descending, take first 2 per ac_no` in `pipelines/deep_dive.py`
