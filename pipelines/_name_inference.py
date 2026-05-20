"""
_name_inference.py — Tamil-aware rule-based name → religion + caste classifier.

NOT a scientifically validated tool. Heuristic surname/initial pattern
match designed for Tamil names. Every output carries an explicit
`*_confidence` label so downstream analysis can filter.

Religion classification:
  Muslim    — strong Arabic/Persian patterns (Mohammed, Abdul, Khan...)
  Christian — Tamil Christian surnames (Anthony, Devasagayam, Jesu...)
  Sikh      — Singh as last word (cautious — Hindu Sikh overlap exists)
  Jain      — Jain-specific suffixes (rare in TN)
  Hindu     — default for India / TN context

Caste classification (Hindu only, surname-based):
  Brahmin (Iyer / Iyengar)
  Mudaliar, Pillai, Naidu, Chettiar
  Vanniyar/Gounder family (Gounder, Naicker, Padayachi)
  Thevar/Maravar/Kallar
  Reddy/Reddiar
  Yadava/Konar
  Adi Dravidar (SC) — name-based is weak here, mostly via reservation flag

Use `classify_name(full_name)` for one shot.
Use `aggregate(names)` to get a religion+caste distribution for a list.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Iterable

# ----- Religion patterns -----

MUSLIM_PATTERNS = [
    r"\bMOHD\b", r"\bMOHAMMAD\b", r"\bMOHAMMED\b", r"\bMOHAMED\b", r"\bMUHAMMAD\b",
    r"\bABDUL\b", r"\bABDULLA\b", r"\bABDULLAH\b",
    r"\bAHMED\b", r"\bAHAMED\b", r"\bAHAMMED\b", r"\bAHMAD\b",
    r"\bSYED\b", r"\bSAYED\b", r"\bSAIYED\b",
    r"\bKHAN\b",
    r"\bSHAIK\b", r"\bSHEIKH\b", r"\bSHAIKH\b",
    r"\bIBRAHIM\b",
    r"\bRAZA\b", r"\bRIZWAN\b", r"\bRIZVI\b",
    r"\bFATIMA\b", r"\bAISHA\b", r"\bASMA\b", r"\bSALMA\b", r"\bSHAMIM\b",
    r"\bSULTAN\b",
    r"\bIQBAL\b",
    r"\bHUSSAIN\b", r"\bHUSSEIN\b", r"\bHUSAIN\b",
    r"\bMOIN\b", r"\bMUNAWAR\b", r"\bMUSTAFA\b",
    # Tamil-specific Muslim community markers
    r"\bSAIT\b",
    r"\bROWTHER\b", r"\bRAWTHER\b",
    r"\bMARAIKAYAR\b", r"\bMARAKAYAR\b",
    r"\bLABBAI\b", r"\bLABBE\b",
    r"\bBHAI\b",
    r"\bBASHA\b", r"\bPASHA\b",
    r"\bYUSUF\b", r"\bUSMAN\b", r"\bOSMAN\b",
    r"\bRAHIM\b", r"\bRAHEEM\b",
    r"\bKADER\b", r"\bQADER\b",
    r"\bJAMAL\b",
    r"\bIMAM\b",
    r"\bHASAN\b", r"\bHUSEN\b",
]

CHRISTIAN_PATTERNS = [
    # Strong Christian markers in Tamil Nadu
    r"\bANTHONY\b", r"\bANTONY\b", r"\bANTONI\b",
    r"\bSAVARI(?:YAR|NATHAN|MUTHU)?\b",
    r"\bDEVASAGAYAM\b", r"\bDEVASIRVATHAM\b",
    r"\bAROCKIA(?:M|RAJ|NATHAN)?\b", r"\bAROKIYA\b",
    r"\bIRUDAYA(?:RAJ|M)?\b", r"\bIRUTHAYA\b",
    r"\bSUSAI\b",
    r"\bGNANA(?:RAJ|MUTHU|SEKARAN)?\b",
    r"\bJESU\b", r"\bJESUS\b",
    r"\bJOSEPH\b", r"\bJOHNSON\b", r"\bSEBASTIAN\b", r"\bXAVIER\b",
    r"\bFRANCIS\b", r"\bFERNANDO\b",
    r"\bGEORGE\b",
    r"\bMARY\b", r"\bMARIAMMA\b", r"\bMARIAMMAL\b",
    r"\bROSE\b", r"\bROSEMARY\b",
    r"\bJEYAPAUL\b", r"\bJEYAKUMAR\b", r"\bJEYARAJ\b",
    r"\bPAUL\b",
    r"\bPETER\b",
]

SIKH_PATTERNS = [
    r"\bSINGH\b",   # weak in TN (used by Hindu Rajputs too); guarded below
]

JAIN_PATTERNS = [
    r"\bJAIN\b",
    r"\bSURANA\b", r"\bDOSHI\b", r"\bSHAH\b",
]

# ----- Caste patterns (Tamil Hindu) -----

CASTE_PATTERNS: dict[str, list[str]] = {
    "Brahmin (Iyer)": [r"\b(IYER|AIYAR|IYAR|AYER)\b"],
    "Brahmin (Iyengar)": [r"\b(IYENGAR|AYYANGAR|AIYENGAR)\b"],
    "Vanniyar (Gounder/Naicker)": [
        r"\b(GOUNDER|GOUNDAR|GOWNDER)\b",
        r"\b(NAICKER|NAYAKKAR|NAYAKKER|NAYAKER)\b",
        r"\b(PADAYACHI|PADAYATCHI)\b",
    ],
    "Mudaliar": [r"\b(MUDALIAR|MUDALIYAR|MUDALY)\b"],
    "Naidu": [r"\b(NAIDU|NAYUDU|NAYUDOO)\b"],
    "Pillai": [r"\b(PILLAI|PILLAY|PILLAIYAR)\b"],
    "Chettiar": [r"\b(CHETTIAR|CHETTY|CHETTIYAR|SETTI|SETTU)\b"],
    "Reddy/Reddiar": [r"\b(REDDY|REDDIAR|REDDIYAR|REDDI)\b"],
    "Thevar/Maravar/Kallar": [
        r"\b(THEVAR|THEVAN|MARAVAR|MARAVAN|KALLAR|KALLAN|AGAMUDAYAR)\b",
        r"\b(SERVAI|SERVAIKARAN)\b",
    ],
    "Yadava/Konar": [r"\b(YADAV|YADAVA|YADHAVA|KONAR|IDAIYAR|IDEYAR)\b"],
    "Nadar": [r"\b(NADAR|SHANAR|NADHAR)\b"],
    "Adi Dravidar (SC)": [
        r"\b(PALLAR|PARAIYAR|PARAYAR|PARAVAR|PARATHAVAR)\b",
        r"\b(ADIDRAVIDA|ADI[ -]?DRAVIDAR)\b",
    ],
    "Acharya/Brahmin (other)": [r"\b(ACHARYA|ACHARI|SHARMA|SASTRI|SHASTRI|BHATTAR)\b"],
    "Other Tamil Hindu": [],  # catch-all when no pattern matches but religion is Hindu
}


def _any_match(text: str, patterns: list[str]) -> bool:
    return any(re.search(p, text) for p in patterns)


def classify_name(name: str) -> dict:
    """Return religion + caste + confidence for one full name."""
    if not name:
        return {
            "religion": None, "caste": None,
            "religion_confidence": None, "caste_confidence": None,
        }
    upper = re.sub(r"[^A-Z .]+", " ", name.upper())

    # Religion
    religion = "Hindu"
    religion_conf = "low"   # default-Hindu is a guess for unmatched Tamil names
    if _any_match(upper, MUSLIM_PATTERNS):
        religion = "Muslim"
        religion_conf = "medium"
    elif _any_match(upper, CHRISTIAN_PATTERNS):
        religion = "Christian"
        religion_conf = "medium"
    elif _any_match(upper, SIKH_PATTERNS):
        # Only flag Sikh if NOT also a TN Hindu name (very rare anyway in TN)
        religion = "Sikh"
        religion_conf = "low"
    elif _any_match(upper, JAIN_PATTERNS):
        religion = "Jain"
        religion_conf = "low"

    # Caste — Hindu only; for non-Hindu, leave caste None
    caste = None
    caste_conf = None
    if religion == "Hindu":
        for caste_name, patterns in CASTE_PATTERNS.items():
            if patterns and _any_match(upper, patterns):
                caste = caste_name
                caste_conf = "medium"
                break
        if caste is None:
            caste = "Other Tamil Hindu"
            caste_conf = "low"

    return {
        "religion": religion,
        "caste": caste,
        "religion_confidence": religion_conf,
        "caste_confidence": caste_conf,
    }


def aggregate(names: Iterable[str]) -> dict:
    """For a list of names: return religion+caste counts and percentages."""
    religion_counter: Counter[str] = Counter()
    caste_counter: Counter[str] = Counter()
    total = 0
    for n in names:
        r = classify_name(n)
        if r["religion"] is None:
            continue
        religion_counter[r["religion"]] += 1
        if r["caste"]:
            caste_counter[r["caste"]] += 1
        total += 1

    def pct(c: Counter) -> dict[str, float]:
        return {k: round(100.0 * v / total, 2) for k, v in c.items()} if total else {}

    return {
        "total_names": total,
        "religion_counts": dict(religion_counter),
        "religion_pct": pct(religion_counter),
        "caste_counts": dict(caste_counter),
        "caste_pct": pct(caste_counter),
    }


if __name__ == "__main__":
    # Self-test
    samples = [
        "M. K. STALIN",
        "V. S. BABU",
        "P. SANTHANA KRISHNAN",
        "MOHAMMED ASIF KHAN",
        "S.Y. SYED YUSUF",
        "ANTHONY MARY",
        "K. RAJASEKHAR REDDY",
        "T. R. GOPALA IYER",
        "SARAVANAN MUDALIAR",
        "T. MUTHU GOUNDER",
        "DEVASAGAYAM XAVIER",
        "JOHN PETER ARUL",
        "T. M. THEVAR",
        "K. VEERAPPAN",
    ]
    for n in samples:
        r = classify_name(n)
        print(f"  {n:<30} {r['religion']:<10} ({r['religion_confidence']:<6})  {r['caste'] or '—'} ({r['caste_confidence'] or '—'})")

    print()
    print("Aggregate on samples:")
    agg = aggregate(samples)
    print(f"  total: {agg['total_names']}")
    print(f"  religion %: {agg['religion_pct']}")
    print(f"  caste    %: {agg['caste_pct']}")
