#!/usr/bin/env python3
"""Blok [5] LEARNING: nudge preferences.yaml proti parametrom všečnih člankov.

Vhod (JSON): seznam terk (vektor članka, ocena):
    [ {"vector": {"CRISPR": 1, "ML": 3}, "rating": 8}, ... ]   # ali [vektor, ocena]
  vektor = {tema: število}, ocena = skalar v [-10, 10].

Formula (premik proti):  P[t] += ALPHA * (r/10) * (A[t] - P[t])

Uporaba:  python update_preferences.py feedback.json
"""
import json
import sys

import yaml

ALPHA = 0.1     # learning rate
CLAMP = 10.0    # meja |P[t]|, prepreči divergenco pri negativnih ocenah
PREFS = "Data/preferences.yaml"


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


def main():
    feedback = json.load(open(sys.argv[1], encoding="utf-8"))
    prefs = yaml.safe_load(open(PREFS, encoding="utf-8")) or {}
    validate(prefs, feedback)

    for item in feedback:
        vector, rating = (item["vector"], item["rating"]) if isinstance(item, dict) else item
        scale = ALPHA * rating / 10.0
        for theme, a in vector.items():
            p = prefs.get(theme, 0.0) + scale * (a - prefs.get(theme, 0.0))
            prefs[theme] = round(max(-CLAMP, min(CLAMP, p)), 6)

    yaml.safe_dump(prefs, open(PREFS, "w", encoding="utf-8"), allow_unicode=True, sort_keys=True)
    print(f"Posodobljeno {len(prefs)} tem -> {PREFS}")


if __name__ == "__main__":
    main()
