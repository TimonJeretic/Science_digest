#!/usr/bin/env python3
"""
0_run_science_digest.py  --  Orkestracija celotnega pipeline-a (korak 0 -> 4).

Sekvenčno požene vse korake in med njimi uskladi vmesne datoteke:

  [0] harvest_feedback.py     poberi ocene iz prejšnjih digestov -> nudge preferenc
  [1] 1_search_articles.py    scraping + coarse filter -> candidates_DATE.jsonl
  [2] 2_rate_articles.py      Sonnet vektorske ocene   -> rated_DATE.jsonl   (LLM)
  [3] 3_article_selection.py  MRSD ranking             -> selected_DATE.json
  [4] 4_synthesize_digest.py  Sonnet sinteza + vault   -> News_digest_vault/  (LLM)

Vmesne datoteke se poimenujejo po datumu in eksplicitno podajo naslednjemu koraku,
zato ni tveganja za neujemanje datumov (npr. run čez polnoč).

Koraka [2] in [4] trošita kredite -> rabita ANTHROPIC_API_KEY.

Zagon:
    set ANTHROPIC_API_KEY=sk-...
    python 0_run_science_digest.py --email tvoj@email.com
    python 0_run_science_digest.py --top 8 --days 7

Odvisnosti: kar rabijo posamezni koraki (requests, pyyaml, anthropic).
"""

import argparse
import datetime as dt
import os
import subprocess
import sys
from pathlib import Path

# Skripte so v Pipeline/ (poleg tega orkestratorja); STANJE (mapa Data/) in vault
# sta v korenu projekta. Skripte kličemo po ABSOLUTNI poti, delovni imenik (cwd)
# pa določa, kje se bere/piše STANJE (skripte gledajo v cwd/Data) -- zato tečemo
# iz korena projekta.
SCRIPTS_DIR = Path(__file__).resolve().parent        # Pipeline/
PROJECT_ROOT = SCRIPTS_DIR.parent                    # koren projekta


def script(name: str) -> str:
    return str(SCRIPTS_DIR / name)


class _Tee:
    """Piše hkrati na terminal in v log datoteko (za --debug)."""
    def __init__(self, *streams):
        self.streams = streams

    def write(self, s):
        for st in self.streams:
            st.write(s)
            st.flush()

    def flush(self):
        for st in self.streams:
            st.flush()


# Otroci naj izpisujejo takoj (unbuffered) in v UTF-8, da se log ujema z živim izpisom.
_CHILD_ENV = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}


def step(title: str, cmd: list[str], cwd: Path, *, required: bool = True) -> int:
    """Požene en korak in pretaka njegov izpis skozi sys.stdout (za tee/log).
    Ob napaki (required) ustavi cel pipeline."""
    print(f"\n{'=' * 70}\n== {title}\n{'=' * 70}")
    print(f"$ {' '.join(cmd)}\n")
    proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace",
                            bufsize=1, env=_CHILD_ENV)
    for line in proc.stdout:
        sys.stdout.write(line)
    rc = proc.wait()
    if rc != 0 and required:
        sys.exit(f"\n[USTAVLJENO] Korak '{title}' je vrnil napako "
                 f"({rc}). Pipeline prekinjen.")
    return rc


def count_jsonl(path: Path) -> int:
    if not path.exists():
        return 0
    with open(path, encoding="utf-8") as f:
        return sum(1 for line in f if line.strip())


