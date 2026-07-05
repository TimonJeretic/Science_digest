#!/usr/bin/env python3
"""
2_rate_articles.py  --  Korak 2: PURE rating (Sonnet).

Sonnet prebere vseh 25 abstraktov in vsakemu clanku da VEKTOR ocen:
oceno 0..10 za vsako kategorijo. En API klic.

  Skala clanka je 0..10 (clanek NE more imeti negativne omembe kategorije).
  Negativnost pripada preferencam (-10..10), ne temu ratingu.

Ranking (razdalja vektor-clanka vs. preference) je LOCENA skripta -- ne tukaj.

Vhod:   candidates_YYYY-MM-DD.jsonl   (izhod 1_search_articles.py)
        preferences.yaml              (samo IMENA kategorij; utezi tu ne rabimo)
Izhod:  rated_YYYY-MM-DD.jsonl        (clanek + "vector": {kategorija: 0..10})

Zagon:  set ANTHROPIC_API_KEY=sk-...
        python 2_rate_articles.py
Odvisnosti:  pip install anthropic pyyaml
"""

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import yaml
# anthropic se uvozi LENO (sele v main) -- da uvoz modula ne zahteva SDK-ja.

MODEL = "claude-sonnet-5"
ABSTRACT_CHARS = 1500       # skrajsaj dolge abstracte (varcevanje tokenov)
PREFS_FILE = "Data/preferences.yaml"
CATS_FILE = "Data/categories.yaml"   # {ime: definicija} -- gre v prompt


