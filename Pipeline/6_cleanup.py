#!/usr/bin/env python3
"""
6_cleanup.py  --  Zaključni korak pipeline-a (teče po sintezi [5]).

Naloge (vse neodvisne, nobena ne sme ustaviti pipeline-a):

  [A] SHOWN      iz selected_DATE.json (final 10) zapiše embeddinge v
                 Data/shown_embeddings.json -- substrat učenja: korak [0] jih po
                 ključu (DOI/naslov) poveže z Ocenami in nudge-a preference_embedding.
                 Obreže na zadnjih --max-shown zapisov.
  [B] SPOMIN     obreže Data/seen_history.json na zadnjih --max-history (privzeto 200).
                 Nove pokazane (30) zapiše že korak [2]; tu le odvržemo najstarejše.
  [C] MAIL       opcijsko (--send-mail): pošlje digest .md kot prilogo prek Gmaila
                 (SMTP + App Password). Prejemniki v Data/mailing_list.yaml,
                 geslo v okoljski spremenljivki GMAIL_APP_PASSWORD.
  [D] CLEANUP    pobriše VSE datoteke v Data/Temp/ (razen --no-cleanup).

Vrstni red: [A] shown -> [B] spomin -> [C] mail -> [D] cleanup. (Cleanup je zadnji,
ker [A] bere selected_ iz Temp in [C] mail bere digest iz vaulta.)

Gmail App Password (enkratna nastavitev):
  1) na Google računu vklopi 2-Step Verification,
  2) ustvari 16-znakovno "App password",
  3) nastavi:  set GMAIL_APP_PASSWORD=xxxxxxxxxxxxxxxx   (NE v git!)

Zagon (samostojno):
    python Pipeline/6_cleanup.py --date 2026-07-06
    python Pipeline/6_cleanup.py --date 2026-07-06 --send-mail
"""

import argparse
import datetime as dt
import json
import os
import re
import smtplib
import ssl
import sys
from email.message import EmailMessage
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None

# Skripta teče iz korena projekta (cwd), stanje bere/piše relativno na cwd.
DATA_DIR = Path("Data")
TEMP_DIR = DATA_DIR / "Temp"
VAULT_DIR = Path("News_digest_vault")
SEEN_FILE = DATA_DIR / "seen_history.json"
SHOWN_FILE = DATA_DIR / "shown_embeddings.json"
MAILING_FILE = DATA_DIR / "mailing_list.yaml"
SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465  # SSL


# --------------------------------------------------------------------------- #
#  [A] Shown embeddings: zabeleži embeddinge final-10 (substrat učenja koraka [0])
# --------------------------------------------------------------------------- #
def _norm_title(t: str) -> str:
    """Kot embedding.article_key / 1_search_articles.normalize_title (isti ključ)."""
    return re.sub(r"[^a-z0-9]", "", (t or "").lower())


def article_key(a: dict) -> str:
    """DOI (lower), sicer 'title:'+normaliziran naslov -- isto kot drugod v pipelinu."""
    doi = (a.get("doi") or "").strip().lower()
    return doi if doi else "title:" + _norm_title(a.get("title"))


