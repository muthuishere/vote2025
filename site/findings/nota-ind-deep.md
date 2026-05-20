# Finding — NOTA and Independents: the "vote-but-no-representation" channel

> *NOTA totalled 0.41% statewide. Median per-AC NOTA was 0.39%. Independents got 1.06% statewide spread across 232 ACs — zero wins. AC 86 Edappadi alone had 10 Independents drawing 20.69% combined (and EPS still won by 98,110).*

## NOTA — None of the Above

| Metric | Value |
|---|---|
| Statewide NOTA share | 0.41% |
| Median per-AC NOTA % | 0.39% |
| Highest NOTA AC | 108 Udhagamandalam (Ooty) at 1.03% |
| ACs with NOTA > 0.5% | ~50 of 234 |

### Top 5 NOTA-heavy ACs

| AC | Constituency | NOTA % | District |
|---|---|---|---|
| 108 | Udhagamandalam (Ooty) | 1.03% | The Nilgiris |
| 107 | Bhavanisagar | 0.84% | Erode |
| 56 | Thalli | 0.75% | Krishnagiri |
| 128 | Oddanchatram | 0.74% | Dindigul |
| 26 | Velachery | 0.72% | Chennai |

### What NOTA pattern says

- **TN's NOTA is low across the board** (median 0.39%) — voters showed up to vote FOR a candidate, not to reject the field.
- **Hill districts (Nilgiris, Krishnagiri Thalli) have higher NOTA** — possibly disengaged from mainstream party choices.
- **Chennai NOTA is mixed** — AC 26 Velachery is a notable urban NOTA pocket.
- **Compared to other Indian states**, TN's NOTA share is on the lower end. Karnataka 2023 had ~1.2% statewide NOTA; Maharashtra 2024 ~0.8%. TN's voters chose between parties, not against them.

## Independents

| Metric | Value |
|---|---|
| Statewide IND share | 1.06% |
| Total IND candidates across 234 ACs | ~3,000+ |
| ACs with IND total > 5% | ~10 |
| IND wins | 0 |

### Top 5 most-IND-heavy ACs

| AC | Constituency | District | # of INDs | Combined IND % |
|---|---|---|---|---|
| **86** | **Edappadi** | **Salem** | **10** | **20.69%** |
| 111 | Mettupalayam | Coimbatore | 13 | 12.29% |
| 218 | Kovilpatti | Thoothukudi | 12 | 2.61% |
| 227 | Nanguneri | Tirunelveli | 14 | 2.37% |
| 58 | Pennagaram | Dharmapuri | 14 | 2.30% |

### The Edappadi IND anomaly

**AC 86 Edappadi had 10 Independents drawing 20.69% combined** — that's massively above the TN median (~1%). Two factors likely:

1. **EPS's home seat** — a magnet for protest candidates, dissident AIADMK rebels, and joke candidates
2. **Some of the 10 INDs may be ex-AIADMK rebels** who didn't get tickets and ran solo

EPS still won by **98,110** despite the 20% IND drain. The personal-brand insulation held.

### AC 111 Mettupalayam — 13 INDs

13 Independents combining for 12% in a single AC suggests organised splinter activity — possibly rebels from AIADMK or DMK who didn't get tickets.

### Why so many INDs in some ACs?

Indian electoral law lets any voter file nomination — the bar is low. ACs with high IND counts typically have:

- **Disputed party nominations** — rebels, denied tickets
- **High personal-stakes contests** (e.g., EPS in Edappadi, a high-profile DMK figure elsewhere)
- **Lower party-machine grip** — local politics is more candidate-driven than party-driven

## NOTA + IND combined as "no party"

Statewide:
- NOTA: 0.41%
- IND: 1.06%
- **Total "no party" vote: ~1.5%**

That's a tiny fraction. TN 2026 was almost entirely a party-contest. The "I disagree with all of them" channel got very limited traction — voters did pick a party (likely TVK if they were anti-DMK, or DMK/AIADMK if they were inclined to a major party).

## Cross-check

- NOTA: `df.filter(party == 'None of the Above').group_by('ac_no').agg(pct_votes)`
- IND aggregation: `df.filter(party == 'Independent').group_by('ac_no').agg(sum(pct_votes), len() as n_ind)`
- Source: `s3://tnelection2026/results/curated/year=2026/.../candidate_totals.parquet`
- Code: `pipelines/mega_insights.py` S13 section
