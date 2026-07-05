#!/usr/bin/env python3
"""
4_synthesize_digest.py  --  Korak 4: celostna sinteza + zapis v vault.

Vzame IZBRANE clanke (izhod 3_article_selection.py -- JSON seznam top M) in
naredi Obsidian dokument:

  1. SINTEZA (Sonnet, ~500-800 besed): en API klic prebere naslove+abstracte
     vseh clankov in napise celostno "kaj je novega" -- povezave, trendi,
     nasprotja, katere se splaca prebrati. To je edini del, ki trosi tokene.
  2. CLANKI: naslov + abstract (copy-paste) + DOI/vir link -- CIST Python
     izpis iz JSON. Sonnet tega NE vidi -> nic tokenov.

Tako je vrednost digesta v (a) selekciji in (b) sintezi, ne v prepisu abstraktov.

Vhod:   selected_YYYY-MM-DD.json   (izhod 3_article_selection.py; JSON seznam)
Izhod:  News_digest_vault/YYYY-MM-DD-digest.md

Zagon:  set ANTHROPIC_API_KEY=sk-...
        python 4_synthesize_digest.py --in selected_2026-07-05.json
Odvisnosti:  pip install anthropic
"""

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

# anthropic se uvozi LENO (sele v main) -- da uvoz modula ne zahteva SDK-ja.

MODEL = "claude-sonnet-5"
ABSTRACT_CHARS = 2000        # koliko abstracta posljemo Sonnetu (vhod)
# Obsidian vault je News_digest_vault (tam je .obsidian) -- digest mora pristati
# NOTRI, sicer ga uporabnik v Obsidianu ne vidi. Pot je relativna na cwd (koren
# projekta).
VAULT_DIR = "News_digest_vault"


# --------------------------------------------------------------------------- #
#  Vhod
# --------------------------------------------------------------------------- #
def load_selected(path: str) -> list[dict]:
    data = json.load(open(path, encoding="utf-8"))
    if not isinstance(data, list) or not data:
        sys.exit(f"{path}: pricakujem neprazen JSON seznam clankov "
                 f"(izhod 3_article_selection.py).")
    return data


def fmt_authors(authors, limit: int = 4) -> str:
    """Seznam avtorjev -> 'A, B, C et al.'"""
    if not authors:
        return ""
    if isinstance(authors, str):
        return authors
    if len(authors) <= limit:
        return ", ".join(authors)
    return ", ".join(authors[:limit]) + " et al."


