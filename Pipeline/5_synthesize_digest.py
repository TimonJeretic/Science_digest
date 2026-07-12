#!/usr/bin/env python3
"""
5_synthesize_digest.py  --  Korak [5]: celostna sinteza + zapis v vault.

Vzame IZBRANE clanke (izhod 4_article_selection.py -- JSON seznam top M) in
naredi Obsidian dokument:

  1. SINTEZA (Sonnet, ~500-800 besed): en API klic prebere naslove+abstracte
     vseh clankov in napise celostno "kaj je novega" -- povezave, trendi,
     nasprotja, katere se splaca prebrati. To je edini del, ki trosi tokene.
  2. CLANKI: naslov + abstract (copy-paste) + DOI/vir link -- CIST Python
     izpis iz JSON. Sonnet tega NE vidi -> nic tokenov.

Tako je vrednost digesta v (a) selekciji in (b) sintezi, ne v prepisu abstraktov.

Vhod:   selected_YYYY-MM-DD.json   (izhod 4_article_selection.py; JSON seznam)
Izhod:  News_digest_vault/YYYY-MM-DD-digest.md

Zagon:  set ANTHROPIC_API_KEY=sk-...
        python Pipeline/5_synthesize_digest.py --in Data/Temp/selected_2026-07-05.json
Odvisnosti:  pip install anthropic
"""

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import yaml
# anthropic se uvozi LENO (sele v main) -- da uvoz modula ne zahteva SDK-ja.

MODEL = "claude-sonnet-5"
ABSTRACT_CHARS = 2000        # koliko abstracta posljemo Sonnetu (vhod)
PREFS_FILE = "Data/preferences.yaml"   # {kategorija: utez} -- personalizacija prompta
CATS_FILE = "Data/categories.yaml"     # {ime: {definicija, ...}} -- definicije v prompt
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
                 f"(izhod 4_article_selection.py).")
    return data


def load_preferences() -> dict:
    """Vrne {kategorija: utez} iz preferences.yaml (za personalizacijo prompta).

    Ce fajla ni, vrne {} in opozori -- sinteza bo neosebna (brez preferenc).
    """
    p = Path(PREFS_FILE)
    if not p.exists():
        print(f"[opozorilo] ni {PREFS_FILE} -- sinteza bo brez preferenc.",
              file=sys.stderr)
        return {}
    return yaml.safe_load(open(p, encoding="utf-8")) or {}


def load_definitions() -> dict:
    """Vrne {ime: definicija} iz categories.yaml (za prompt).

    categories.yaml ima gnezdeno obliko {ime: {definicija, search_terms}}; tu vzamemo
    samo definicijo. Ce fajla ni, vrne {} in opozori -- prompt bo z golimi imeni.
    """
    p = Path(CATS_FILE)
    if not p.exists():
        print(f"[opozorilo] ni {CATS_FILE} -- prompt bo brez definicij kategorij.",
              file=sys.stderr)
        return {}
    raw = yaml.safe_load(open(p, encoding="utf-8")) or {}
    # Preskoci ne-kategorije (npr. 'Case_studies' = seznam few-shot primerov).
    return {name: entry["definicija"] for name, entry in raw.items()
            if isinstance(entry, dict) and "definicija" in entry}


