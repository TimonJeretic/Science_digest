#!/usr/bin/env python3
"""
harvest_feedback.py  --  Korak 0: poberi ocene iz prejsnjih digestov -> nudge preference.

Tece na ZACETKU pipelina (PRED 2_rate_articles.py), da rating uporabi ze posodobljene
preference. Poisce vault digeste, iz vsakega izlusci (Vektor, Ocena) po clankih,
sestavi feedback in poklice update_preferences.py (paralelna seja). Ze obdelane
digeste preskoci (state fajl), da isti feedback ne uci dvakrat.

Format clanka v vaultu (glej 4_synthesize_digest.py -> render_article):
    ### N. Naslov
    *avtorji · vir · datum*
    **Vektor:** `template1: 5 · template2: 3 · ...`
    **Ocena (−10..10):** 7          <- prazno = clanek preskocen
    <abstract>
    ...

Vhod:   News_digest_vault/*-digest.md
Stanje: feedback_state.json    (seznam ze obdelanih digestov -- idempotenca)
Ucinek: posodobi preferences.yaml (prek update_preferences.py)

Zagon:  python harvest_feedback.py
Odvisnosti: samo standardna knjiznica (update_preferences.py sam rabi pyyaml).
"""

import glob
import json
import os
import re
import subprocess
import sys
from pathlib import Path

# Obsidian vault je News_digest_vault -- tam so digesti (glej 4_synthesize_digest.py:
# VAULT_DIR). Feedback beremo iz iste mape (relativno na cwd).
VAULT_DIR = "News_digest_vault"
STATE_FILE = "Data/feedback_state.json"       # relativno na cwd (koren projekta)
FEEDBACK_OUT = "Data/feedback.json"
# update_preferences.py je SKRIPTA (Pipeline/, poleg te) -- absolutna pot,
# neodvisna od cwd. Stanje (preferences.yaml) pa bere iz cwd/Data.
UPDATE_SCRIPT = str(Path(__file__).resolve().parent / "update_preferences.py")
RATING_CLAMP = 10.0

# razrez dokumenta na clanke po '### N.'
ARTICLE_RE = re.compile(r"^###\s+\d+\.\s", re.M)
# '**Vektor:** `...`'  (backtick opcijski)
VEKTOR_RE = re.compile(r"\*\*Vektor:\*\*\s*`?([^`\n]+?)`?\s*$", re.M)
# '**Ocena (...):** 7'  -- stevilka mora biti v ISTI vrstici ([ \t], NE \s):
# sicer bi prazna ocena pobrala prvo stevilko iz abstrakta spodaj (npr. "16S rRNA...").
OCENA_RE = re.compile(r"\*\*Ocena[^*]*\*\*[ \t]*([+\-−]?\d+(?:[.,]\d+)?)")


# --------------------------------------------------------------------------- #
#  State (idempotenca)
# --------------------------------------------------------------------------- #
def load_state() -> set:
    p = Path(STATE_FILE)
    if p.exists():
        try:
            return set(json.load(open(p, encoding="utf-8")))
        except (json.JSONDecodeError, ValueError):
            return set()
    return set()


def save_state(done: set) -> None:
    json.dump(sorted(done), open(STATE_FILE, "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)


# --------------------------------------------------------------------------- #
#  Parsanje
# --------------------------------------------------------------------------- #
def parse_vector(s: str) -> dict:
    """'template1: 5 · template2: 3' -> {'template1': 5.0, 'template2': 3.0}"""
    vec = {}
    for pair in s.split("·"):
        pair = pair.strip()
        if ":" not in pair:
            continue
        key, val = pair.rsplit(":", 1)
        try:
            vec[key.strip()] = float(val.strip().replace(",", "."))
        except ValueError:
            continue
    return vec


def parse_rating(raw: str) -> float:
    """'−2' / '-2' / '7,5' -> float, clamp na [-10, 10]."""
    r = float(raw.replace("−", "-").replace(",", "."))
    return max(-RATING_CLAMP, min(RATING_CLAMP, r))


def parse_digest(text: str) -> list[dict]:
    """Vrne [{'vector':..,'rating':..}, ...] za OCENJENE clanke (prazna ocena = izpust)."""
    feedback = []
    for block in ARTICLE_RE.split(text)[1:]:      # [0] = pred prvim clankom
        oc = OCENA_RE.search(block)
        if not oc:
            continue                              # ni ocene -> preskoci clanek
        vm = VEKTOR_RE.search(block)
        if not vm:
            continue
        vector = parse_vector(vm.group(1))
        if not vector:
            continue
        feedback.append({"vector": vector, "rating": parse_rating(oc.group(1))})
    return feedback


# --------------------------------------------------------------------------- #
#  Main
# --------------------------------------------------------------------------- #
def main():
    done = load_state()
    files = sorted(glob.glob(os.path.join(VAULT_DIR, "*-digest.md")))
    pending = [f for f in files if os.path.basename(f) not in done]
    if not pending:
        print("Ni novih digestov za feedback (vse ze obdelano).")
        return

    all_feedback = []
    processed = []
    for f in pending:
        fb = parse_digest(Path(f).read_text(encoding="utf-8"))
        processed.append(os.path.basename(f))
        print(f"  {os.path.basename(f)}: {len(fb)} ocen"
              + ("" if fb else "  (preskocim)"))
        all_feedback.extend(fb)

    if not all_feedback:
        # oznaci kot obdelane, da jih ne pregledujemo znova (nobene ocene ni)
        done.update(processed)
        save_state(done)
        print("Nobene ocene -> preference nespremenjene.")
        return

    json.dump(all_feedback, open(FEEDBACK_OUT, "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)

    if not Path(UPDATE_SCRIPT).exists():
        sys.exit(f"Ni {UPDATE_SCRIPT} -- ne morem posodobiti preferenc.")

    res = subprocess.run([sys.executable, UPDATE_SCRIPT, FEEDBACK_OUT])
    if res.returncode != 0:
        sys.exit(f"{UPDATE_SCRIPT} vrnil napako ({res.returncode}); state NE oznacen "
                 f"(digesti bodo poskuseni znova naslednjic).")

    done.update(processed)
    save_state(done)
    print(f"== Pobrano {len(all_feedback)} ocen iz {len(processed)} digestov "
          f"-> preference posodobljene. ==")


if __name__ == "__main__":
    main()
