# Data Sources — Tamil Nadu Election Analyser

Compiled 2026-05-19. Every URL pattern below was verified by an agent fetching a live sample (or honestly noted as "could not fetch — what I tried"). Treat this as the bill-of-materials for the spike layer.

## Context that changed the framing

- **TN 2026 election is OVER.** Polling 23 Apr 2026, counting 4 May 2026, today 19 May 2026. We are 15 days post-results. The Bun live scoreboard's job is essentially done — the cron is now idle. The analyser pipeline is **post-election forensic analysis**, not live ingestion.
- **Pilot AC: Kolathur = AC 13** (not 12 — earlier huddle decision had the wrong number). AC 12 is Perambur.
- **TN 2026 headline result for the pilot:** TVK won Kolathur — V. S. Babu defeated M. K. Stalin (DMK) by 8,795 votes (Stalin lost his own seat). Source: local `results.csv` from existing Bun scraper, cross-confirmed with MyNeta.

## AC numbering systems — three exist

| Source | Pattern for Kolathur |
|---|---|
| ECI canonical | `13` (and `S2213` in URLs, no zero-pad) |
| TN CEO Form 20 | `AC013` (zero-padded 3 digits) |
| MyNeta internal | `constituency_id=6` (their own ID, unrelated to ECI) |

We need a one-time mapping table: `ac_no → tn_ceo_pad → myneta_id`.

---

## Cross-cutting gotchas (apply to multiple sources)

- **ECI subdomains 403 default User-Agents.** Default `WebFetch` UA, default `curl` UA, and Python `requests` UA all get blocked. **Must spoof `curl/8.4.0` or a real Chrome desktop UA.** The existing `scrape.ts` already does this for `results.eci.gov.in`.
- `www.eci.gov.in` is JS-rendered (returns 6 KB skeleton) — **don't scrape it**. Use `old.eci.gov.in` for archives, `results.eci.gov.in/<slug>/` for live results.
- 404s return ~196 bytes, 200s return >10 KB on ECI — trivial to discriminate.
- **No cookies, no CAPTCHA** on `results.eci.gov.in` 200 endpoints.
- **CAPTCHA-gated:** TN CEO electoral rolls + ECI voter portal. Real blocker — see `voters` below.

---

## 1. `results/` — Current election (2026 TN Assembly)

The existing `scrape.ts` only hits surface (1); the analyser needs (2)–(4) too.

| # | Surface | URL pattern | Verified for Kolathur | Format |
|---|---|---|---|---|
| 1 | Statewise leading/trailing summary | `https://results.eci.gov.in/ResultAcGenMay2026/statewiseS22{1..12}.htm` | yes (existing scraper) | HTML table |
| 2 | Constituency-wise full results (all candidates, EVM + Postal + Total) | `.../ConstituencywiseS22{ac}.htm` | `S2213` → 200, 15 KB ✅ | HTML table |
| 3 | Round-by-round per candidate | `.../RoundwiseS22{ac}.htm` | `S2213` → 200, 174 KB ✅ (22 rounds) | HTML, one sub-table per round |
| 4 | State-level party rollup | `.../partywiseresult-S22.htm` | 200, 45 KB ✅ | HTML; also doubles as authoritative `ac_name → ac_no` lookup |

- **Range:** `{ac}` is 1..234 (no zero-pad). AC 235 → 404.
- **No JSON / XML / partner feed exists.** Tested `trends.eci.gov.in`, `api.eci.gov.in`, `/data/results.json`, `/feed.xml` — all 404 / NXDOMAIN. HTML scraping only.
- **Postal vs EVM split:** lives in `Constituencywise` — no separate page.

## 2. `form20/` — Booth-level final votes

**One source per election year, TN CEO only.** ECI does not aggregate Form 20 centrally.