def build_pref_context(prefs: dict, defs: dict) -> str:
    """Preference -> berljiv blok za prompt, sortiran po utezi (padajoce).

    Vsaka vrstica: '- ime (utez): definicija'. Negativna utez = averzija.
    Prazen niz, ce ni preferenc (prompt naj graciozno deluje brez).
    """
    if not prefs:
        return ""
    lines = []
    for name, w in sorted(prefs.items(), key=lambda kv: kv[1], reverse=True):
        d = (defs.get(name) or "").strip()
        tag = " [AVERZIJA — ne poudarjaj]" if isinstance(w, (int, float)) and w < 0 else ""
        head = f"- {name} ({fmt_num(w)}){tag}"
        lines.append(f"{head}: {d}" if d else head)
    return "\n".join(lines)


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
def build_system(pref_context: str) -> str:
    prefs_block = (
        "\nBRALCEVE PREFERENCE (utezi -10..10; visje = bolj vazno zanj, "
        "negativno = averzija):\n" + pref_context + "\n\n"
        "Uporabi jih za PERSONALIZACIJO: uvod naj tezisce postavi na clanke iz "
        "visoko-utezenih kategorij; averzije le na kratko ali izpusti. Nagovori "
        "bralca kot posameznika s temi interesi.\n"
        if pref_context else ""
    )
    return (
        "Si znanstveni urednik, ki bralcu (bioinformatika, genetika, molekularna "
        "biologija, AI/ML) napise CELOSTNO obnovo svezega izbora clankov."
        + prefs_block +
        "\nNaredi DVE stvari:\n\n"
        "1) PREGLED (celostna sinteza, 500-800 besed). Ne obnavljaj clankov "
        "enega za drugim. Namesto tega:\n"
        "   - povezi jih med sabo (skupne teme, konvergenca, nasprotja),\n"
        "   - izpostavi, kaj je RES novega vs. inkrementalnega,\n"
        "   - jasno povej, katere 1-3 se najbolj splaca prebrati v celoti in zakaj,\n"
        "   - ton in poudarke prilagodi bralcevim preferencam.\n"
        "   Pisi v slovenscini, jedrnato in intuitivno (ne suhoparno); cilj je, da "
        "bralec v ~2 minutah ujame 'big picture' tega tedna. Cist markdown brez "
        "naslova na vrhu (naslov doda sistem).\n\n"
        "2) ZA VSAK CLANEK natanko 2 STAVKA, ki ga umestita v big picture tega "
        "tedna: kako se povezuje z ostalimi izbranimi clanki in/ali zakaj je "
        "relevanten za bralceve preference. To NI povzetek abstracta (abstract "
        "bralec vidi posebej) -- je povezovalni komentar. Slovenscina.\n\n"
        "Vrni JSON: {\"pregled\":\"...\", \"clanki\":[{\"st\":1,\"povezava\":\"...\"}, ...]}\n"
        "'st' = zaporedna stevilka clanka (kot v vhodu); 'povezava' = 2 stavka."
    )


def build_user(articles: list[dict]) -> str:
    items = []
    for i, a in enumerate(articles, 1):
        items.append({
            "st": i,
            "naslov": a.get("title", ""),
            "vir": a.get("source", ""),
            "vektor": a.get("vector") or {},   # ocene 0..10 -> LLM povezuje s preferencami
            "abstract": (a.get("abstract") or "")[:ABSTRACT_CHARS],
        })
    return ("Napisi pregled in per-clanek povezave za naslednji izbor clankov:\n\n"
            + json.dumps(items, ensure_ascii=False, indent=2))


