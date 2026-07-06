# Science Digest

Avtomatiziran znanstveni digest: vsakih ~7 dni pregleda novice zadnjih 7 dni na izbranih področjih, izbere ~10 najbolj relevantnih člankov glede na uporabnikove preference in v Obsidian vault zapiše en dokument (celostna sinteza + abstracti dobesedno). Sistem se uči iz feedbacka.

> **Status:** Jedro deluje, posamično verižno preverjeno. Orkestrator `Pipeline/0_run_science_digest.py` (0→1→2→3→4) obstaja. Ostaja le še: prvi **živ** run LLM korakov [2]+[4] (rabita `ANTHROPIC_API_KEY` + kredite) in po želji Windows Task Scheduler.

## Uporabnik / kontekst
- Študent biokemije. Interesi: comp genetics, genetika, bioinformatika, mol. biologija/biokemija, AI/ML (+ ostalo — vseh 14 kategorij v `Data/categories.yaml`).
- Vault: `News_digest_vault/` (Obsidian; tam je `.obsidian`). En dokument na run: `YYYY-MM-DD-digest.md`.
- **Cilj = (a) selekcija (ranking po preferencah) + (b) celostna sinteza čez izbor.** NE obnova posameznega članka. Abstracti gredo v vault dobesedno; dodana vrednost je izbor + sinteza.

## Organizacija
- `Pipeline/` — vse skripte (oštevilčene `0_`–`5_` + `harvest_feedback.py`, `update_preferences.py`).
- `Data/` — vse stanje + vmesne datoteke (yaml/json; `candidates_/rated_/selected_*`).
- `News_digest_vault/` — Obsidian vault (digesti).
- **Skripte poganjaj iz korena projekta.** Skripte se med sabo kličejo po absolutni poti (`__file__`), stanje pa berejo/pišejo v `Data/` relativno na cwd.

## Arhitektura

Vsak članek nosi **vektor ocen** (0..10 po kategorijah); uporabnik nosi **preferenčni vektor** (−10..10). Ujemanje (MRSD razdalja) = relevantnost. Feedback nudge-a preference proti vektorjem všečnih člankov.

```
[0] HARVEST FEEDBACK  (harvest_feedback.py, brez LLM)   ── prebere Ocene iz prejšnjega digesta → nudge preferences.yaml
[1] SCRAPING          (1_search_articles.py, brez LLM)  ── top 25 unikatnih kandidatov + metapodatki
[2] RATING            (Sonnet, 2_rate_articles.py)       ── vsakemu vektor ocen 0..10 po kategorijah (en API klic)
[3] RANKING           (3_article_selection.py, brez LLM) ── MRSD članek↔preference → top ~10
[4] SINTEZA + VAULT    (Sonnet, 4_synthesize_digest.py)  ── 500–800 besed sinteze + abstracti/DOI dobesedno (Python) → vault
[5] CLEANUP           (5_cleanup.py, brez LLM)          ── obreže seen_history na 200, pobriše vmesne datoteke, opc. mail digesta
[branje] uporabnik v Obsidianu vpiše `Ocena:` k člankom → pobere korak [0] naslednjič
```

**Ključne odločitve (zakaj tako):**
- **Sinteza = Sonnet, iz abstraktov (ne Opus, ne full-text).** Sonnet zadošča; full-text je večinoma za paywallom (prosti le bioRxiv + PMC OA) in dražji — abstract nosi ~80–90 % potrebnega.
- **Abstracti se v vault izpišejo programsko** iz JSON → Sonnet jih na izhodu ne vidi → 0 tokenov. Troši le vhod (10 abstraktov) + izhod (sinteza).
- **Feedback živi v vaultu, pobran samodejno na začetku runa** (korak 0, pred ratingom, da rating uporabi že posodobljene preference). Idempotenca prek `feedback_state.json`.

**State fajli (trajni, vsi v `Data/`):**
- `categories.yaml` — `{ime: definicija}` za 14 kategorij; definicije gredo v rating prompt. Imena morajo biti identična ključem v `preferences.yaml`.
- `preferences.yaml` — preferenčni vektor: ploska mapa `{kategorija: utež}` (float, clamp ±10). Uči ga `update_preferences.py`.
- `seen_history.json` — spomin pokazanih člankov (zadnjih ~30 dni), da se ne ponavljajo. Piše ga korak [1] (vseh ~25), korak [5] ga obreže na zadnjih 200 (rolling window).
- `mailing_list.yaml` — pošiljatelj (`sender`, tvoj Gmail) + `recipients` za korak [5] `--send-mail`. **App password NI tu** — v env `GMAIL_APP_PASSWORD`.
- `feedback_state.json` — obdelani digesti (idempotenca feedbacka).
- `config.yaml` — *opcijsko*; prepiše privzetke v `1_search_articles.py` (teme/keywords, `days_back`, `max_candidates`, `email`, `ncbi_api_key`, `history_*`).

**Git:** cel `Data/` je gitignoriran (`Data/*`) razen predlog `*.example.yaml` (`categories`, `preferences`, `mailing_list`). Pravi fajli (vključno z `categories.yaml`) so lokalni; ob kloniranju kopiraj primerke. Debug logi (`Debug/debug_YYYY-MM-DD.txt`) so tudi skriti.

## Koraki (status + zagon)

**[0] `harvest_feedback.py`** ✅ deluje (Python+regex). Glob `News_digest_vault/*-digest.md`, iz vsakega parsira `**Vektor:**` (→ A[t]) in `**Ocena (−10..10):**` (→ r, clamp ±10; prazna = preskoči), sestavi `Data/feedback.json` → `update_preferences.py` (absolutna pot). Zabeleži obdelane v `Data/feedback_state.json`. — `python Pipeline/harvest_feedback.py`