- **Pattern (verified for 2021):** `https://www.elections.tn.gov.in/Form20_TNLA2021/dt{D}/AC{NNN}.pdf` where `{D}` is district number, `{NNN}` is zero-padded AC.
- **Kolathur 2021:** `https://www.elections.tn.gov.in/Form20_TNLA2021/dt2/AC013.pdf` → 200, 144 KB, 5 pages, **digital text PDF** (PDF from Excel, not scanned). Clean to parse with `pdfplumber`.
- **TN 2026 Form 20:** Likely at `https://www.elections.tn.gov.in/Form20_TNLA2026/...` — **NOT YET VERIFIED.** Could be: (a) already published with same pattern, (b) embargoed (TN historically waits weeks-to-months post-counting), (c) different URL slug. **Action: probe `Form20_TNLA2026/dt2/AC013.pdf` early. If absent, only 2021 historical Form 20 is available for the pilot until ECI/TN CEO releases 2026.**
- **Index page:** `https://www.elections.tn.gov.in/Form20_TNLA2021.aspx` — links the per-district per-AC PDFs.
- **No auth, no CAPTCHA.**

## 3. `voters/` — Electoral rolls (per polling station) ⚠️ BLOCKER

**Both portals require a CAPTCHA per download.** This is a real obstacle, not a UA issue.

- **TN CEO:** `https://www.elections.tn.gov.in/ElectoralRolls.aspx` — CAPTCHA per file.
- **ECI:** `https://voters.eci.gov.in/download-eroll?stateCode=S22` — CAPTCHA + sometimes mobile OTP.
- **Latest published:** SIR FinalRoll 2026 and FinalRoll 06-01-2025.
- **Format:** digital-text PDFs per "part" (= polling station). Voter rows: name, age, gender, EPIC number, house number.

### Polling station master list (booth count + addresses) — NOT CAPTCHA-gated

- **Chennai Corporation hosts per-AC PS list PDFs:** `https://chennaicorporation.gov.in/gcc/election/Blo_PollingStations/polling_stations/13-Kolathur/13.pdf` → 200, 528 KB ✅
- **Kolathur has ~238 polling stations.** Districts outside Chennai will have their own DEO mirrors — not yet probed.

### Decision needed from Muthu

To unblock booth-level voter data we need one of:

- **A.** Pay for a CAPTCHA-solver service (2captcha, anti-captcha — ~$1/1000 solves, so ~$0.25 for all 238 Kolathur booths, ~$50 for all-TN ~80K booths)
- **B.** Manual one-time harvest of Kolathur (238 CAPTCHAs ≈ 2 hours of clicking)
- **C.** RTI request to TN CEO for bulk roll data (slow, weeks)
- **D.** Skip voter rolls for v1 — do Form 20 + caste/religion from AC-level Census only. Booth-level caste/religion inference deferred.

## 4. `candidates/` — Affidavits + asset/criminal/education

- **Primary: MyNeta.info** — clean structured HTML, no CAPTCHA, all 234 TN ACs live for 2026.
  - AC index: `https://www.myneta.info/TamilNadu2026/index.php?action=show_candidates&constituency_id={cid}`
  - Per-candidate: `https://www.myneta.info/TamilNadu2026/candidate.php?candidate_id={cnd}`
  - Kolathur: `constituency_id=6` → 32 candidates listed
  - Stalin's candidate page: `candidate_id=70`; V. S. Babu (winner): `candidate_id=2597`
  - Fields available: party, age, education, profession, assets (movable + immovable), liabilities, criminal cases, ITR. **Address + contact NOT exposed** — only on ECI affidavit PDF.
  - Scraping difficulty: **low** — semantic HTML tables, `selectolax` / `httpx` is enough.
- **Fallback: ECI Affidavit Portal** — `https://affidavit.eci.gov.in/` is a JS-rendered Angular SPA, 403 to bot UAs, downloads via opaque token URLs. Would need Playwright. **Defer unless we need address/contact** that MyNeta doesn't expose.
- **TN State Election Commission:** `https://erolls.tn.gov.in/acwithcandidate_tnla2026/AC_List.aspx` — ASP.NET WebForms with `__doPostBack` + ViewState, no clean per-AC URL. Only gives name/party/symbol, not assets. **Skip.**
- **ADR (`adrindia.org`):** Press releases, not data. **Skip.**

