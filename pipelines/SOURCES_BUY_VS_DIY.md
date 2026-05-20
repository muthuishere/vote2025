# Buy vs DIY — Tamil Nadu Election Analyser Data Sourcing

Compiled 2026-05-20 from four parallel research agents. Goal: replace
slow CAPTCHA + OCR pipeline with structured CSV/Excel sources wherever
possible.

## Verdict in one line

**Free open data gets you a clean AC-level analysis today. Booth-level
caste/religion needs either (a) ~$2K cloud OCR, (b) ~Rs 50K/AC grey-market
voter lists, or (c) heuristic surname inference on OCR'd rolls.** The
booth-level structured data simply does not exist in the open.

---

## What's free + downloadable as CSV right now (the AC-level kit)

| Source | URL | Granularity | What it gives | License |
|---|---|---|---|---|
| **ECI 2026 live results** | results.eci.gov.in/ResultAcGenMay2026 | AC × candidate × round | Final votes per candidate, postal/EVM split — already in our S3 | Public domain |
| **Dataful TN 1967-2026** | dataful.in/datasets/14452 | candidate × AC × year | 35,994 rows including 2026, pre-joined to history. `candidate_category` (GEN/SC/ST). CSV/XLSX/Parquet | Free tier (sign-in) |
| **OpenCity TN Feb-2026 rolls** | data.opencity.in/dataset/tamil-nadu-sir-voter-rolls-2026 | AC | Male/Female/3rd-gender voter counts. No names. | CKAN open |
| **TCPD Lokdhaba** | lokdhaba.ashoka.edu.in | AC | 1962-2021 TN AE results. No 2026 yet (typical 6-18 month lag). | Free, citation requested |
| **SHRUG v2.1** | devdatalab.org/shrug_download | shrid → AC mapped | Sub-district Census 2011 religion + SC/ST + literacy, joined to election history. Stata + CSV | CC-BY-NC-SA |
| **Census 2011 C-01 (religion) + A-10/A-11 (SC/ST)** | censusindia.gov.in/nada | Sub-district | TN sub-district religion % and SC/ST % | Public domain |
| **TN BC/MBC/DNC catalog** | tn.data.gov.in/catalog/.../bc-mbc-dnc... | caste → category | Official TN reservation taxonomy (BC/MBC/SC/ST). For normalising any caste classifier output. | Gov-open |
| **Susewind et al. Nature 2025** | nature.com/articles/s41597-025-05418-6 | Polling station | TN booth-level results 2009-2019 (no caste) | CC |
| **Chaturvedi name → religion** | dataverse.harvard.edu doi:10.7910/DVN/JOEVPN | name | 20k labeled Indian names + AGPL character SVM, 6-class religion | AGPL/CC |
| **OpenCity 2026 final results** | data.opencity.in (mirror) | AC | Same as ECI but tidied CSV | CKAN open |
| **PRS Legislative Research** | prsindia.org | AC | Historical AC profiles. 2026 not yet, expected 4-8 weeks. | Free |
| **Kaggle TN 2026** | kaggle.com/datasets/nuhmanpk/tamil-nadu-assembly-election-results-2026 | AC | Community-uploaded 2026 results. Schema unverified. | Kaggle terms |

Combined these answer:

- *"How did 2026 vote shares correlate with sub-district religion mix?"* (Census + ECI)
- *"Which ACs swung most DMK→TVK from 2021 to 2026?"* (Dataful)
- *"Did SC/ST-reserved ACs swing differently?"* (ECI ac_name + results)
- *"Did the Vijay sweep concentrate in literate or rural ACs?"* (SHRUG + ECI)

What they can't answer (without booth-level data):

- *"Within Kolathur, did Muslim-heavy booths swing more than Hindu-heavy ones?"*
- *"What's the Vanniyar-pocket vote breakdown?"*
- *"Booth-level swing maps"*

---

## What costs money

### Booth-level voter data (with names)

| Path | Cost | What you get | Risk |
|---|---|---|---|
| **Cloud OCR ECI/TN-CEO PDFs** (Google Vision via `in-rolls` toolkit) | ~Rs 1.5-2 lakh (~$2K) for full TN | Per-voter names + age + gender + EPIC. NO caste. Inferred from names afterwards. | Time: 1-2 weeks of pipeline work. Legitimate, no ethical flag. |
| **Local Tesseract on deemwar (12 cores)** | $0 (already set up) | Same as cloud OCR but ~6 days continuous run for all-TN | Free but slow. Quality ~95% vs cloud's ~99%. |
| **2captcha + DIY scrape** (what we already wired) | ~$80 for all-TN CAPTCHA solves | Same data | Slow (laptop bottleneck). Already in flight for Kolathur. |
| **Grey-market resellers** (voterdataindia.com, Janadhar @ Rs 50K, leadtech) | Rs 50K per AC ≈ ~Rs 1.2 cr for full TN | Pre-extracted CSV. Some claim "booth-wise caste equation" but quality unverified. | **Legal grey zone** under DPDPA 2023. Cash-only deals. Don't publish raw vendor data downstream. |

