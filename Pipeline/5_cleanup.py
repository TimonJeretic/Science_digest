#!/usr/bin/env python3
"""
5_cleanup.py  --  Zaključni korak pipeline-a (teče po sintezi [4]).

Tri naloge (vse neodvisne, nobena ne sme ustaviti pipeline-a):

  [A] SPOMIN     obreže Data/seen_history.json na zadnjih --max-history (privzeto 200)
                 zapisov. Zapisovanje NOVIH pokazanih člankov opravi že korak [1]
                 (vseh ~25 kandidatov); tukaj le odvržemo najstarejše ("rolling window").
  [B] MAIL       opcijsko (--send-mail): pošlje digest .md kot prilogo prek Gmaila
                 (SMTP + App Password). Prejemniki v Data/mailing_list.yaml,
                 geslo v okoljski spremenljivki GMAIL_APP_PASSWORD.
  [C] CLEANUP    pobriše dnevne vmesne datoteke candidates_/rated_/selected_ (razen --no-cleanup),
                 da se ne nabirajo.

Vrstni red: [A] spomin -> [B] mail -> [C] cleanup. (Cleanup je nazadnje, ker mail
bere digest iz vaulta, spomin pa kandidatov ne rabi -- te je korak [1] že zabeležil.)

Gmail App Password (enkratna nastavitev):
  1) na Google računu vklopi 2-Step Verification,
  2) ustvari 16-znakovno "App password",
  3) nastavi:  set GMAIL_APP_PASSWORD=xxxxxxxxxxxxxxxx   (NE v git!)

Zagon (samostojno):
    python Pipeline/5_cleanup.py --date 2026-07-06
    python Pipeline/5_cleanup.py --date 2026-07-06 --send-mail
"""

import argparse
import datetime as dt
import json
import os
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
VAULT_DIR = Path("News_digest_vault")
SEEN_FILE = DATA_DIR / "seen_history.json"
MAILING_FILE = DATA_DIR / "mailing_list.yaml"
SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465  # SSL


# --------------------------------------------------------------------------- #
#  [A] Spomin: obreži na zadnjih N zapisov (rolling window)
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
#  [B] Mail: pošlji digest .md prek Gmaila (SMTP + App Password)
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
#  [C] Cleanup: pobriši dnevne vmesne datoteke
# --------------------------------------------------------------------------- #
def cleanup_intermediates(date: str) -> None:
    targets = [
        DATA_DIR / f"candidates_{date}.jsonl",
        DATA_DIR / f"rated_{date}.jsonl",
        DATA_DIR / f"selected_{date}.json",
    ]
    removed = 0
    for p in targets:
        if p.exists():
            try:
                p.unlink()
                print(f"[cleanup] izbrisano {p.name}")
                removed += 1
            except Exception as e:
                print(f"[cleanup] ne morem izbrisati {p.name}: {e}", file=sys.stderr)
        else:
            print(f"[cleanup] {p.name} ne obstaja (preskočim).")
    print(f"[cleanup] izbrisanih {removed} datotek.")


# --------------------------------------------------------------------------- #
#  Main
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description="Korak 5: obreži spomin + (opc.) mail + cleanup.")
    ap.add_argument("--date", default=dt.date.today().isoformat(),
                    help="Datum runa (YYYY-MM-DD). Privzeto danes.")
    ap.add_argument("--max-history", type=int, default=200,
                    help="Koliko zadnjih zapisov obdrži seen_history.json (privzeto 200).")
    ap.add_argument("--send-mail", action="store_true",
                    help="Pošlji digest .md kot prilogo prek Gmaila.")
    ap.add_argument("--no-cleanup", action="store_true",
                    help="Ne briši vmesnih datotek candidates/rated/selected.")
    args = ap.parse_args()

    print(f"== [5] Cleanup  |  datum {args.date} ==")

    # [A] spomin
    trim_seen(args.max_history)

    # [B] mail (opcijsko)
    if args.send_mail:
        send_digest(args.date)

    # [C] cleanup (zadnji, da mail še dobi vault; spomin kandidatov ne rabi)
    if not args.no_cleanup:
        cleanup_intermediates(args.date)
    else:
        print("[cleanup] preskočeno (--no-cleanup).")


if __name__ == "__main__":
    main()