## 5. `historical/` — Past TN Assembly + 2024 LS

- **Source:** `https://old.eci.gov.in/statistical-report/statistical-reports/` (note: `old.eci.gov.in`, not `www.eci.gov.in` or `results.eci.gov.in`).
- **Pattern:** `https://old.eci.gov.in/files/file/{file-id}-tamil-nadu-{year}/` — file IDs are not predictable, scrape the landing page once and cache.
- **Verified file pages (200):**
  - 2021: `.../files/file/13680-tamil-nadu-general-legislative-election-2021/`
  - 2016: `.../files/file/3473-tamil-nadu-general-legislative-election-2016/`
  - 2011: `.../files/file/3340-tamil-nadu-2011/`
- **Format:** Each file page is an IPB-style bundle — multiple PDFs + Excel attachments. The "Constituency Data Summary" XLS gives per-AC vote counts. **No round-wise data in archive** (round-wise reporting started later).
- **Granularity:** AC-level. Booth-level for past elections only via TN CEO Form 20 PDFs (e.g. `Form20_TNLA2021`).
- **Coverage:** TN every Assembly election back to 1967.
- **2024 Lok Sabha:** Live URL dead (`results.eci.gov.in/PcResultGenJune2024/*` → 404). Best route: Wayback Machine snapshots from June 2024 (slug confirmed: `PcResultGenJune2024`). Wayback CDX is rate-limited. The 2024 LS *statistical* report on `old.eci.gov.in` not yet published — ECI lags 12–18 months on stat reports.

### Better-structured alternative for historical AC-level

- **TCPD Lok Dhaba (Ashoka):** `https://lokdhaba.ashoka.edu.in/browse-data?et=AE&st=Tamil_Nadu`
  - Every TN Assembly election since 1962, AC-level, CSV download
  - Columns: constituency_no, constituency_name, candidate, sex, party, alliance, votes, vote_share, turnout, position
  - **Has SC/ST reservation flag**, no Hindu caste
  - Site is a JS SPA — either drive with Playwright OR reverse-engineer the XHR JSON endpoint OR download CSV manually once per year
  - License: academic use, attribution required (not CC)
  - **Recommendation: download TN AE 1962→2021 CSVs once, vendor them into `historical/raw/` — beats scraping ECI archive XLS individually.**

## 6. `caste/` — Caste estimates ⚠️ THIN DATA

**No structured caste-per-AC dataset exists publicly.** User has accepted unverified estimates — these are the only realistic sources:

- **Wikipedia AC pages:** Kolathur page (`/wiki/Kolathur_(state_assembly_constituency)`) — **no caste section confirmed.** Many TN AC pages have only electoral history, no demographic prose.
- **News investigations (prose, not structured):** The Hindu and Times of India occasionally publish "community equations" pieces per AC. No schema — would need LLM extraction with attribution to article URL.
- **TCPD SHRUG dataset:** `https://www.devdatalab.org/shrug` — links Census + elections at `shrid` (sub-village) level. Useful for *area-weighted* caste estimates, but indirect.
- **Census 2011 (only official):** SC % and ST % at sub-district. **In Chennai, sub-districts cross AC boundaries — many-to-many mapping**, so even SC/ST per AC requires area-weighted estimation. No OBC, no jati-level.

