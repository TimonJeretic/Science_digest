#!/usr/bin/env python3
"""
2_embed_filter.py  --  Korak [2] pipeline-a: embedding + izbor top 30 (SPECTER2).

Brez LLM, brez kreditov -- samo lokalni model (CPU).

Kaj dela:
  1. prebere candidates_YYYY-MM-DD.jsonl (~400 clankov, izhod koraka [1]);
  2. vsakemu izracuna 768-dim SPECTER2 (proximity) embedding (s cache-om);
  3. cosine podobnost vs preference_embedding.json -> oceni relevanco vsakega;
  4. IZBERE top N (privzeto shortlist_size=30);
  5. teh 30 zapise v seen_history.json (memory) -- kar je res slo naprej;
  6. zapise shortlist_YYYY-MM-DD.jsonl (30 clankov + embedding + embedding_score).

Delitev dela:
  - korak [1] memory samo BERE (izloci ze obdelane); tu jo edini PISEMO (30 izbranih).
  - fine relevanco naredi SPECTER2 tukaj; korak [3] (rating) dela kategorialne ocene.

Preference embedding (centroid vsseckov) mora obstajati:
    python Pipeline/embedding.py --bootstrap        # cold-start iz categories+preferences

Vhod:   Data/Temp/candidates_YYYY-MM-DD.jsonl
Izhod:  Data/Temp/shortlist_YYYY-MM-DD.jsonl   +   append v Data/seen_history.json

Zagon:
    python Pipeline/2_embed_filter.py
    python Pipeline/2_embed_filter.py --in Data/Temp/candidates_2026-07-10.jsonl --top 30

Odvisnosti: torch, transformers, adapters, numpy, pyyaml  (conda env `science_digest`).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import numpy as np

# embedding.py lezi v isti mapi (Pipeline/); dodaj jo na pot za import.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import embedding  # noqa: E402

CONFIG_FILE = Path("Data/config.yaml")
HISTORY_FILE = Path("Data/seen_history.json")
DEFAULT_SHORTLIST = 30       # fallback, ce ni v config.yaml
DEFAULT_HISTORY_DAYS = 30


# --------------------------------------------------------------------------- #
#  I/O pomozne
# --------------------------------------------------------------------------- #
def load_config() -> dict:
    """Prebere config.yaml (opcijsko) za shortlist_size / history_days. Brez -> {}."""
    if not CONFIG_FILE.exists():
        return {}
    try:
        import yaml
        return yaml.safe_load(open(CONFIG_FILE, encoding="utf-8")) or {}
    except ImportError:
        print("[opozorilo] pyyaml manjka -- uporabim privzetke.", file=sys.stderr)
        return {}


def load_candidates(path: Path) -> list[dict]:
    """Prebere JSONL kandidatov; preskoci prazne/pokvarjene vrstice."""
    if not path.exists():
        sys.exit(f"[napaka] ni {path} -- najprej pozeni korak [1] (1_search_articles.py).")
    arts = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                arts.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return arts


def add_to_seen(keys_today: list[str], history_days: int) -> int:
    """Nalozi seen_history, obrezi na okno (history_days), doda danasnje kljuce, shrani.

    Format: [{"key": ..., "date": "YYYY-MM-DD"}, ...]. Vrne stevilo zapisov po zapisu.
    (Korak [1] to datoteko samo bere; tu jo edini pisemo.)
    """
    today = dt.date.today()
    hist: list[dict] = []
    if HISTORY_FILE.exists():
        try:
            hist = json.load(open(HISTORY_FILE, encoding="utf-8"))
        except Exception as e:
            print(f"[spomin] napaka pri branju ({e}) -- zacnem prazno.", file=sys.stderr)

    cutoff = today - dt.timedelta(days=history_days)
    kept, existing = [], set()
    for h in hist:                                   # obdrzi le zapise znotraj okna
        try:
            if dt.date.fromisoformat(h["date"]) >= cutoff:
                kept.append(h)
                existing.add(h["key"])
        except (KeyError, ValueError):
            continue

    today_s = today.isoformat()
    for k in keys_today:                             # dodaj danasnjih 30 (brez podvojb)
        if k not in existing:
            kept.append({"key": k, "date": today_s})
            existing.add(k)

    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    json.dump(kept, open(HISTORY_FILE, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    return len(kept)


# --------------------------------------------------------------------------- #
#  Main
# --------------------------------------------------------------------------- #
def main():
    today = dt.date.today().isoformat()
    ap = argparse.ArgumentParser(description="Korak [2]: SPECTER2 embedding + izbor top 30.")
    ap.add_argument("--in", dest="inp", default=f"Data/Temp/candidates_{today}.jsonl",
                    help="vhodni candidates_*.jsonl (privzeto danasnji)")
    ap.add_argument("--out", default=None,
                    help="izhodni shortlist_*.jsonl (privzeto shortlist_DATE.jsonl ob vhodu)")
    ap.add_argument("--top", type=int, default=None,
                    help="koliko clankov obdrzati (prepise shortlist_size iz config.yaml)")
    ap.add_argument("--no-cache", action="store_true",
                    help="ne beri/pisi embedding_cache.jsonl (vse preracunaj)")
    ap.add_argument("--no-memory", action="store_true",
                    help="ne pisi v seen_history (za teste)")
    args = ap.parse_args()

    cfg = load_config()
    shortlist_size = args.top or int(cfg.get("shortlist_size", DEFAULT_SHORTLIST))
    history_days = int(cfg.get("history_days", DEFAULT_HISTORY_DAYS))

    inp = Path(args.inp)
    arts = load_candidates(inp)
    if not arts:
        sys.exit(f"[napaka] {inp} je prazen -- ni kandidatov.")

    pref = embedding.load_preference()
    if pref is None:
        sys.exit("[napaka] ni Data/preference_embedding.json -- zazeni: "
                 "python Pipeline/embedding.py --bootstrap")

    use_cache = not args.no_cache
    n_cached = 0
    if use_cache:
        cache = embedding.load_cache()
        n_cached = sum(1 for a in arts if embedding.article_key(a) in cache)
    print(f"[embed] {len(arts)} kandidatov  |  v cache-u {n_cached}, "
          f"za izracun {len(arts) - n_cached}  (model: {embedding.MODEL_TAG})")

    # 1) embed vseh (prvi klic nalozi model ~440 MB)
    key2emb = embedding.embed_articles(arts, use_cache=use_cache)

    # 2) cosine vs preference_embedding -> ocena relevantnosti
    mat = np.vstack([key2emb[embedding.article_key(a)] for a in arts])
    scores = embedding.cosine_scores(pref, mat)
    for a, s in zip(arts, scores):
        a["embedding_score"] = round(float(s), 6)

    # 3) sort padajoce + izberi top N
    arts.sort(key=lambda a: a["embedding_score"], reverse=True)
    top = arts[:shortlist_size]

    # embedding pripnemo LE izbranim (substrat za ucenje v koraku [6]; 30x768 je majhno)
    for a in top:
        a["embedding"] = [round(float(x), 6) for x in key2emb[embedding.article_key(a)]]

    if top:
        print(f"[izbor] top {len(top)}: cosine {top[0]['embedding_score']:.3f} "
              f"(najboljsi) .. {top[-1]['embedding_score']:.3f} (mejni); "
              f"odrezanih {len(arts) - len(top)}")

    # 4) zapisi shortlist
    out_path = Path(args.out) if args.out else inp.with_name(f"shortlist_{today}.jsonl")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        for a in top:
            f.write(json.dumps(a, ensure_ascii=False) + "\n")
    print(f"== Zapisano {len(top)} izbranih -> {out_path} ==")

    # 5) memory: zabelezi izbranih 30 v seen_history (edini pisec te datoteke)
    if args.no_memory:
        print("[spomin] --no-memory: seen_history nespremenjen.")
    else:
        total = add_to_seen([embedding.article_key(a) for a in top], history_days)
        print(f"[spomin] +{len(top)} v seen_history (skupaj {total}, okno {history_days} dni).")


if __name__ == "__main__":
    main()