def fmt_num(v) -> str:
    """5.0 -> '5' ; 5.5 -> '5.5' (lepsi izpis vektorja)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    return str(int(f)) if f.is_integer() else str(f)


# --------------------------------------------------------------------------- #
#  Sinteza (Sonnet -- edini del, ki trosi tokene)
# --------------------------------------------------------------------------- #
def build_system() -> str:
    return (
        "Si znanstveni urednik, ki bralcu (bioinformatika, genetika, molekularna "
        "biologija, AI/ML) napise CELOSTNO obnovo svezega izbora clankov. "
        "Ne obnavljaj clankov enega za drugim. Namesto tega:\n"
        "  - povezi jih med sabo (skupne teme, konvergenca, nasprotja),\n"
        "  - izpostavi, kaj je RES novega vs. inkrementalnega,\n"
        "  - jasno povej, katere 1-3 se najbolj splaca prebrati v celoti in zakaj.\n\n"
        "Pisi v slovenscini, jedrnato in intuitivno (ne suhoparno). Cilj je, da "
        "bralec v ~2 minutah ujame 'big picture' tega tedna. Dolzina 500-800 besed. "
        "Vrni CIST markdown besedilo brez naslova na vrhu (naslov doda sistem)."
    )


def build_user(articles: list[dict]) -> str:
    items = []
    for i, a in enumerate(articles, 1):
        items.append({
            "st": i,
            "naslov": a.get("title", ""),
            "vir": a.get("source", ""),
            "abstract": (a.get("abstract") or "")[:ABSTRACT_CHARS],
        })
    return ("Napisi celostno sintezo naslednjih izbranih clankov:\n\n"
            + json.dumps(items, ensure_ascii=False, indent=2))


def synthesize(client, articles):
    """Vrne (besedilo_sinteze, usage)."""
    resp = client.messages.create(
        model=MODEL,
        max_tokens=4000,
        thinking={"type": "adaptive"},
        output_config={"effort": "low"},   # plitvo razmisljanje -> manj thinking tokenov
        system=build_system(),
        messages=[{"role": "user", "content": build_user(articles)}],
    )
    text = "".join(b.text for b in resp.content if b.type == "text").strip()
    return text, resp.usage


# --------------------------------------------------------------------------- #
#  Zapis v vault (cist Python -- brez tokenov)
# --------------------------------------------------------------------------- #
def render_article(i: int, a: dict) -> str:
    """Razpored: NASLOV -> (meta) -> Vektor (viden) -> Ocena (prazno) -> abstract -> linki.

    'Vektor' in 'Ocena' vrstici sta STROJNO berljivi -- harvest_feedback.py ju
    parsira ob naslednjem runu. Vektor je viden namenoma (uporabnik vidi, po cem
    je clanek ocenjen); Ocena je prazna in jo uporabnik izpolni med branjem.
    """
    title = a.get("title", "(brez naslova)")
    meta_bits = [fmt_authors(a.get("authors")), a.get("source", ""), a.get("date", "")]
    meta = " · ".join(b for b in meta_bits if b)

    vec = a.get("vector") or {}
    vec_str = " · ".join(f"{k}: {fmt_num(v)}" for k, v in vec.items())

    abstract = (a.get("abstract") or "").strip() or "_(abstract ni na voljo)_"

    doi = a.get("doi")
    url = a.get("url")
    links = []
    if doi:
        links.append(f"[DOI: {doi}](https://doi.org/{doi})")
    if url:
        links.append(f"[vir]({url})")
    links_line = "  ·  ".join(links) if links else ""

    return (
        f"### {i}. {title}\n"
        f"*{meta}*\n\n"
        f"**Vektor:** `{vec_str}`\n\n"
        f"**Ocena (−10..10):** \n\n"          # PRAZNO -- uporabnik izpolni med branjem
        f"{abstract}\n\n"
        f"{links_line}\n"
    )


def build_document(date_iso: str, synthesis: str, articles: list[dict]) -> str:
    parts = [f"# Science Digest — {date_iso}\n"]
    parts.append("## Pregled\n")
    parts.append(synthesis + "\n")
    parts.append("\n---\n")
    parts.append(f"## Članki ({len(articles)})\n")
    for i, a in enumerate(articles, 1):
        parts.append(render_article(i, a))
    return "\n".join(parts)


# --------------------------------------------------------------------------- #
#  Main
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description="Korak 2b/3: sinteza + zapis v vault")
    ap.add_argument("--in", dest="infile", default=None,
                    help="JSON seznam izbranih clankov (izhod 3_article_selection.py).")
    ap.add_argument("--out", default=None, help="Pot do izhodnega .md (privzeto v vault).")
    args = ap.parse_args()

    today = dt.date.today().isoformat()
    infile = args.infile or f"Data/selected_{today}.json"
    if not Path(infile).exists():
        sys.exit(f"Ni vhodne datoteke {infile} -- najprej pozeni 3_article_selection.py.")

    articles = load_selected(infile)
    print(f"== Sinteza {len(articles)} izbranih clankov ==")

    import anthropic                     # leni uvoz
    client = anthropic.Anthropic()       # bere ANTHROPIC_API_KEY iz okolja
    synthesis, usage = synthesize(client, articles)

    doc = build_document(today, synthesis, articles)

    out_path = Path(args.out) if args.out else Path(VAULT_DIR) / f"{today}-digest.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(doc, encoding="utf-8")

    print(f"[Sonnet] sinteza | input={usage.input_tokens} output={usage.output_tokens} tokenov")
    print(f"== Zapisano -> {out_path} ==")


if __name__ == "__main__":
    main()
