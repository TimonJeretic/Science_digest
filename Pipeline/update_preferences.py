#!/usr/bin/env python3
"""LEARNING (del koraka [0]): nudge OBEH preferenčnih objektov proti všečkom.

Vhod (JSON): seznam ocenjenih člankov:
    [ {"vector": {"CRISPR": 1, "ML": 3}, "rating": 8, "key": "10.1/x"}, ... ]
  vektor = {tema: število}, ocena = skalar v [-10, 10], key = DOI/naslov (opcijsko).
  (Sprejme tudi staro obliko [vektor, ocena] -- takrat brez embedding nudge-a.)

Uči DVA objekta:
  1. KATEGORIJE  preferences.yaml   -- vse ocene (tudi negativne = averzija):
                 P[t] += ALPHA * (r/10) * (A[t] - P[t])   ; clamp ±10.
  2. EMBEDDING   preference_embedding.json -- LE pozitivne ocene (rating>0), vlecenje
                 centroida proti embeddingu vsecka (iz shown_embeddings.json po 'key').
                 Best-effort: ce ni embedding stacka / shown_embeddings / bootstrapa, se
                 tiho preskoci (kategorialni del vseeno tece).

Uporaba:  python Pipeline/update_preferences.py feedback.json
"""
import json
import sys
from pathlib import Path

import yaml

ALPHA = 0.1     # learning rate (kategorialni)
CLAMP = 10.0    # meja |P[t]|, prepreči divergenco pri negativnih ocenah
PREFS = "Data/preferences.yaml"
SHOWN_FILE = "Data/shown_embeddings.json"   # {key: {embedding, date}} -- piše korak [6]


def validate(prefs, feedback):
    """Preveri format vhoda; ob napaki takoj konča z jasnim sporočilom (pred zapisom)."""
    if not isinstance(prefs, dict) or not all(isinstance(v, (int, float)) for v in prefs.values()):
        sys.exit(f"{PREFS}: pričakujem slovar 'tema: število'.")
    if not isinstance(feedback, list):
        sys.exit("feedback: pričakujem seznam terk (vektor, ocena).")
    for i, item in enumerate(feedback):
        try:
            vector, rating = (item["vector"], item["rating"]) if isinstance(item, dict) else item
        except (KeyError, TypeError, ValueError):
            sys.exit(f"feedback[{i}]: pričakujem {{'vector':..., 'rating':...}} ali [vektor, ocena].")
        if not isinstance(vector, dict) or not all(isinstance(x, (int, float)) for x in vector.values()):
            sys.exit(f"feedback[{i}]: vektor mora biti slovar 'tema: število'.")
        if not isinstance(rating, (int, float)) or not -10 <= rating <= 10:
            sys.exit(f"feedback[{i}]: ocena mora biti število v [-10, 10] (dobil {rating!r}).")


def nudge_categorical(prefs: dict, feedback: list) -> None:
    """1) KATEGORIJE: P[t] += ALPHA*(r/10)*(A[t]-P[t]) za vse ocene; zapiše preferences.yaml."""
    for item in feedback:
        vector, rating = (item["vector"], item["rating"]) if isinstance(item, dict) else item
        scale = ALPHA * rating / 10.0
        for theme, a in vector.items():
            p = prefs.get(theme, 0.0) + scale * (a - prefs.get(theme, 0.0))
            prefs[theme] = round(max(-CLAMP, min(CLAMP, p)), 6)
    yaml.safe_dump(prefs, open(PREFS, "w", encoding="utf-8"), allow_unicode=True, sort_keys=True)
    print(f"[kategorije] posodobljeno {len(prefs)} tem -> {PREFS}")


def nudge_embedding(feedback: list) -> None:
    """2) EMBEDDING: vleci preference_embedding proti vseckom (rating>0) iz shown_embeddings.

    Best-effort: manjkajoc embedding stack / bootstrap / shown_embeddings -> tiho preskoci.
    Join po 'key' (DOI/naslov), ki ga harvest_feedback pobere iz vaulta.
    """
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import numpy as np
        import embedding
    except Exception as e:
        print(f"[embedding] preskočim nudge (ni stacka: {e}).", file=sys.stderr)
        return

    pref = embedding.load_preference()
    if pref is None:
        print("[embedding] ni preference_embedding.json -- preskočim "
              "(zaženi: python Pipeline/embedding.py --bootstrap).", file=sys.stderr)
        return

    shown = {}
    if Path(SHOWN_FILE).exists():
        try:
            shown = json.load(open(SHOWN_FILE, encoding="utf-8"))
        except Exception:
            shown = {}
    if not isinstance(shown, dict) or not shown:
        print(f"[embedding] {SHOWN_FILE} prazen/ga ni -- preskočim.", file=sys.stderr)
        return

    used, no_key, no_emb = 0, 0, 0
    for item in feedback:
        if not isinstance(item, dict):
            continue
        rating = item.get("rating", 0)
        if rating is None or rating <= 0:        # embedding se uči LE pozitivno
            continue
        key = (item.get("key") or "").strip().lower()
        if not key:
            no_key += 1
            continue
        rec = shown.get(key)
        if not rec or "embedding" not in rec:
            no_emb += 1
            continue
        emb = np.asarray(rec["embedding"], dtype=np.float32)
        if emb.shape[0] != embedding.DIM:
            continue
        pref = embedding.update_preference_embedding(pref, emb, float(rating))
        used += 1

    if used:
        embedding.save_preference(pref)
        print(f"[embedding] nudge iz {used} všečkov -> preference_embedding.json")
    else:
        misses = []
        if no_key:
            misses.append(f"{no_key} brez 'key'")
        if no_emb:
            misses.append(f"{no_emb} ni v shown_embeddings")
        print(f"[embedding] brez sprememb"
              + (f" ({', '.join(misses)})" if misses else " (ni pozitivnih ocen)") + ".")


def main():
    feedback = json.load(open(sys.argv[1], encoding="utf-8"))
    prefs = yaml.safe_load(open(PREFS, encoding="utf-8")) or {}
    validate(prefs, feedback)

    nudge_categorical(prefs, feedback)   # 1) preferences.yaml (vse ocene)
    nudge_embedding(feedback)            # 2) preference_embedding.json (le rating>0)


if __name__ == "__main__":
    main()