### Caste/religion APIs (per name)

| Service | Cost | Granularity | Coverage |
|---|---|---|---|
| **Namsor Indian Name API** | ~$0.001 per name (10 credits/name) | SC/ST/OBC/General only (no jati) + 7-class religion | Pan-India |
| **Our rule-based classifier** | $0 | Iyer/Iyengar/Mudaliar/Pillai/Naidu/Chettiar/Vanniyar/Thevar/Yadava/Nadar/Reddy + religion | Tamil-specific, ~80-90% recall on full names |

---

## Three concrete paths forward

### Path A — Free AC-level analysis (recommended for v1)

**Time**: ~2-3 hours of work.
**Cost**: $0.
**Output**: A clean AC-level analyser answering the swing/demography correlation questions. 234 data points.

1. Register at dataful.in (free tier) → download TN 1967-2026 candidate-level CSV. Land it in `s3://tnelection2026/historical/raw/dataful_tn_1967_2026.csv`.
2. Register at devdatalab.org → download SHRUG v2.1 TN slices (PCA, Religion, Elections). Land in `s3://tnelection2026/demographics/raw/shrug/`.
3. Download Census 2011 C-01 (religion) + A-10/A-11 (SC/ST) for TN — XLSX. Land in `s3://tnelection2026/demographics/raw/census2011/`.
4. Build a sub-district → AC weighted mapping (SHRUG provides `ac08_id`/`ac07_id` linkage — use this).
5. Final parquet: `s3://tnelection2026/demographics/curated/ac_level.parquet` with columns `ac_no, ac_name, hindu_pct, muslim_pct, christian_pct, sc_pct, st_pct, literacy, urban_pct, reservation_status, electors_2026`.
6. Join to results: write `docs/insights/tn_ac_swing_by_religion.json` with the regression numbers.

### Path B — Booth-level via cloud OCR (recommended if path A signal is strong)

**Time**: ~1 week of pipeline + analysis work.
**Cost**: ~$2K (Google Vision API for ~80K booth PDFs).
**Output**: ~80,000 data points. Booth-level swing maps possible.

1. Keep our existing pipeline (`voters.py` → S3) for PDF downloads — works fine.
2. Replace local Tesseract with Google Cloud Vision API in `voters_ocr.py`. The `in-rolls` toolkit (github.com/in-rolls/electoral_rolls) provides the reference implementation.
3. Run all-TN ingest (~3 days CAPTCHA solves + cloud OCR).
4. Apply our rule-based name classifier + optionally augment religion via Chaturvedi dataset.
5. Booth-level join + maps + dashboards.

### Path C — Pay for pre-built data (only if Path A insufficient + Path B too slow)

**Time**: 24-48 hours (negotiation + delivery).
**Cost**: ~Rs 50K per AC (negotiable). All-TN ~Rs 1.2 cr (~$140K).
**Output**: Per-voter CSVs with claimed booth-wise caste estimates.

⚠️ **Legal grey zone**. DPDPA 2023 makes redistribution of personal voter data risky. Use only if you have a legal basis (political-party engagement) AND you don't publish raw data downstream. Treat as input only.

---

## Recommendation

**Do Path A first, decide later.**

Path A answers the high-level question ("did caste/religion predict voting at AC level") with credible methodology and zero cost. If the AC-level signal is strong and you want to go deeper, Path B is feasible at $2K and a week's work — but only worth it if Path A shows the analysis is genuinely useful.

Path C is only for political-campaign customers with explicit legal cover. Skip it for a public analyser.

---

## What's NOT available (as of 2026-05-20)

- TN 2026 in TCPD/Lokdhaba — expected 6-18 months
- CSDS Lokniti TN 2026 post-poll caste-by-vote tables — typical 2-6 weeks post-counting
- PRS 17th Assembly profile — 4-8 weeks
- Any open booth-level voter name CSV — does not exist in open data
- SECC caste-by-jati at sub-district — never publicly released
- Wikidata structured 2026 winners — not yet populated

Monitor weekly (when published these reduce/eliminate the OCR need):
- lokniti.org/state-election-studies (Lokniti post-poll)
- lokdhaba.ashoka.edu.in (TCPD 2026 ingest)
- prsindia.org (PRS profile)
