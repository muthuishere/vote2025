# Key numbers

Every headline number on this site comes from `docs/insights/path_a_summary.json`. This page is the index — drill into the [findings](/findings/tvk-wave) pages for context.

## Swing 2021 → 2026

| Party | Median swing (pp) | Mean swing (pp) | ACs included |
|---|---|---|---|
| **TVK** | **+33.7** | **+34.9** | 233 / 234 |
| BJP | +13.5 | +1.3 | 45 (only contested) |
| NTK | −2.4 | −2.6 | 234 |
| INC | −13.2 | −6.8 | 35 |
| AIADMK | −13.6 | −13.1 | 212 |
| PMK | −14.8 | −12.2 | 31 |
| **DMK** | **−15.3** | **−15.2** | 201 |

*Swing = `pct_2026 − pct_2021` per AC. Median used because the distribution is wide.*

## Religion vs party swing — Pearson r at AC level

Correlations between religion% (Census 2011) and party swing across **203 ACs with religion data attached**:

|  | DMK | AIADMK | TVK | BJP | INC | PMK | NTK |
|---|---|---|---|---|---|---|---|
| Hindu% | +0.03 | +0.08 | −0.06 | +0.03 | +0.16 | −0.09 | +0.05 |
| Muslim% | +0.03 | −0.00 | +0.05 | **−0.13** | +0.12 | +0.06 | −0.02 |
| Christian% | −0.04 | −0.09 | +0.02 | −0.00 | **−0.19** | +0.09 | −0.03 |

All values |r| < 0.2 — *religion mix at AC level is not a strong predictor of any party's swing.*

## Reservation status vs swing

| Party | Median swing (Reserved SC/ST) | Median swing (General) | Notable? |
|---|---|---|---|
| TVK | +33.2 | +34.0 | Near-equal — broad gain |
| **BJP** | **+28.5** | **+12.5** | **2× larger in reserved seats** |
| AIADMK | −16.2 | −13.3 | Lost more in reserved |
| PMK | −21.0 | −14.0 | Lost more in reserved |
| DMK | −14.5 | −15.6 | Similar |
| INC | −11.8 | −13.2 | Similar |

## Top 10 ACs by TVK gain

| Rank | AC | District | TVK swing |
|---|---|---|---|
| 1 | Perambur (Chennai) | Chennai | +58.9 |
| 2 | Dr.Radhakrishnan Nagar | Chennai | +54.0 |
| 3 | Thiruvottiyur | Thiruvallur | +53.2 |
| 4 | Madavaram | Thiruvallur | +52.6 |
| 5 | Poonamallee | Thiruvallur | +52.2 |
| 6 | Avadi | Thiruvallur | +52.1 |
| 7 | Tirupattur | Tirupathur | +51.8 |
| 8 | Salem (West) | Salem | +51.4 |
| 9 | Ambattur | Thiruvallur | +51.3 |
| 10 | Velachery | Chennai | (very high) |

9/10 from Chennai + Thiruvallur — see [Chennai metro](/findings/geography).

## Muslim-share quintile vs swing

ACs grouped by Muslim%, median swing per party in each bucket:

| Quintile | n | DMK | AIADMK | TVK | BJP |
|---|---|---|---|---|---|
| Q1 (lowest Muslim%) | 47 | −15.1 | −13.2 | +32.8 | +17.3 |
| Q2 | 39 | −17.0 | −14.7 | +35.9 | +1.4 |
| Q3 | 44 | −11.1 | −15.9 | +33.7 | +19.3 |
| Q4 | 33 | −17.8 | −12.6 | +32.8 | +17.0 |
| Q5 (highest Muslim%) | 40 | −15.9 | −13.1 | +36.0 | **−10.0** |

The interesting cell is BJP in Q5: in the most-Muslim ACs, BJP went *backwards* by ~10 pp.

## Data coverage honesty

| Layer | Coverage | Gap |
|---|---|---|
| 2026 candidate results | 234 / 234 ACs | none |
| 2021 candidate results | 234 / 234 ACs | none |
| Religion mix attached | 203 / 234 ACs | 31 in new districts created post-2011 Census (Tirupathur, Chengalpattu, Kallakurichi, Mayiladuthurai, Ranipet, Tenkasi) |
| Caste granular (jati) | 0 / 234 ACs | not in open data |
| Booth-level swing | 0 / ~80,000 booths | image PDFs; needs OCR (Path B) |
