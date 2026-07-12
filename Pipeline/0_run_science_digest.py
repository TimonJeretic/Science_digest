#!/usr/bin/env python3
"""
0_run_science_digest.py  --  Orkestracija celotnega pipeline-a (korak [0] -> [6]).

Sekvenčno požene vse korake in med njimi uskladi vmesne datoteke:

  [0] harvest_feedback.py     poberi ocene -> nudge preferenc (kategorialni + embedding)
  [1] 1_search_articles.py    scraping + coarse filter -> candidates_DATE.jsonl
  [2] 2_embed_filter.py       SPECTER2 embed + top 30  -> shortlist_DATE.jsonl
  [3] 3_rate_articles.py      Sonnet vektorske ocene   -> rated_DATE.jsonl     (LLM)
  [4] 4_article_selection.py  RMSD izbor top N         -> selected_DATE.json
  [5] 5_synthesize_digest.py  Sonnet sinteza + vault   -> News_digest_vault/   (LLM)
  [6] 6_cleanup.py            shown_embeddings + spomin + (opc.) mail + cleanup

Vmesne datoteke se poimenujejo po datumu in eksplicitno podajo naslednjemu koraku,
zato ni tveganja za neujemanje datumov (npr. run čez polnoč).

  - Korak [2] rabi SPECTER2 model (lokalno, prvič ~440 MB) + preference_embedding.json
    (`python Pipeline/embedding.py --bootstrap`). Ne troši kreditov.
  - Koraka [3] in [5] trošita kredite -> rabita ANTHROPIC_API_KEY.
  - Pozeni z Python iz conda env `science_digest` (torch/transformers za korak [2]).

Zagon:
    set ANTHROPIC_API_KEY=sk-...
    python Pipeline/0_run_science_digest.py --email tvoj@email.com
    python Pipeline/0_run_science_digest.py --top 8
    (dnevi/kvote se nastavljajo v Data/config.yaml, ne prek CLI)

Odvisnosti: kar rabijo posamezni koraki (requests, pyyaml, anthropic, torch/transformers).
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


# Koraki [2]/[3]/[5] rabijo conda okolje `science_digest` (numpy/torch/anthropic).
# Ker `conda` ni nujno na PATH, orkestrator SAM najde ta interpreter in se z njim
# ponovno zazene -- tako `python Pipeline/0_run_science_digest.py` deluje iz
# kateregakoli Pythona (npr. sistemskega), koraki pa vseeno dobijo pravo okolje.
ENV_NAME = "science_digest"


def _find_env_python() -> Path | None:
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    for base in ("anaconda3", "miniconda3", "miniforge3", "Anaconda3", "Miniconda3"):
        cand = home / base / "envs" / ENV_NAME / "python.exe"
        if cand.exists():
            return cand
    return None


def ensure_env() -> None:
    """Ce ne tecemo ze v okolju `science_digest`, se ponovno zazeni z njegovim Pythonom."""
    if os.environ.get("_SD_ENV_OK"):           # ze preklopljeni -> brez zanke
        return
    target = _find_env_python()
    if target is None:                         # okolja ne najdem -> pusti naprej
        return
    if Path(sys.executable).resolve() == target.resolve():
        os.environ["_SD_ENV_OK"] = "1"         # ze pravi interpreter
        return
    print(f"[env] preklapljam na conda okolje '{ENV_NAME}': {target}")
    env = {**os.environ, "_SD_ENV_OK": "1"}
    rc = subprocess.run([str(target), str(Path(__file__).resolve()), *sys.argv[1:]],
                        env=env).returncode
    sys.exit(rc)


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
    ensure_env()   # najprej poskrbi, da tecemo v okolju science_digest (sicer re-exec)

    ap = argparse.ArgumentParser(description="Orkestracija Science Digest pipeline-a.")
    ap.add_argument("--email", help="NCBI kontaktni email (za PubMed E-utilities); "
                    "prepise email iz Data/config.yaml.")
    ap.add_argument("--top", type=int, default=10, help="Koliko člankov v digest (privzeto 10).")
    ap.add_argument("--skip-feedback", action="store_true",
                    help="Preskoči korak [0] (harvest feedback).")
    ap.add_argument("--send-mail", action="store_true",
                    help="V koraku [6] pošlji digest po e-pošti (Gmail SMTP; "
                         "rabi GMAIL_APP_PASSWORD + Data/mailing_list.yaml).")
    ap.add_argument("--no-cleanup", action="store_true",
                    help="V koraku [6] NE briši vmesnih datotek v Data/Temp.")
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

    # Vmesne (dnevne, po runu izbrisane) datoteke gredo v Data/Temp/, ne v Data/.
    temp_dir = base / "Data" / "Temp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    candidates = temp_dir / f"candidates_{date}.jsonl"
    shortlist = temp_dir / f"shortlist_{date}.jsonl"
    rated = temp_dir / f"rated_{date}.jsonl"
    selected = temp_dir / f"selected_{date}.json"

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
    step("[1] SCRAPING  (kandidati)", cmd1, base)

    n = count_jsonl(candidates)
    if n == 0:
        sys.exit("\n[USTAVLJENO] Scraping ni vrnil nobenega kandidata "
                 "(razširi days_back ali search_terms v config.yaml/categories.yaml).")
    print(f"\n[1] {n} kandidatov -> {candidates.name}")

    # --- [2] Embedding recall (zastonj; SPECTER2 lokalno) ------------------- #
    step("[2] EMBED + FILTER  (SPECTER2 recall -> top 30)",
         [py, script("2_embed_filter.py"), "--in", str(candidates), "--out", str(shortlist)],
         base)

    m = count_jsonl(shortlist)
    if m == 0:
        sys.exit("\n[USTAVLJENO] Embedding recall ni vrnil nobenega članka "
                 "(preveri preference_embedding.json -- morda rabi --bootstrap).")
    print(f"\n[2] {m} člankov na ožjem seznamu -> {shortlist.name}")

    # --- Preveri API ključ pred plačljivima korakoma [3] in [5] ------------ #
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("\n[USTAVLJENO] Ni ANTHROPIC_API_KEY -- koraka [3] rating in [5] "
                 "sinteza rabita kredite.\n   Nastavi:  set ANTHROPIC_API_KEY=sk-...\n"
                 f"   Ožji seznam je shranjen v {shortlist.name}.")

    # --- [3] Rating (LLM) -- bere shortlist iz [2] ------------------------- #
    step("[3] RATING  (Sonnet vektorske ocene)",
         [py, script("3_rate_articles.py"), "--in", str(shortlist), "--out", str(rated)],
         base)

    # --- [4] Finalni izbor (zastonj) -- RMSD, bere JSONL iz [3], JSON za [5] - #
    step(f"[4] FINALNI IZBOR  (RMSD, top {args.top})",
         [py, script("4_article_selection.py"), str(rated), "--top", str(args.top),
          "--out", str(selected)], base)

    # --- [5] Sinteza + vault (LLM) ----------------------------------------- #
    step("[5] SINTEZA + VAULT  (Sonnet)",
         [py, script("5_synthesize_digest.py"), "--in", str(selected)],
         base)

    digest = base / "News_digest_vault" / f"{date}-digest.md"

    # --- [6] Cleanup (+ opc. mail) -- shown_embeddings, spomin, cleanup ----- #
    #     Ne sme ustaviti pipeline-a: digest je že zapisan (required=False).
    cmd6 = [py, script("6_cleanup.py"), "--date", date]
    if args.send_mail:
        cmd6.append("--send-mail")
    if args.no_cleanup:
        cmd6.append("--no-cleanup")
    step("[6] CLEANUP  (shown_embeddings, obreži spomin, opc. mail, pobriši Temp)",
         cmd6, base, required=False)

    print(f"\n{'=' * 70}")
    print(f"== GOTOVO. Digest zapisan v {digest}")
    print("   Med branjem v Obsidianu vpiši 'Ocena:' k člankom -- naslednji run jih pobere.")
    print('=' * 70)


if __name__ == "__main__":
    main()