**[1] `1_search_articles.py`** ✅ deluje, smoke-testirano na živih API-jih. Viri: PubMed (E-utilities, zajame tudi Nature prek MEDLINE) + bioRxiv. Coarse filter brez LLM (odvrže brez-abstrakta/errata/off-topic; `score = naslov*3 + abstract*1 + recency`). Dedup po DOI/naslovu znotraj runa + med runi prek `Data/seen_history.json`. Izhod: `Data/candidates_YYYY-MM-DD.jsonl`. — `python Pipeline/1_search_articles.py --email tvoj@email.com` (dep: `requests`, opc. `pyyaml`)

**[2] `2_rate_articles.py`** ⚠️ napisano in syntax-preverjeno, **še ne v živo z LLM**. `claude-sonnet-5`, JSON schema, `thinking=disabled`, **en klic** za vseh 25. Kategorije + definicije bere iz `Data/categories.yaml`, imena iz `Data/preferences.yaml` (abecedni red ključev). Skala 0..10 (članek nima negativnih; negativnost pripada preferencam). Izhod: `Data/rated_YYYY-MM-DD.jsonl` = članek + `vector: {kategorija: 0..10}`. — `set ANTHROPIC_API_KEY=…` → `python Pipeline/2_rate_articles.py` (dep: `anthropic`, `pyyaml`)

**[3] `3_article_selection.py`** ✅ deluje (čista matematika). `MRSD = sqrt(mean_t((A[t]−P[t])²))` čez unijo tem (manjkajoča = 0); manjši = boljše. Izbere top M (privzeto 10), doda `mrsd`. — `python Pipeline/3_article_selection.py Data/rated_*.jsonl --top 10` (dep: `pyyaml`)

**[4] `4_synthesize_digest.py`** ⚠️ napisano in syntax-preverjeno, **še ne v živo z LLM**. Sonnet (en klic, `thinking=adaptive`, effort low) prebere naslove+abstracte (≤2000 zn.) → 500–800 besed celostne sinteze. Preostanek dokumenta (naslov, meta, **viden Vektor**, prazna **Ocena**, cel abstract, DOI/vir) sestavi **Python** (0 tokenov). Vault: `News_digest_vault/YYYY-MM-DD-digest.md`. — `set ANTHROPIC_API_KEY=…` → `python Pipeline/4_synthesize_digest.py --in Data/selected_YYYY-MM-DD.json` (dep: `anthropic`)

**[5] `5_cleanup.py`** ✅ deluje (Python, brez LLM). Teče na koncu (orkestrator `required=False`, da ne pade digest). Tri neodvisne naloge: (A) **spomin** — obreže `Data/seen_history.json` na zadnjih `--max-history` (privzeto 200) zapisov; novo zapisovanje opravi korak [1], tu le odvržemo najstarejše; (B) **mail** — opc. `--send-mail`: pošlje `News_digest_vault/DATE-digest.md` kot prilogo prek Gmail SMTP (`smtplib`, App Password iz env `GMAIL_APP_PASSWORD`, prejemniki iz `Data/mailing_list.yaml`); brez gesla graciozno preskoči; (C) **cleanup** — pobriše `candidates_/rated_/selected_DATE` (razen `--no-cleanup`). — `python Pipeline/5_cleanup.py --date YYYY-MM-DD [--send-mail]` (dep: `pyyaml` za mail). Orkestrator ga sproži samodejno; zastavici `--send-mail`/`--no-cleanup` se preneseta iz `0_run_science_digest.py`.

**Debug log** ✅ — orkestrator vedno (Tee, sproti) podvoji celoten izpis v `Debug/debug_YYYY-MM-DD.txt` (preživi tudi padec sredi runa).

**Learning nudge — `update_preferences.py`** ✅ deluje. `P[t] += α·(r/10)·(A[t]−P[t])`, α=0.1, clamp ±10. Vhod: seznam `{"vector": A, "rating": r}`, r∈[−10,10]. (Opomba: ker množi z `(A−P)`, negativna ocena potiska P *stran* od A — dislike članka z nizkim A[t] to kategorijo rahlo dvigne.)

**Struktura vault dokumenta** (`Vektor:` in `Ocena:` sta strojno berljivi za korak 0):
```
# Science Digest — YYYY-MM-DD
## Pregled
<Sonnetova sinteza 500–800 besed>
---
## Članki (N)
### 1. NASLOV
*avtorji · vir · datum*
**Vektor:** `genomics_genetics: 8 · machine_learning_ai: 5 · …`   ← viden
**Ocena (−10..10):**                                              ← PRAZNO; uporabnik izpolni med branjem
<cel abstract>
[DOI: …](https://doi.org/…)  ·  [vir](url)
```

## Ostane
- **Živ run** korakov [2] in [4] (ko so krediti): `python Pipeline/0_run_science_digest.py --email …`; preveri kakovost ocen in sinteze.
- **Kadenca:** poveži `0_run_science_digest.py` z Windows Task Schedulerjem (7-dnevno; cwd = koren projekta) ali cloud scheduled routine.
- **Opcijsko:** deep-dive full-text (bioRxiv/PMC OA) na top 2–3; per-članek "zakaj je tu" povedek nad abstraktom.

_(Orkestrator `0_run_science_digest.py` že obstaja; `3_article_selection.py` že tolerantno bere JSONL ali JSON, tako da je JSONL↔JSON prehod urejen.)_
