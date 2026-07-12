#!/usr/bin/env python3
"""Vmesni računski korak: izberi top M člankov po ujemanju s preferencami.

Vhod: seznam člankov, vsak = objekt z metapodatki + polje "vector":
    [ {"title": "...", "abstract": "...", "vector": {"CRISPR": 1, "ML": 3, ...}}, ... ]
  Sprejme JSON seznam ALI JSONL (ena vrstica = en članek) -- 3_rate_articles.py
  zapiše JSONL, zato je vhod tu tolerantno prebran v obeh oblikah.
Stanje: preferences.yaml (ploska preslikava {tema: vrednost}).

Za vsak članek izračuna MRSD (root-mean-square deviation) med njegovim vektorjem
in preferenčnim vektorjem, čez UNIJO tem (manjkajoča tema šteje 0):

    MRSD = sqrt( mean_t( (article[t] - pref[t])^2 ) )

Manjši MRSD = boljše ujemanje. Vrne top M člankov (urejeno naraščajoče),
vsakemu doda polje "mrsd".

Uporaba:  python Pipeline/4_article_selection.py rated.jsonl --top 10 --out selected.json
          python Pipeline/4_article_selection.py rated.json  --top 10 > selected.json
"""
import argparse
import json
import math
import sys

import yaml

PREFS = "Data/preferences.yaml"
TOP_DEFAULT = 10


def load_articles(path):
    """Preberi članke iz JSON seznama ALI JSONL (ena vrstica = en objekt)."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    stripped = text.lstrip()
    if stripped.startswith("["):
        return json.loads(text)
    # JSONL fallback (izhod 3_rate_articles.py)
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def mrsd(vector, prefs):
    """Root-mean-square deviation med vektorjem članka in preferencami (unija tem, manjkajoče = 0)."""
    themes = set(prefs) | set(vector)
    if not themes:
        return 0.0
    total = sum((vector.get(t, 0.0) - prefs.get(t, 0.0)) ** 2 for t in themes)
    return math.sqrt(total / len(themes))


def validate(articles, prefs):
    """Preveri format vhoda; ob napaki takoj konča z jasnim sporočilom."""
    if not isinstance(prefs, dict) or not all(isinstance(v, (int, float)) for v in prefs.values()):
        sys.exit(f"{PREFS}: pričakujem slovar 'tema: število'.")
    if not isinstance(articles, list):
        sys.exit("articles: pričakujem seznam objektov članka.")
    for i, art in enumerate(articles):
        if not isinstance(art, dict) or not isinstance(art.get("vector"), dict):
            sys.exit(f"articles[{i}]: pričakujem objekt s poljem 'vector' (slovar tema: število).")
        if not all(isinstance(x, (int, float)) for x in art["vector"].values()):
            sys.exit(f"articles[{i}].vector: vse vrednosti morajo biti števila.")


def main():
    p = argparse.ArgumentParser(description="Izberi top M člankov po ujemanju s preferencami (MRSD).")
    p.add_argument("articles", help="JSON seznam ali JSONL člankov (objekt z metapodatki + 'vector').")
    p.add_argument("--top", type=int, default=TOP_DEFAULT, help=f"Koliko najboljših obdržati (privzeto {TOP_DEFAULT}).")
    p.add_argument("--prefs", default=PREFS, help=f"Pot do preferenčne datoteke (privzeto {PREFS}).")
    p.add_argument("--out", default=None, help="Izhodna JSON datoteka (privzeto stdout).")
    args = p.parse_args()

    articles = load_articles(args.articles)
    prefs = yaml.safe_load(open(args.prefs, encoding="utf-8")) or {}
    validate(articles, prefs)

    for art in articles:
        art["mrsd"] = round(mrsd(art["vector"], prefs), 6)

    articles.sort(key=lambda a: a["mrsd"])          # manjši MRSD = boljše ujemanje
    top = articles[:args.top]

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(top, f, ensure_ascii=False, indent=2)
            f.write("\n")
    else:
        json.dump(top, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")


if __name__ == "__main__":
    main()