def main():
    ap = argparse.ArgumentParser(description="Orkestracija Science Digest pipeline-a.")
    ap.add_argument("--email", help="NCBI kontaktni email (za PubMed E-utilities).")
    ap.add_argument("--days", type=int, help="Okno zajema v dneh (privzeto iz configa).")
    ap.add_argument("--max", type=int, help="Št. kandidatov iz scrapinga (privzeto 25).")
    ap.add_argument("--top", type=int, default=10, help="Koliko člankov v digest (privzeto 10).")
    ap.add_argument("--skip-feedback", action="store_true",
                    help="Preskoči korak [0] (harvest feedback).")
    ap.add_argument("--send-mail", action="store_true",
                    help="V koraku [5] pošlji digest po e-pošti (Gmail SMTP; "
                         "rabi GMAIL_APP_PASSWORD + Data/mailing_list.yaml).")
    ap.add_argument("--no-cleanup", action="store_true",
                    help="V koraku [5] NE briši vmesnih datotek (candidates/rated/selected).")
    args = ap.parse_args()

    py = sys.executable
    date = dt.date.today().isoformat()

    base = PROJECT_ROOT

    # --- Debug log: podvoji celoten izpis (ta orkestrator + vsi koraki) v datoteko.
    #     Vedno vklopljeno; Tee piše sproti, zato se log ohrani tudi ob padcu.
    debug_dir = base / "Debug"
    debug_dir.mkdir(parents=True, exist_ok=True)
    log_path = debug_dir / f"debug_{date}.txt"
    logf = open(log_path, "w", encoding="utf-8")
    sys.stdout = _Tee(sys.__stdout__, logf)
    sys.stderr = _Tee(sys.__stderr__, logf)
    print(f"[debug] izpis se shranjuje v {log_path}")

    # Vmesne datoteke (kandidati/ocene/izbor) so tudi podatki -> v Data/.
    data_dir = base / "Data"
    data_dir.mkdir(parents=True, exist_ok=True)
    candidates = data_dir / f"candidates_{date}.jsonl"
    rated = data_dir / f"rated_{date}.jsonl"
    selected = data_dir / f"selected_{date}.json"

    print(f"Science Digest pipeline  |  datum {date}  |  mapa {base}")

    # --- [0] Harvest feedback (zastonj) ------------------------------------ #
    if not args.skip_feedback:
        step("[0] HARVEST FEEDBACK  (poberi ocene -> nudge preferenc)",
             [py, script("harvest_feedback.py")], base)
    else:
        print("\n[0] preskočeno (--skip-feedback)")

    # --- [1] Scraping (zastonj) -------------------------------------------- #
    cmd1 = [py, script("1_search_articles.py"), "--out", str(candidates)]
    if args.email:
        cmd1 += ["--email", args.email]
    if args.days:
        cmd1 += ["--days", str(args.days)]
    if args.max:
        cmd1 += ["--max", str(args.max)]
    step("[1] SCRAPING  (kandidati)", cmd1, base)

    n = count_jsonl(candidates)
    if n == 0:
        sys.exit("\n[USTAVLJENO] Scraping ni vrnil nobenega kandidata "
                 "(razširi okno --days ali ključne besede v config.yaml).")
    print(f"\n[1] {n} kandidatov -> {candidates.name}")

    # --- Preveri API ključ pred plačljivima korakoma [2] in [4] ------------ #
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("\n[USTAVLJENO] Ni ANTHROPIC_API_KEY -- koraka [2] rating in [4] "
                 "sinteza rabita kredite.\n   Nastavi:  set ANTHROPIC_API_KEY=sk-...\n"
                 f"   Kandidati so shranjeni v {candidates.name}.")

    # --- [2] Rating (LLM) -------------------------------------------------- #
    step("[2] RATING  (Sonnet vektorske ocene)",
         [py, script("2_rate_articles.py"), "--in", str(candidates), "--out", str(rated)],
         base)

    # --- [3] Ranking (zastonj) -- bere JSONL iz [2], zapiše JSON za [4] ----- #
    step(f"[3] RANKING  (MRSD, top {args.top})",
         [py, script("3_article_selection.py"), str(rated), "--top", str(args.top),
          "--out", str(selected)], base)

    # --- [4] Sinteza + vault (LLM) ----------------------------------------- #
    step("[4] SINTEZA + VAULT  (Sonnet)",
         [py, script("4_synthesize_digest.py"), "--in", str(selected)],
         base)

    digest = base / "News_digest_vault" / f"{date}-digest.md"

    # --- [5] Cleanup (+ opc. mail) -- obreže spomin, pobriše vmesne datoteke - #
    #     Ne sme ustaviti pipeline-a: digest je že zapisan (required=False).
    cmd5 = [py, script("5_cleanup.py"), "--date", date]
    if args.send_mail:
        cmd5.append("--send-mail")
    if args.no_cleanup:
        cmd5.append("--no-cleanup")
    step("[5] CLEANUP  (obreži spomin, pobriši vmesne datoteke, opc. mail)",
         cmd5, base, required=False)

    print(f"\n{'=' * 70}")
    print(f"== GOTOVO. Digest zapisan v {digest}")
    print("   Med branjem v Obsidianu vpiši 'Ocena:' k člankom -- naslednji run jih pobere.")
    print('=' * 70)


if __name__ == "__main__":
    main()
