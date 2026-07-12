#!/usr/bin/env python3
"""
1_search_articles.py  --  Korak 1 pipeline-a: scraping + coarse filter.

Zajame znanstvene novice iz zadnjih N dni iz dveh virov:
  1. PubMed (NCBI E-utilities)  -- objavljeni clanki (vkljucno z Nature druzino)
  2. bioRxiv                    -- bio/genetika preprinti

Coarse filter je namenoma SIROK -- fino relevanco naredi embedding (korak 2).
Search-termini in revije so podatki v yaml-ih, ne v tej skripti:
  - kljucne besede = 'search_terms' POZITIVNIH kategorij iz Data/categories.yaml
  - revije = tier-lista z bonusom iz Data/journals.yaml (tie-breaker)

Naredi coarse filter (brez LLM, brez kreditov):
  - odvrze clanke brez abstracta
  - odvrze corrections / errata / retractions / editorials
  - odvrze off-topic (nic zadetka na search_terms)
  - grobo oceni: score = naslov_hits*3 + abstract_hits*1 + recency + journal_bonus
  - deduplicira po DOI, s fallbackom na normaliziran naslov
  - vzame top MAX_CANDIDATES in zapise v candidates_YYYY-MM-DD.jsonl

Nastavljivi parametri (dnevi, kvote, ncbi_api_key ...) so IZKLJUCNO v
Data/config.yaml -- skripta ne nosi privzetkov. Poti do yaml-ov so strukturne
konstante spodaj.

Zagon:
    python 1_search_articles.py
    python 1_search_articles.py --email tvoj@email.com

Odvisnosti:  pip install requests pyyaml
"""

import argparse
import datetime as dt
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import requests
import yaml


# --------------------------------------------------------------------------- #
#  Strukturne poti (NISO nastavljive -- nastavljivi parametri so v config.yaml)
# --------------------------------------------------------------------------- #
CATEGORIES_FILE = Path("Data/categories.yaml")   # {ime: {definicija, search_terms}}
PREFERENCES_FILE = Path("Data/preferences.yaml")  # uteži kategorij (za izbor pozitivnih)
JOURNALS_FILE = Path("Data/journals.yaml")        # tier-lista revij (tie-breaker bonus)
HISTORY_FILE = Path("Data/seen_history.json")     # spomin pokazanih clankov (brez ponavljanja)

# PubMed publication types, ki jih odvrzemo (smeti za povzemanje)
JUNK_PUB_TYPES = {
    "Published Erratum", "Comment", "Editorial", "Retraction of Publication",
    "Retracted Publication", "Correction", "Expression of Concern",
}

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
BIORXIV = "https://api.biorxiv.org/details/biorxiv"