def record_shown_embeddings(date: str, max_shown: int) -> None:
    """Iz selected_DATE.json vzame final-10 in njihove embeddinge doda v shown_embeddings.json.

    Ključ = article_key (DOI/naslov). Korak [0] po tem ključu poveže Oceno iz vaulta z
    embeddingom in nudge-a preference_embedding. Obreže na zadnjih max_shown (rolling okno).
    """
    sel = TEMP_DIR / f"selected_{date}.json"
    if not sel.exists():
        print(f"[shown] {sel.name} ne obstaja -- nič za zabeležiti.")
        return
    try:
        arts = json.load(open(sel, encoding="utf-8"))
    except Exception as e:
        print(f"[shown] napaka pri branju {sel.name} ({e}) -- preskočim.", file=sys.stderr)
        return

    shown: dict = {}
    if SHOWN_FILE.exists():
        try:
            shown = json.load(open(SHOWN_FILE, encoding="utf-8"))
        except Exception as e:
            print(f"[shown] napaka pri branju {SHOWN_FILE.name} ({e}) -- začnem prazno.",
                  file=sys.stderr)
            shown = {}
    if not isinstance(shown, dict):
        shown = {}

    added, skipped = 0, 0
    for a in arts:
        emb = a.get("embedding")
        if not isinstance(emb, list) or not emb:
            skipped += 1                       # brez embeddinga -> ne moremo se uciti iz njega
            continue
        shown[article_key(a)] = {"embedding": emb, "date": date}
        added += 1

    if len(shown) > max_shown:                 # rolling okno: obdrži najnovejših N
        shown = dict(list(shown.items())[-max_shown:])

    SHOWN_FILE.parent.mkdir(parents=True, exist_ok=True)
    json.dump(shown, open(SHOWN_FILE, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    note = f" ({skipped} brez embeddinga)" if skipped else ""
    print(f"[shown] +{added} embeddingov{note} -> {SHOWN_FILE.name} (skupaj {len(shown)}).")


# --------------------------------------------------------------------------- #
#  [B] Spomin: obreži na zadnjih N zapisov (rolling window)
# --------------------------------------------------------------------------- #
def trim_seen(max_history: int) -> None:
    if not SEEN_FILE.exists():
        print(f"[spomin] {SEEN_FILE} ne obstaja -- nič za obrezati.")
        return
    try:
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            hist = json.load(f)
    except Exception as e:
        print(f"[spomin] napaka pri branju ({e}) -- preskočim obrezovanje.",
              file=sys.stderr)
        return
    if not isinstance(hist, list):
        print("[spomin] nepričakovana oblika (ni seznam) -- preskočim.", file=sys.stderr)
        return
    before = len(hist)
    if before <= max_history:
        print(f"[spomin] {before} zapisov (<= {max_history}) -- brez obrezovanja.")
        return
    hist = hist[-max_history:]  # obdrži najnovejših N, odvrzi najstarejše
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(hist, f, ensure_ascii=False, indent=0)
    print(f"[spomin] obrezano {before} -> {len(hist)} (limit {max_history}).")


# --------------------------------------------------------------------------- #
#  [C] Mail: pošlji digest .md prek Gmaila (SMTP + App Password)
# --------------------------------------------------------------------------- #
def load_mailing() -> dict:
    if not MAILING_FILE.exists():
        raise FileNotFoundError(
            f"{MAILING_FILE} ne obstaja. Kopiraj Data/mailing_list.example.yaml "
            f"-> Data/mailing_list.yaml in vnesi pošiljatelja + prejemnike.")
    if yaml is None:
        raise RuntimeError("Za branje mailing_list.yaml rabiš 'pyyaml' (pip install pyyaml).")
    with open(MAILING_FILE, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    sender = (cfg.get("sender") or "").strip()
    recipients = [r.strip() for r in (cfg.get("recipients") or []) if r and r.strip()]
    if not sender:
        raise ValueError(f"V {MAILING_FILE} manjka 'sender' (tvoj Gmail).")
    if not recipients:
        raise ValueError(f"V {MAILING_FILE} ni nobenega 'recipients'.")
    return {"sender": sender, "recipients": recipients}


def send_digest(date: str) -> None:
    digest_path = VAULT_DIR / f"{date}-digest.md"
    if not digest_path.exists():
        print(f"[mail] digest {digest_path} ne obstaja -- ne pošiljam.", file=sys.stderr)
        return

    # App password je 16 znakov; Google ga prikaže s presledki -> jih odstranimo.
    app_pw = (os.environ.get("GMAIL_APP_PASSWORD") or "").replace(" ", "")
    if not app_pw:
        print("[mail] ni GMAIL_APP_PASSWORD -- preskočim pošiljanje.\n"
              "       Nastavi:  set GMAIL_APP_PASSWORD=xxxxxxxxxxxxxxxx", file=sys.stderr)
        return

    try:
        m = load_mailing()
    except Exception as e:
        print(f"[mail] {e}", file=sys.stderr)
        return

    msg = EmailMessage()
    msg["Subject"] = f"Science Digest — {date}"
    msg["From"] = m["sender"]
    msg["To"] = ", ".join(m["recipients"])
    msg.set_content(
        f"Pozdravljen,\n\nv prilogi je Science Digest za {date} "
        f"({digest_path.name}).\n\nOdpri ga v Obsidianu; med branjem vpiši 'Ocena:' "
        f"k člankom, da se sistem uči.\n\n— avtomatsko poslano iz Science Digest\n")
    msg.add_attachment(digest_path.read_bytes(), maintype="text",
                       subtype="markdown", filename=digest_path.name)

    try:
        ctx = ssl.create_default_context()
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=ctx) as s:
            s.login(m["sender"], app_pw)
            s.send_message(msg)
        print(f"[mail] poslano -> {', '.join(m['recipients'])}")
    except smtplib.SMTPAuthenticationError:
        print("[mail] napaka pri prijavi (SMTPAuthenticationError). Preveri, da je "
              "GMAIL_APP_PASSWORD 16-znakovni App Password (ne navadno geslo) in da je "
              "pošiljatelj pravi Gmail.", file=sys.stderr)
    except Exception as e:
        print(f"[mail] pošiljanje ni uspelo: {e}", file=sys.stderr)


# --------------------------------------------------------------------------- #
#  [D] Cleanup: pobriši VSE vmesne datoteke v Data/Temp/
# --------------------------------------------------------------------------- #
def cleanup_temp() -> None:
    """Pobriši vse datoteke v Data/Temp/ (candidates_/shortlist_/rated_/selected_ + ostanki).

    Temp je izključno efemeren -- vse trajno stanje je ze zapisano (shown_embeddings,
    seen_history, preference_*). Zato pobrisemo cel folder (tudi ostanke propadlih runov).
    """
    if not TEMP_DIR.exists():
        print(f"[cleanup] {TEMP_DIR} ne obstaja -- nič za brisati.")
        return
    removed = 0
    for p in sorted(TEMP_DIR.glob("*")):
        if p.is_file():
            try:
                p.unlink()
                removed += 1
            except Exception as e:
                print(f"[cleanup] ne morem izbrisati {p.name}: {e}", file=sys.stderr)
    print(f"[cleanup] izbrisanih {removed} datotek iz {TEMP_DIR}.")


# --------------------------------------------------------------------------- #
#  Main
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description="Korak [6]: shown + spomin + (opc.) mail + cleanup.")
    ap.add_argument("--date", default=dt.date.today().isoformat(),
                    help="Datum runa (YYYY-MM-DD). Privzeto danes.")
    ap.add_argument("--max-history", type=int, default=200,
                    help="Koliko zadnjih zapisov obdrži seen_history.json (privzeto 200).")
    ap.add_argument("--max-shown", type=int, default=200,
                    help="Koliko zadnjih zapisov obdrži shown_embeddings.json (privzeto 200).")
    ap.add_argument("--send-mail", action="store_true",
                    help="Pošlji digest .md kot prilogo prek Gmaila.")
    ap.add_argument("--no-cleanup", action="store_true",
                    help="Ne briši datotek v Data/Temp.")
    args = ap.parse_args()

    print(f"== [6] Cleanup  |  datum {args.date} ==")

    # [A] shown embeddings (PRED cleanupom -- bere selected_ iz Temp)
    record_shown_embeddings(args.date, args.max_shown)

    # [B] spomin
    trim_seen(args.max_history)

    # [C] mail (opcijsko)
    if args.send_mail:
        send_digest(args.date)

    # [D] cleanup (zadnji: [A] shown in [C] mail sta ze prebrala svoje vhode)
    if not args.no_cleanup:
        cleanup_temp()
    else:
        print("[cleanup] preskočeno (--no-cleanup).")


if __name__ == "__main__":
    main()