# --------------------------------------------------------------------------- #
#  Vhodi
# --------------------------------------------------------------------------- #
def load_candidates(path: str) -> list[dict]:
    with open(path, "r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_categories() -> list[str]:
    """Vrne samo IMENA kategorij iz preferences.yaml (utezi tu ne rabimo)."""
    p = Path(PREFS_FILE)
    if not p.exists():
        sys.exit(f"Ni {PREFS_FILE} -- definiraj kategorije (za prototip so ok "
                 f"tudi template1..4).")
    prefs = yaml.safe_load(open(p, encoding="utf-8")) or {}
    cats = sorted(prefs.keys())
    if not cats:
        sys.exit("preferences.yaml je prazen -- dodaj vsaj eno kategorijo.")
    if any(c.startswith("template") for c in cats):
        print("[opozorilo] uporabljam 'template' kategorije (prototip). "
              "Kasneje jih zamenjaj s pravimi.", file=sys.stderr)
    return cats


def load_definitions() -> dict:
    """Vrne {ime: definicija} iz categories.yaml (za prompt).

    Ce fajla ni, vrne {} in opozori -- prompt bo brez definicij (gola imena).
    """
    p = Path(CATS_FILE)
    if not p.exists():
        print(f"[opozorilo] ni {CATS_FILE} -- prompt bo brez definicij kategorij.",
              file=sys.stderr)
        return {}
    return yaml.safe_load(open(p, encoding="utf-8")) or {}


# --------------------------------------------------------------------------- #
#  Sonnet prompt
# --------------------------------------------------------------------------- #
def build_system(categories: list[str], defs: dict) -> str:
    lines = []
    for i, c in enumerate(categories):
        d = (defs.get(c) or "").strip()
        lines.append(f"  {i+1}. {c} -- {d}" if d else f"  {i+1}. {c}")
    cats = "\n".join(lines)
    return (
        "Si strokovni ocenjevalec znanstvenih clankov za personaliziran "
        "raziskovalni digest (bioinformatika, genetika, molekularna biologija/"
        "biokemija, AI/ML). Za vsak clanek ocenis, KAKO MOCNO sodi v vsako od "
        "danih kategorij. Ocenjuj IZKLJUCNO iz naslova in abstracta -- ne "
        "domnevaj vsebine, ki ni navedena.\n\n"
        "KATEGORIJE (oceni v tocno tem vrstnem redu):\n" + cats + "\n\n"
        "SKALA za vsako kategorijo -- cela stevilka 0..10:\n"
        "  10 = kategorija je osrednja tema; mocan, kakovosten prispevek\n"
        "   7 = pomembno povezan (ena od glavnih tem)\n"
        "   4 = deloma / obrobno povezan (mimogrede omenjeno)\n"
        "   0 = ni povezan / kategorija za ta clanek ni relevantna\n\n"
        "KALIBRACIJA:\n"
        "  - Kategorije oceni NEODVISNO. Tipicen clanek je visok (7-10) na 1-3 "
        "kategorijah in nizek/nic na ostalih -- NE razporejaj enakomerno.\n"
        "  - Uporabi celoten razpon; ne napihuj (ne daj 8+ vsem).\n"
        "  - Kakovost/novost le omejuje vrh: preliminarnemu, ozkemu ali "
        "inkrementalnemu delu ne daj 9-10, tudi ce je tema tocna.\n"
        "  - Clanek NE more imeti negativne ocene -- najnizja je 0. "
        "(Negativnost pripada preferencam uporabnika, ne temu ratingu.)\n\n"
        "Vrni JSON: {\"ratings\":[{\"id\":\"...\",\"scores\":[...]}, ...]}\n"
        "'scores' = seznam stevil v TOCNEM vrstnem redu kategorij "
        "(dolzina = stevilo kategorij)."
    )


def build_user(articles: list[dict]) -> str:
    items = [{"id": a["id"], "title": a["title"],
              "abstract": a["abstract"][:ABSTRACT_CHARS]} for a in articles]
    return ("Oceni naslednje clanke (vrni oceno za vsakega po id):\n\n"
            + json.dumps(items, ensure_ascii=False))


def rate_with_sonnet(client, articles, categories, defs):
    """Vrne ({id: [ocene 0..10 poravnane s categories]}, usage)."""
    n = len(categories)
    schema = {
        "type": "object",
        "properties": {
            "ratings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "scores": {"type": "array", "items": {"type": "number"}},
                    },
                    "required": ["id", "scores"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["ratings"],
        "additionalProperties": False,
    }
    resp = client.messages.create(
        model=MODEL,
        max_tokens=8000,
        thinking={"type": "disabled"},   # bulk klasifikacija -> ceneje
        system=build_system(categories, defs),
        messages=[{"role": "user", "content": build_user(articles)}],
        output_config={"format": {"type": "json_schema", "schema": schema}},
    )
    text = next((b.text for b in resp.content if b.type == "text"), None)
    if text is None:
        sys.exit(f"Sonnet ni vrnil besedila (stop_reason={resp.stop_reason}) -- "
                 f"klic je porabljen, izhod prazen.")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        sys.exit(f"Sonnetov izhod ni veljaven JSON ({e}) -- morda prirezan "
                 f"(dvigni max_tokens?). Klic je porabljen.")

    out = {}
    for r in data.get("ratings", []):
        scores = (r.get("scores", []) + [0] * n)[:n]      # poravnaj dolzino
        out[r["id"]] = [int(max(0, min(10, round(s)))) for s in scores]  # clamp 0..10
    return out, resp.usage


# --------------------------------------------------------------------------- #
#  Main
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description="Korak 2 (prototip): pure rating")
    ap.add_argument("--in", dest="infile", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    infile = args.infile or f"Data/candidates_{dt.date.today().isoformat()}.jsonl"
    if not Path(infile).exists():
        sys.exit(f"Ni vhodne datoteke {infile} -- najprej pozeni 1_search_articles.py.")

    articles = load_candidates(infile)
    categories = load_categories()
    defs = load_definitions()
    print(f"== Rating {len(articles)} clankov na {len(categories)} kategorijah ==")

    import anthropic                    # leni uvoz
    client = anthropic.Anthropic()      # bere ANTHROPIC_API_KEY iz okolja
    scores_by_id, usage = rate_with_sonnet(client, articles, categories, defs)

    for a in articles:
        vec = scores_by_id.get(a["id"], [0] * len(categories))
        a["vector"] = dict(zip(categories, vec))

    out_path = args.out or f"Data/rated_{dt.date.today().isoformat()}.jsonl"
    with open(out_path, "w", encoding="utf-8") as f:
        for a in articles:
            f.write(json.dumps(a, ensure_ascii=False) + "\n")

    print(f"[Sonnet] ocenjenih {len(scores_by_id)}/{len(articles)} clankov | "
          f"input={usage.input_tokens} output={usage.output_tokens} tokenov")
    print(f"== Zapisano {len(articles)} ocenjenih -> {out_path} ==")
    print("   (ranking = locena skripta)")


if __name__ == "__main__":
    main()