# --------------------------------------------------------------------------- #
#  Pomozne funkcije
# --------------------------------------------------------------------------- #
def load_config(path: str) -> dict:
    """Edini vir nastavljivih parametrov (dnevi, kvote, email, ncbi_api_key ...).
    Obvezen -- skripta ne nosi privzetkov."""
    p = Path(path)
    if not p.exists():
        sys.exit(f"[napaka] ni {p} -- kopiraj Data_example/config.example.yaml.")
    with open(p, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_search_topics() -> dict:
    """Zgradi {kategorija: search_terms} iz categories.yaml, samo za POZITIVNE preference.

    Vsi domenski podatki so v categories.yaml ({ime: {definicija, search_terms}}). Iscemo
    le kategorije, ki jih uporabnik zeli (preferences.yaml > 0) -- averzij ne vlecemo v bazen.
    Fallback: ce ni preferenc ali nic pozitivnih, vzemi vse kategorije.
    """
    if not CATEGORIES_FILE.exists():
        sys.exit(f"[napaka] ni {CATEGORIES_FILE} -- kopiraj Data_example/categories.example.yaml.")
    categories = yaml.safe_load(open(CATEGORIES_FILE, encoding="utf-8")) or {}

    prefs = {}
    if PREFERENCES_FILE.exists():
        prefs = yaml.safe_load(open(PREFERENCES_FILE, encoding="utf-8")) or {}

    # samo prave kategorije (dict z 'definicija'); preskoci npr. 'Case_studies' (few-shot seznam)
    cat_names = [c for c, e in categories.items() if isinstance(e, dict) and "definicija" in e]
    wanted = [c for c in cat_names if float(prefs.get(c, 0.0)) > 0]
    if not wanted:                       # brez (pozitivnih) preferenc -> vse kategorije
        wanted = cat_names

    topics = {}
    for c in wanted:
        terms = (categories[c] or {}).get("search_terms") or []
        if terms:
            topics[c] = terms
    if not topics:
        sys.exit("[napaka] nobena kategorija nima 'search_terms' -- preveri categories.yaml.")
    return topics


def load_journal_bonus() -> list[tuple[str, int]]:
    """Iz journals.yaml zgradi seznam (needle_lower, bonus), urejen od NAJDALJSEGA needla.

    Ujemanje po podnizu z longest-match-wins (gl. journal_bonus). Vrednosti iz mape 'bonus'
    (tier -> tocke). Brez datoteke: prazen seznam (revija ne vpliva). Zaznamke '...' odrezemo.
    """
    if not JOURNALS_FILE.exists():
        return []
    data = yaml.safe_load(open(JOURNALS_FILE, encoding="utf-8")) or {}
    bonus_map = data.get("bonus", {})
    tiers = data.get("tiers", {})
    pairs: list[tuple[str, int]] = []
    for tier, names in tiers.items():
        b = int(bonus_map.get(tier, 0))
        for name in (names or []):
            needle = str(name).replace("...", "").strip().lower()
            if needle:
                pairs.append((needle, b))
    pairs.sort(key=lambda p: len(p[0]), reverse=True)   # najdaljsi needle prvi
    return pairs


def journal_bonus(journal: str, pairs: list[tuple[str, int]]) -> int:
    """Longest-match-wins: prvi (najdaljsi) needle, ki je podniz imena revije. Sicer 0."""
    jl = (journal or "").lower()
    for needle, b in pairs:            # pairs so ze urejeni po dolzini padajoce
        if needle and needle in jl:
            return b
    return 0


def normalize_title(title: str) -> str:
    """Normaliziran naslov za dedup fallback (male crke, brez lociil)."""
    return re.sub(r"[^a-z0-9]", "", title.lower())


def keyword_stats(text: str, topics: dict) -> tuple[int, set[str]]:
    """Vrne (stevilo_zadetkov, mnozica_ujemajocih_tem) za dani tekst."""
    tl = text.lower()
    total = 0
    matched = set()
    for topic, kws in topics.items():
        for kw in kws:
            if kw.lower() in tl:
                total += 1
                matched.add(topic)
    return total, matched


def first_author(authors: str) -> str:
    """'Smith J; Doe A; ...' -> 'Smith J et al.'"""
    if not authors:
        return ""
    parts = re.split(r"[;,]", authors)
    lead = parts[0].strip()
    return f"{lead} et al." if len(parts) > 1 else lead


def recency_bonus(pub_date: dt.date, days_back: int) -> int:
    """Bonus: novejsi clanek = vec tock (0..days_back+1).

    'age' clampamo na >=0: PubMed lahko vrne prihodnji print-datum (ahead-of-print),
    kar bi brez tega dalo napihnjen bonus > danasnjega clanka.
    """
    age = max(0, (dt.date.today() - pub_date).days)
    return max(0, days_back - age + 1)


# --------------------------------------------------------------------------- #
#  Vir 1: PubMed
# --------------------------------------------------------------------------- #
def build_pubmed_term(topics: dict) -> str:
    """Zgradi PubMed query: vse kljucne besede OR, omejeno na naslov/abstract."""
    kws = {kw for lst in topics.values() for kw in lst}
    clauses = [f'"{kw}"[Title/Abstract]' for kw in sorted(kws)]
    return " OR ".join(clauses)


def fetch_pubmed(cfg: dict) -> list[dict]:
    days = cfg["days_back"]
    term = build_pubmed_term(cfg["topics"])
    delay = 0.11 if cfg.get("ncbi_api_key") else 0.34  # rate limit

    common = {"tool": "science-digest", "email": cfg["email"]}
    if cfg.get("ncbi_api_key"):
        common["api_key"] = cfg["ncbi_api_key"]

    # 1) esearch -> seznam PMID
    params = {
        **common, "db": "pubmed", "term": term,
        "reldate": days, "datetype": "pdat",
        "retmax": cfg["retmax"], "retmode": "json",
    }
    try:
        r = requests.get(f"{EUTILS}/esearch.fcgi", params=params, timeout=30)
        r.raise_for_status()
        pmids = r.json().get("esearchresult", {}).get("idlist", [])
    except Exception as e:
        print(f"[PubMed] esearch napaka: {e}", file=sys.stderr)
        return []

    if not pmids:
        print("[PubMed] ni zadetkov v oknu.")
        return []
    print(f"[PubMed] najdenih {len(pmids)} PMID -> nalagam abstracte...")

    # 2) efetch -> XML z abstracti. PMID-je posiljamo v paketih prek POST
    #    (dolg GET URL bi presegel NCBI limit -> 414 Request-URI Too Long).
    articles = []
    for i in range(0, len(pmids), 200):
        time.sleep(delay)
        chunk = pmids[i:i + 200]
        data = {**common, "db": "pubmed", "id": ",".join(chunk),
                "rettype": "abstract", "retmode": "xml"}
        try:
            r = requests.post(f"{EUTILS}/efetch.fcgi", data=data, timeout=60)
            r.raise_for_status()
            articles.extend(ET.fromstring(r.content).findall(".//PubmedArticle"))
        except Exception as e:
            print(f"[PubMed] efetch napaka (paket {i}-{i + len(chunk)}): {e}",
                  file=sys.stderr)

    out = []
    for art in articles:
        pmid = art.findtext(".//PMID", default="")
        title = " ".join((art.findtext(".//ArticleTitle") or "").split())

        # abstract (lahko vec oznacenih delov)
        abstract = " ".join(
            "".join(node.itertext()).strip()
            for node in art.findall(".//Abstract/AbstractText")
        ).strip()

        # publication types -> filter smeti
        ptypes = {pt.text for pt in art.findall(".//PublicationType") if pt.text}
        if ptypes & JUNK_PUB_TYPES:
            continue

        # avtorji
        authors = "; ".join(
            f"{a.findtext('LastName','')} {a.findtext('Initials','')}".strip()
            for a in art.findall(".//Author") if a.findtext("LastName")
        )

        # DOI (dve moznsti lokaciji)
        doi = ""
        for aid in art.findall(".//ArticleId"):
            if aid.get("IdType") == "doi":
                doi = (aid.text or "").strip().lower()
        if not doi:
            for eid in art.findall(".//ELocationID"):
                if eid.get("EIdType") == "doi":
                    doi = (eid.text or "").strip().lower()

        # ime revije (za journal tie-breaker); polni naslov, fallback ISO okrajsava
        journal = (art.findtext(".//Journal/Title")
                   or art.findtext(".//Journal/ISOAbbreviation") or "").strip()

        # datum
        y = art.findtext(".//PubDate/Year")
        m = art.findtext(".//PubDate/Month")
        d = art.findtext(".//PubDate/Day")
        pub = parse_pub_date(y, m, d)

        out.append({
            "id": f"pubmed:{pmid}",
            "title": title,
            "authors": first_author(authors),
            "source": "pubmed",
            "journal": journal,
            "date": pub.isoformat(),
            "doi": doi,
            "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
            "abstract": abstract,
            "_pub_date": pub,
        })
    print(f"[PubMed] po filtru pub-type ostalo {len(out)}.")
    return out


MONTHS = {m: i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
     "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], start=1)}


def parse_pub_date(y, m, d) -> dt.date:
    """Robustno sestavi datum iz PubMed polj (marsikaj je lahko manjkajoce)."""
    try:
        year = int(y)
    except (TypeError, ValueError):
        return dt.date.today()
    month = 1
    if m:
        month = MONTHS.get(m[:3], None) or (int(m) if m.isdigit() else 1)
    day = int(d) if d and d.isdigit() else 1
    try:
        return dt.date(year, month, day)
    except ValueError:
        return dt.date(year, month, 1)


# --------------------------------------------------------------------------- #
#  Vir 2: bioRxiv
# --------------------------------------------------------------------------- #
def fetch_biorxiv(cfg: dict) -> list[dict]:
    days = cfg["days_back"]
    end = dt.date.today()
    start = end - dt.timedelta(days=days)
    topics = cfg["topics"]

    collected = []
    cursor = 0
    for _ in range(50):  # varnostna kapica na strani (50*100 = 5000)
        url = f"{BIORXIV}/{start.isoformat()}/{end.isoformat()}/{cursor}"
        try:
            r = requests.get(url, timeout=30)
            r.raise_for_status()
            data = r.json()
        except Exception as e:
            print(f"[bioRxiv] napaka: {e}", file=sys.stderr)
            break
        batch = data.get("collection", [])
        collected.extend(batch)
        total = int((data.get("messages") or [{}])[0].get("total", 0))
        cursor += 100
        if cursor >= total or not batch:
            break
        time.sleep(0.2)

    print(f"[bioRxiv] surovih preprintov v oknu: {len(collected)}")

    out = []
    for p in collected:
        abstract = (p.get("abstract") or "").strip()
        if not abstract:
            continue
        title = " ".join((p.get("title") or "").split())
        # lokalni topic filter (bioRxiv details vrne vse kategorije)
        hits, _ = keyword_stats(f"{title} {abstract}", topics)
        if hits == 0:
            continue
        doi = (p.get("doi") or "").strip().lower()
        try:
            pub = dt.date.fromisoformat(p.get("date"))
        except (TypeError, ValueError):
            pub = dt.date.today()
        out.append({
            "id": f"biorxiv:{doi}",
            "title": title,
            "authors": first_author(p.get("authors", "")),
            "source": "biorxiv",
            "journal": "bioRxiv",
            "date": pub.isoformat(),
            "doi": doi,
            "url": f"https://doi.org/{doi}" if doi else "",
            "abstract": abstract,
            "_pub_date": pub,
        })
    print(f"[bioRxiv] po topic filtru ostalo {len(out)}.")
    return out


# --------------------------------------------------------------------------- #
#  Coarse score + dedup + izbor
# --------------------------------------------------------------------------- #
def score_and_tag(art: dict, cfg: dict) -> bool:
    """Doda coarse_score + matched_topics. Vrne False ce off-topic (odvrzi)."""
    topics = cfg["topics"]
    if not art["abstract"]:
        return False
    t_hits, t_topics = keyword_stats(art["title"], topics)
    a_hits, a_topics = keyword_stats(art["abstract"], topics)
    if t_hits + a_hits == 0:
        return False
    jb = journal_bonus(art.get("journal", ""), cfg.get("_journal_pairs", []))
    art["journal_bonus"] = jb
    art["coarse_score"] = (
        t_hits * 3 + a_hits + recency_bonus(art["_pub_date"], cfg["days_back"]) + jb
    )
    art["matched_topics"] = sorted(t_topics | a_topics)
    return True


def dedup_key(art: dict) -> str:
    """Stabilen kljuc za dedup: DOI, fallback normaliziran naslov."""
    return art["doi"] if art["doi"] else "title:" + normalize_title(art["title"])


def dedup(arts: list[dict]) -> list[dict]:
    """Znotraj runa: po dedup_key. Obdrzi zapis z visjim score."""
    seen: dict[str, dict] = {}
    for a in arts:
        key = dedup_key(a)
        if key not in seen or a["coarse_score"] > seen[key]["coarse_score"]:
            seen[key] = a
    return list(seen.values())


# --------------------------------------------------------------------------- #
#  Trajen spomin: brez ponavljanja med digesti  (samo BRANJE)
# --------------------------------------------------------------------------- #
#  Ta korak v seen_history NE pise -- to naredi korak [2] (2_embed_filter.py),
#  ki vanj zabelezi le izbranih 30 (kar je res slo naprej). Tu memory samo
#  beremo, da ze obdelanih clankov ne ponovimo; ne-izbrani kandidati tako v
#  14-dnevnem oknu dobijo "drugo sanso".
# --------------------------------------------------------------------------- #
def load_seen(cfg: dict) -> set[str]:
    """Nalozi kljuce ze obdelanih clankov (znotraj history_days). Vrne mnozico kljucev."""
    if not HISTORY_FILE.exists():
        return set()
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            hist = json.load(f)
    except Exception as e:
        print(f"[spomin] napaka pri branju ({e}) -- zacnem prazno.",
              file=sys.stderr)
        return set()
    cutoff = dt.date.today() - dt.timedelta(days=cfg["history_days"])
    kept = set()
    for h in hist:
        try:
            if dt.date.fromisoformat(h["date"]) >= cutoff:
                kept.add(h["key"])
        except (KeyError, ValueError):
            continue
    return kept


# --------------------------------------------------------------------------- #
#  Main
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description="Korak 1: scraping + coarse filter")
    ap.add_argument("--config", default="Data/config.yaml")
    ap.add_argument("--email", help="prepise email iz configa (NCBI etiketa)")
    ap.add_argument("--out", default=None, help="izhodna JSONL datoteka")
    args = ap.parse_args()

    # Nastavljivi parametri IZKLJUCNO iz configa; --email je edini CLI prepis (identiteta).
    cfg = load_config(args.config)
    if args.email:
        cfg["email"] = args.email

    if not cfg.get("email") or "youremail@" in cfg["email"]:
        print("[opozorilo] nastavi svoj email (v config.yaml ali --email) -- "
              "NCBI to pricakuje.", file=sys.stderr)

    # domenski podatki iz yaml-ov (skripta sama ne nosi kljucnih besed / revij)
    cfg["topics"] = load_search_topics()
    cfg["_journal_pairs"] = load_journal_bonus()
    print(f"[config] {len(cfg['topics'])} kategorij v poizvedbi, "
          f"{len(cfg['_journal_pairs'])} revij v tier-listi.")

    print(f"== Zajem zadnjih {cfg['days_back']} dni ==")
    seen_keys = load_seen(cfg)
    print(f"[spomin] {len(seen_keys)} clankov v zgodovini (zadnjih "
          f"{cfg['history_days']} dni) -- teh ne ponavljam.")

    articles = fetch_pubmed(cfg) + fetch_biorxiv(cfg)

    scored = [a for a in articles if score_and_tag(a, cfg)]
    unique = dedup(scored)

    # izloci ze pokazane (brez ponavljanja med digesti)
    before = len(unique)
    unique = [a for a in unique if dedup_key(a) not in seen_keys]
    print(f"[spomin] izlocenih {before - len(unique)} ze pokazanih.")

    unique.sort(key=lambda a: a["coarse_score"], reverse=True)
    top = unique[: cfg["max_candidates"]]

    out_path = args.out or f"Data/Temp/candidates_{dt.date.today().isoformat()}.jsonl"
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        for a in top:
            a.pop("_pub_date", None)  # interno polje, ven iz outputa
            f.write(json.dumps(a, ensure_ascii=False) + "\n")

    # V seen_history NE pisemo -- to naredi korak [2] za izbranih 30.

    print(f"\n== Zapisano {len(top)} unikatnih kandidatov -> {out_path} ==")
    if len(top) < cfg["max_candidates"]:
        print(f"   (manj kot {cfg['max_candidates']} -- razsiri okno ali "
              f"kljucne besede)")


if __name__ == "__main__":
    main()
