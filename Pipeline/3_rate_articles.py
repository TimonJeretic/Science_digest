#!/usr/bin/env python3
"""
3_rate_articles.py  --  Korak [3]: kategorialni rating (Sonnet).

Sonnet prebere vseh 30 abstraktov (shortlist iz koraka [2]) in vsakemu clanku da
VEKTOR ocen: oceno 0..10 za vsako od 14 kategorij. En API klic.

  Skala clanka je 0..10 (clanek NE more imeti negativne omembe kategorije).
  Negativnost pripada preferencam (-10..10), ne temu ratingu.

Finalni izbor (RMSD vektor-clanka vs. preference) je LOCENA skripta -- ne tukaj.

KONTEKST KATEGORIJ: v prompt gre CELOTNA vsebina categories.yaml za vsako
kategorijo (definicija, "kaj tema NI", primeri, search_terms ...) -- dobesedno.
Karkoli dodas v categories.yaml, se samodejno prenese v prompt, brez spremembe kode.

Vhod:   shortlist_YYYY-MM-DD.jsonl    (izhod 2_embed_filter.py; 30 clankov)
        categories.yaml               (poln kontekst kategorij -> prompt)
        preferences.yaml              (samo IMENA kategorij + njihov vrstni red)
Izhod:  rated_YYYY-MM-DD.jsonl        (clanek + "vector": {kategorija: 0..10})

Zagon:  set ANTHROPIC_API_KEY=sk-...
        python Pipeline/3_rate_articles.py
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
EXAMPLE_CHARS = 900         # abstract few-shot primera (krajsi -- le za kalibracijo)
PREFS_FILE = "Data/preferences.yaml"
CATS_FILE = "Data/categories.yaml"   # CELOTNA vsebina gre v prompt
CASE_KEY = "Case_studies"            # rezerviran kljuc: seznam few-shot primerov (ne kategorija)


# --------------------------------------------------------------------------- #
#  Vhodi
# --------------------------------------------------------------------------- #
def load_candidates(path: str) -> list[dict]:
    with open(path, "r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_categories() -> list[str]:
    """Vrne IMENA kategorij v FIKSNEM vrstnem redu (poravnava z 'scores' seznamom).

    Vrstni red = abecedni po kljucih preferences.yaml (identicni kljucem categories.yaml).
    """
    p = Path(PREFS_FILE)
    if not p.exists():
        sys.exit(f"Ni {PREFS_FILE} -- definiraj kategorije.")
    prefs = yaml.safe_load(open(p, encoding="utf-8")) or {}
    cats = sorted(prefs.keys())
    if not cats:
        sys.exit("preferences.yaml je prazen -- dodaj vsaj eno kategorijo.")
    return cats


def load_category_context() -> dict:
    """Vrne CELOTNO vsebino categories.yaml: {ime: entry}.

    'entry' je poljubna struktura (definicija, 'ni', primeri, search_terms ...);
    v prompt jo damo dobesedno. Ce fajla ni, vrne {} in opozori (prompt = gola imena).
    """
    p = Path(CATS_FILE)
    if not p.exists():
        print(f"[opozorilo] ni {CATS_FILE} -- prompt bo brez konteksta kategorij.",
              file=sys.stderr)
        return {}
    return yaml.safe_load(open(p, encoding="utf-8")) or {}


# --------------------------------------------------------------------------- #
#  Sonnet prompt
# --------------------------------------------------------------------------- #
def render_category(idx: int, name: str, entry) -> str:
    """Ena kategorija = ostevilcen naslov + njen POLN kontekst (kot v categories.yaml)."""
    head = f"  {idx}. {name}"
    if entry is None:
        return head
    if isinstance(entry, str):          # legacy oblika {ime: definicija}
        return f"{head} -- {entry.strip()}"
    body = yaml.safe_dump(entry, allow_unicode=True, sort_keys=False,
                          default_flow_style=False).rstrip()
    body = "\n".join("       " + ln for ln in body.splitlines())
    return f"{head}\n{body}"


def render_examples(categories: list[str], cases: list) -> str:
    """Few-shot primeri iz categories.yaml['Case_studies'] -> zasidra skalo.

    Vsak primer: naslov (+znacaj) + skrajsan abstract + PRAVI vektor v tocnem vrstnem
    redu kategorij. Prazen niz, ce primerov ni.
    """
    if not isinstance(cases, list) or not cases:
        return ""
    out = []
    for ex in cases:
        if not isinstance(ex, dict):
            continue
        vec = ex.get("vector") or {}
        scores = [int(vec.get(c, 0)) for c in categories]     # poravnano s kategorijami
        naslov = (ex.get("naslov") or "").strip()
        znacaj = (ex.get("znacaj") or "").strip()
        ab = (ex.get("abstract") or "").strip()[:EXAMPLE_CHARS]
        head = f'- "{naslov}"' + (f" ({znacaj})" if znacaj else "")
        out.append(f"{head}\n    abstract: {ab}\n    PRAVI scores: {scores}")
    if not out:
        return ""
    return ("\n\nPRIMERI (kalibracija -- za vsakega je podan PRAVILEN vektor v TOCNEM "
            "vrstnem redu kategorij; posnemaj to raven strogosti in razmejevanja):\n"
            + "\n".join(out))


def build_system(categories: list[str], ctx: dict) -> str:
    blocks = [render_category(i + 1, c, ctx.get(c)) for i, c in enumerate(categories)]
    cats = "\n".join(blocks)
    examples = render_examples(categories, ctx.get(CASE_KEY))
    return (
        "Si strokovni ocenjevalec znanstvenih clankov za personaliziran "
        "raziskovalni digest (bioinformatika, genetika, molekularna biologija/"
        "biokemija, AI/ML). Za vsak clanek ocenis, KAKO MOCNO sodi v vsako od "
        "danih kategorij. Ocenjuj IZKLJUCNO iz naslova in abstracta -- ne "
        "domnevaj vsebine, ki ni navedena.\n\n"
        "KATEGORIJE (oceni v TOCNO tem vrstnem redu). Za vsako je podan poln "
        "kontekst iz categories.yaml -- definicija, kaj tema NI, primeri, "
        "znacilni termini. Uporabi ga za ostro razmejitev prekrivajocih se "
        "kategorij:\n" + cats + "\n\n"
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
        "(Negativnost pripada preferencam uporabnika, ne temu ratingu.)"
        + examples + "\n\n"
        "Vrni JSON: {\"ratings\":[{\"id\":\"...\",\"scores\":[...]}, ...]}\n"
        "'scores' = seznam stevil v TOCNEM vrstnem redu kategorij "
        "(dolzina = stevilo kategorij)."
    )


def build_user(articles: list[dict]) -> str:
    items = [{"id": a["id"], "title": a["title"],
              "abstract": a["abstract"][:ABSTRACT_CHARS]} for a in articles]
    return ("Oceni naslednje clanke (vrni oceno za vsakega po id):\n\n"
            + json.dumps(items, ensure_ascii=False))


def rate_with_sonnet(client, articles, categories, ctx):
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
    # Streaming (ne .create): pri velikem izhodu prepreci HTTP timeout in
    # daje vec prostora, da se JSON ne prireze. get_final_message() vrne isti
    # Message objekt, kot bi ga vrnil .create().
    with client.messages.stream(
        model=MODEL,
        max_tokens=16000,
        thinking={"type": "disabled"},   # bulk klasifikacija -> ceneje
        system=build_system(categories, ctx),
        messages=[{"role": "user", "content": build_user(articles)}],
        output_config={"format": {"type": "json_schema", "schema": schema}},
    ) as stream:
        resp = stream.get_final_message()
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
    ap = argparse.ArgumentParser(description="Korak [3]: kategorialni rating (Sonnet)")
    ap.add_argument("--in", dest="infile", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    infile = args.infile or f"Data/Temp/shortlist_{dt.date.today().isoformat()}.jsonl"
    if not Path(infile).exists():
        sys.exit(f"Ni vhodne datoteke {infile} -- najprej pozeni 2_embed_filter.py.")

    articles = load_candidates(infile)
    categories = load_categories()
    ctx = load_category_context()
    print(f"== Rating {len(articles)} clankov na {len(categories)} kategorijah ==")

    import anthropic                    # leni uvoz
    client = anthropic.Anthropic()      # bere ANTHROPIC_API_KEY iz okolja
    scores_by_id, usage = rate_with_sonnet(client, articles, categories, ctx)

    for a in articles:
        vec = scores_by_id.get(a["id"], [0] * len(categories))
        a["vector"] = dict(zip(categories, vec))

    out_path = args.out or f"Data/Temp/rated_{dt.date.today().isoformat()}.jsonl"
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        for a in articles:
            f.write(json.dumps(a, ensure_ascii=False) + "\n")

    print(f"[Sonnet] ocenjenih {len(scores_by_id)}/{len(articles)} clankov | "
          f"input={usage.input_tokens} output={usage.output_tokens} tokenov")
    print(f"== Zapisano {len(articles)} ocenjenih -> {out_path} ==")
    print("   (finalni izbor = locena skripta)")


if __name__ == "__main__":
    main()