def synthesize(client, articles, pref_context):
    """Vrne (pregled_besedilo, {st: povezava}, usage)."""
    schema = {
        "type": "object",
        "properties": {
            "pregled": {"type": "string"},
            "clanki": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "st": {"type": "number"},
                        "povezava": {"type": "string"},
                    },
                    "required": ["st", "povezava"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["pregled", "clanki"],
        "additionalProperties": False,
    }
    # Streaming (ne .create): adaptive thinking + pregled 500-800 besed lahko
    # naredita velik izhod -> streaming prepreci HTTP timeout in prirez JSON-a.
    # get_final_message() vrne isti Message objekt, kot bi ga vrnil .create().
    # thinking=disabled (ne adaptive+effort:low): sinteza je pisalna naloga, ne
    # rabi razmisljanja. Prej je 'effort: low' Sonnet 5 pripeljal do drasticnega
    # pod-produciranja (60 output tokenov, prazen pregled + brez blurbov -- gl.
    # Debug/debug_2026-07-12.txt). Disabled da modelu, da preprosto napise tekst.
    with client.messages.stream(
        model=MODEL,
        max_tokens=16000,
        thinking={"type": "disabled"},
        output_config={"format": {"type": "json_schema", "schema": schema}},
        system=build_system(pref_context),
        messages=[{"role": "user", "content": build_user(articles)}],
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

    pregled = (data.get("pregled") or "").strip()
    blurbs = {int(c["st"]): (c.get("povezava") or "").strip()
              for c in data.get("clanki", []) if "st" in c}
    return pregled, blurbs, resp.usage


# --------------------------------------------------------------------------- #
#  Zapis v vault (cist Python -- brez tokenov)
# --------------------------------------------------------------------------- #
def render_article(i: int, a: dict, blurb: str = "") -> str:
    """Razpored: NASLOV -> (meta) -> Vektor (viden) -> Ocena (prazno) -> [blurb] -> abstract -> linki.

    'Vektor' in 'Ocena' vrstici sta STROJNO berljivi -- harvest_feedback.py ju
    parsira ob naslednjem runu. Vektor je viden namenoma (uporabnik vidi, po cem
    je clanek ocenjen); Ocena je prazna in jo uporabnik izpolni med branjem.
    'blurb' = 2 stavka (Sonnet), ki clanek povezeta v big picture; izpisan kot
    blockquote tik nad abstractom. Ce ga ni, se vrstica preskoci.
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

    blurb_block = f"> {blurb.strip()}\n\n" if blurb.strip() else ""

    return (
        f"### {i}. {title}\n"
        f"*{meta}*\n\n"
        f"**Vektor:** `{vec_str}`\n\n"
        f"**Ocena (−10..10):** \n\n"          # PRAZNO -- uporabnik izpolni med branjem
        f"{blurb_block}"
        f"{abstract}\n\n"
        f"{links_line}\n"
    )


def build_document(date_iso: str, synthesis: str, blurbs: dict, articles: list[dict]) -> str:
    parts = [f"# Science Digest — {date_iso}\n"]
    parts.append("## Pregled\n")
    parts.append(synthesis + "\n")
    parts.append("\n---\n")
    parts.append(f"## Članki ({len(articles)})\n")
    for i, a in enumerate(articles, 1):
        parts.append(render_article(i, a, blurbs.get(i, "")))
    return "\n".join(parts)


# --------------------------------------------------------------------------- #
#  Main
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description="Korak [5]: sinteza + zapis v vault")
    ap.add_argument("--in", dest="infile", default=None,
                    help="JSON seznam izbranih clankov (izhod 4_article_selection.py).")
    ap.add_argument("--out", default=None, help="Pot do izhodnega .md (privzeto v vault).")
    args = ap.parse_args()

    today = dt.date.today().isoformat()
    infile = args.infile or f"Data/Temp/selected_{today}.json"
    if not Path(infile).exists():
        sys.exit(f"Ni vhodne datoteke {infile} -- najprej pozeni 4_article_selection.py.")

    articles = load_selected(infile)
    prefs = load_preferences()
    defs = load_definitions()
    pref_context = build_pref_context(prefs, defs)
    print(f"== Sinteza {len(articles)} izbranih clankov "
          f"({len(prefs)} preferenc) ==")

    import anthropic                     # leni uvoz
    client = anthropic.Anthropic()       # bere ANTHROPIC_API_KEY iz okolja
    synthesis, blurbs, usage = synthesize(client, articles, pref_context)

    doc = build_document(today, synthesis, blurbs, articles)

    out_path = Path(args.out) if args.out else Path(VAULT_DIR) / f"{today}-digest.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(doc, encoding="utf-8")

    print(f"[Sonnet] sinteza | input={usage.input_tokens} output={usage.output_tokens} tokenov")
    print(f"== Zapisano -> {out_path} ==")


if __name__ == "__main__":
    main()
