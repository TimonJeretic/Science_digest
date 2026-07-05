#!/usr/bin/env python3
"""
1_search_articles.py  --  Korak 1 pipeline-a: scraping + coarse filter.

Zajame znanstvene novice iz zadnjih N dni iz dveh virov:
  1. PubMed (NCBI E-utilities)  -- objavljeni clanki (vkljucno z Nature druzino)
  2. bioRxiv                    -- bio/genetika preprinti

Naredi coarse filter (brez LLM, brez kreditov):
  - odvrze clanke brez abstracta
  - odvrze corrections / errata / retractions / editorials
  - odvrze off-topic (nic zadetka na kljucne besede iz config.yaml)
  - grobo oceni: score = naslov_hits*3 + abstract_hits*1 + recency_bonus
  - deduplicira po DOI, s fallbackom na normaliziran naslov
  - vzame top MAX_CANDIDATES in zapise v candidates_YYYY-MM-DD.jsonl

Zagon:
    python 1_search_articles.py
    python 1_search_articles.py --days 3 --max 25 --email tvoj@email.com

Odvisnosti:  pip install requests pyyaml
(pyyaml je opcijski -- brez njega uporabi vgrajene privzetke)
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

try:
    import yaml  # opcijsko: za config.yaml
except ImportError:
    yaml = None


# --------------------------------------------------------------------------- #
#  Privzeta konfiguracija (prepise jo config.yaml, ce obstaja)
# --------------------------------------------------------------------------- #
DEFAULT_CONFIG = {
    "days_back": 7,                     # 3-dnevna kadenca + 1 dan buffer za indexing lag
    "max_candidates": 25,
    "email": "youremail@example.com",   # NCBI etiketa -- nastavi na svojega
    "ncbi_api_key": None,               # opcijsko: dvigne limit s 3 na 10 req/s
    "history_file": "Data/seen_history.json",  # spomin pokazanih clankov (brez ponavljanja)
    "history_days": 30,                 # koliko dni nazaj si zapomni pokazane clanke
    # Teme -> kljucne besede. Dodajaj/spreminjaj po zelji.
    "topics": {
        "bioinformatics": [
            "bioinformatics", "computational biology", "sequence analysis",
            "genome assembly", "single-cell", "sequencing pipeline",
        ],
        "genetics": [
            "genetics", "genomic", "genome-wide", "gene expression",
            "GWAS", "variant", "mutation", "allele", "heritability",
        ],
        "molecular_biology": [
            "molecular biology", "protein structure", "transcription",
            "CRISPR", "RNA-seq", "gene regulation", "epigenetic", "proteomics",
        ],
        "ai_ml": [
            "machine learning", "deep learning", "neural network",
            "transformer", "foundation model", "language model",
        ],
    },
}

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
    """Nalozi config.yaml ce obstaja, sicer vrne privzetke."""
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))  # deep copy
    p = Path(path)
    if p.exists() and yaml is not None:
        with open(p, "r", encoding="utf-8") as f:
            user = yaml.safe_load(f) or {}
        cfg.update(user)
    elif p.exists() and yaml is None:
        print("[opozorilo] config.yaml obstaja, a pyyaml ni namescen -- "
              "uporabljam privzetke (pip install pyyaml).", file=sys.stderr)
    return cfg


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
    """Bonus: novejsi clanek = vec tock (0..days_back)."""
    age = (dt.date.today() - pub_date).days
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
        "retmax": 200, "retmode": "json",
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
    time.sleep(delay)

    # 2) efetch -> XML z abstracti (en klic, vsi PMID naenkrat)
    params = {**common, "db": "pubmed", "id": ",".join(pmids),
              "rettype": "abstract", "retmode": "xml"}
    try:
        r = requests.get(f"{EUTILS}/efetch.fcgi", params=params, timeout=60)
        r.raise_for_status()
        root = ET.fromstring(r.content)
    except Exception as e:
        print(f"[PubMed] efetch napaka: {e}", file=sys.stderr)
        return []

    out = []
    for art in root.findall(".//PubmedArticle"):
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
    art["coarse_score"] = (
        t_hits * 3 + a_hits + recency_bonus(art["_pub_date"], cfg["days_back"])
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
#  Trajen spomin: brez ponavljanja med digesti
# --------------------------------------------------------------------------- #
def load_seen(cfg: dict) -> tuple[set[str], list[dict]]:
    """Nalozi zgodovino pokazanih clankov; pobrise starejse od history_days.
    Vrne (mnozica_kljucev, ocisceni_seznam_zapisov)."""
    p = Path(cfg["history_file"])
    if not p.exists():
        return set(), []
    try:
        with open(p, "r", encoding="utf-8") as f:
            hist = json.load(f)
    except Exception as e:
        print(f"[spomin] napaka pri branju ({e}) -- zacnem prazno.",
              file=sys.stderr)
        return set(), []
    cutoff = dt.date.today() - dt.timedelta(days=cfg["history_days"])
    kept = []
    for h in hist:
        try:
            if dt.date.fromisoformat(h["date"]) >= cutoff:
                kept.append(h)
        except (KeyError, ValueError):
            continue
    return {h["key"] for h in kept}, kept


def save_seen(cfg: dict, history: list[dict], emitted: list[dict]) -> None:
    """Doda danes pokazane clanke v zgodovino in shrani."""
    today = dt.date.today().isoformat()
    history.extend({"key": dedup_key(a), "date": today} for a in emitted)
    with open(cfg["history_file"], "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=0)


# --------------------------------------------------------------------------- #
#  Main
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description="Korak 1: scraping + coarse filter")
    ap.add_argument("--config", default="Data/config.yaml")
    ap.add_argument("--days", type=int)
    ap.add_argument("--max", type=int)
    ap.add_argument("--email")
    ap.add_argument("--out", default=None, help="izhodna JSONL datoteka")
    args = ap.parse_args()

    cfg = load_config(args.config)
    if args.days:
        cfg["days_back"] = args.days
    if args.max:
        cfg["max_candidates"] = args.max
    if args.email:
        cfg["email"] = args.email

    if cfg["email"] == "youremail@example.com":
        print("[opozorilo] nastavi svoj email (--email ali v config.yaml) -- "
              "NCBI to pricakuje.", file=sys.stderr)

    print(f"== Zajem zadnjih {cfg['days_back']} dni ==")
    seen_keys, history = load_seen(cfg)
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

    out_path = args.out or f"Data/candidates_{dt.date.today().isoformat()}.jsonl"
    with open(out_path, "w", encoding="utf-8") as f:
        for a in top:
            a.pop("_pub_date", None)  # interno polje, ven iz outputa
            f.write(json.dumps(a, ensure_ascii=False) + "\n")

    save_seen(cfg, history, top)  # zabelezi danes pokazane v spomin

    print(f"\n== Zapisano {len(top)} unikatnih kandidatov -> {out_path} ==")
    if len(top) < cfg["max_candidates"]:
        print(f"   (manj kot {cfg['max_candidates']} -- razsiri okno ali "
              f"kljucne besede)")


if __name__ == "__main__":
    main()