**For Kolathur pilot:** SC/ST flag from ECI (it's a general seat, not reserved — confirmed via candidate list — so SC=0, ST=0 for reservation), Census 2011 SC/ST % via taluk-level approximation, jati-level prose from news articles → attribute, store, don't pretend.

## 7. `religion/` — Religion estimates

- **Census 2011 — only quantitative source.** Sub-district religion table: `DDW33C-01.xlsx` (33 = TN state code) from `https://censusindia.gov.in/nada/index.php/catalog/`. TLS cert occasionally fails standard verification — fetch with `verify=False` if needed.
- Sub-district → AC: same many-to-many problem as caste in Chennai. Need area-weighted estimation.
- **Pew 2021 report:** `https://www.pewresearch.org/religion/2021/09/21/religious-composition-of-india/` — state-level only. Useful as TN-level prior.
- **Wikipedia per-AC:** No religion data for Kolathur. Most TN AC pages: same gap.
- **Booth-level religion inference:** Possible from voter-roll name analysis (surname → religion), but blocked behind the voters CAPTCHA. Resolve `voters/` first.

## 8. `alliance/` — Party → alliance mapping per year

- **Wikipedia:** `https://en.wikipedia.org/wiki/2026_Tamil_Nadu_Legislative_Assembly_election` — confirmed live. "Parties and alliances" section lists: SPA (DMK-led), AIADMK-led NDA, TVK solo, AJPK-AIPTMMK.
- **2021 equivalent:** `https://en.wikipedia.org/wiki/2021_Tamil_Nadu_Legislative_Assembly_election` — four alliances (SPA, NDA, AMMK, MNM).
- **Scraping:** Use MediaWiki REST API `https://en.wikipedia.org/api/rest_v1/page/html/{title}`. Returns clean HTML. **Easiest spike.**
- The existing `insights.ts` already has a hardcoded alliance map for 2026 — we can vendor that as the seed and let `alliance/` overwrite once scraped.

## 9. `geo/` — Geographic data

- **AC polygons:** DataMeet — `https://github.com/datameet/maps/tree/master/assembly-constituencies` — single `India_AC.shp`, CC BY 2.5 India. Caveat in README: some names/numbers wrong; verify Kolathur attribute manually. **No per-state file** — clip India shapefile to TN.
- **ECI GIS:** no public bulk export. "Know your polling station" lookup only.
- **OpenStreetMap:** TN AC relations exist but coverage patchy (mixed with revenue districts at `admin_level=6`). Use DataMeet primary, OSM fallback.
- **Booth GPS:** ❌ **not publicly published.** ECI distributes booth lists as scanned PDFs per AC. Could be OSM-inferred from school/building names — lossy. **Recommendation: drop booth map for pilot. AC polygon only.**

---

## What to build first — recommended order

Ordered by dependency and value-per-effort:

| Order | Spike | Why first / why later | Blocker? |
|---|---|---|---|
| 1 | `results.py` | No external blocker, ECI HTML scrape, expands existing scrape.ts. Phase 1 + Phase 2 in one go. | None |
| 2 | `alliance.py` | Easiest spike, MediaWiki REST API. Unblocks party-rollups in insights. | None |
| 3 | `candidates.py` | MyNeta is clean. Needs the `ac → myneta_constituency_id` mapping built once. | None |
| 4 | `form20.py` | Need to probe `Form20_TNLA2026` first; fall back to 2021 if 2026 not yet published. | Form 20 2026 may be embargoed |
| 5 | `historical.py` | Use TCPD Lok Dhaba CSVs (vendored), not ECI archive XLS. One-time manual download is fine for v1. | None |
| 6 | `geo.py` | DataMeet shapefile clip to TN. Booth GPS dropped. | None |
| 7 | `caste.py` | Thin, depends partly on `voters/`. Start with ECI reservation flag + Census taluk approximation. | partial — voters CAPTCHA |
| 8 | `religion.py` | Same as caste — Census taluk approximation first. | partial — voters CAPTCHA |
| 9 | `voters.py` | **Decision required first** on CAPTCHA strategy. | ❌ CAPTCHA gate |

---

## Open decisions (need Muthu)

1. **Voter rolls CAPTCHA strategy:** A (2captcha service), B (manual Kolathur), C (RTI), or D (skip for v1).
2. **AC 12 → 13 fix:** Roll the correction through CLAUDE.md + the huddle decision file (small follow-up, I'll do it once you confirm).
3. **Build order:** Accept the table above, or reorder?
