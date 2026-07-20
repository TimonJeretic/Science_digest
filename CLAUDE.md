# Science Digest

Avtomatiziran znanstveni digest: vsakih ~7 dni pregleda novice zadnjih 14 dni na izbranih področjih, izbere ~10 najbolj relevantnih člankov glede na uporabnikove preference in v Obsidian vault zapiše en dokument (celostna sinteza + abstracti dobesedno). Sistem se uči iz feedbacka.

## Uporabnik / kontekst
- Študent biokemije. Interesi: comp genetics, genetika, bioinformatika, mol. biologija/biokemija, AI/ML (+ ostalo — vseh 22 kategorij v `Data/categories.yaml`).
- Vault: `News_digest_vault/` (Obsidian; tam je `.obsidian`). En dokument na run: `YYYY-MM-DD-digest.md`.
- **Cilj = (a) selekcija (ranking po preferencah) + (b) celostna sinteza čez izbor.** NE obnova posameznega članka. Abstracti gredo v vault dobesedno; dodana vrednost je izbor + sinteza.

## Organizacija
- `Pipeline/` — vse skripte (`0_`–`6_`, `embedding.py`, `harvest_feedback.py`, `update_preferences.py`).
- `Data/` — trajno stanje (yaml/json). `Data/Temp/` — dnevne vmesne datoteke (`candidates_/shortlist_/rated_/selected_*`), korak [6] jih pobriše.
- `Data_example/` — `*.example.yaml` predloge (`categories`, `preferences`, `mailing_list`, `config`, `journals`) brez osebnih vrednosti; kopiraj v `Data/` in izpolni. JE v gitu (v nasprotju z `Data/`).
- `News_digest_vault/` — Obsidian vault (digesti).
- **Skripte poganjaj iz korena projekta.** Med sabo se kličejo po absolutni poti (`__file__`), stanje pa berejo/pišejo v `Data/` relativno na cwd.
- **Po vsakem večjem tasku VEDNO posodobi `CLAUDE.md` (arhitektura + odločitve)** Neskladje med kodo in tema datotekama je bug.

## Arhitektura

Dvostopenjska relevantnost: **(1) embedding recall** — SPECTER2 embedding članka vs. uporabnikov **preferenčni embedding** (centroid všečkov) izbere ~30 od ~400; **(2) kategorialni rating** — vsak članek nosi **vektor ocen** (0..10 po 22 kategorijah), uporabnik **preferenčni vektor** (−10..10), ujemanje (RMSD razdalja) izbere top ~10. Feedback nudge-a **oba** preferenčna objekta proti všečkom (embedding le pozitivno; kategorialni tudi averzije).

```
[0] HARVEST FEEDBACK  (harvest_feedback.py, brez LLM) ── Ocene iz prejšnjih digestov → nudge preferences.yaml + preference_embedding.json
[1] SCRAPING+COARSE   (1_search_articles.py, brez LLM) ── PubMed+bioRxiv, 14 dni; širok coarse filter → ~400 kandidatov. seen_history samo BERE
[2] EMBED+FILTER      (2_embed_filter.py, brez LLM)   ── SPECTER2 embedding vseh (cache) → cosine vs preference_embedding → top 30; ZAPIŠE 30 v seen_history
[3] RATING            (3_rate_articles.py, Sonnet)    ── vektor 0..10 po 22 kategorijah za 30 (en klic)
[4] FINALNI IZBOR     (4_article_selection.py, brez LLM) ── RMSD članek↔preference → top ~10
[5] SINTEZA + VAULT   (5_synthesize_digest.py, Sonnet) ── personaliziran pregled + povezovalni blurbi; abstracti/DOI dobesedno (Python) → vault
[6] CLEANUP           (6_cleanup.py, brez LLM)        ── 10 → shown_embeddings, obreže seen_history, opc. mail, pobriše Temp
[branje] uporabnik v Obsidianu vpiše `Ocena:` k člankom → pobere korak [0] naslednjič
```
Orkestrator **`0_run_science_digest.py`** požene [0]→[6] po vrsti; vmesne datoteke poimenuje po datumu in eksplicitno podaja naprej. Sam poišče `science_digest` python in se re-exec-a z njim.

**Ključne odločitve (zakaj tako):**
- **Sinteza = Sonnet, iz abstraktov (ne Opus, ne full-text).** Sonnet zadošča; full-text je večinoma za paywallom (prosti le bioRxiv + PMC OA) in dražji — abstract nosi ~80–90 % potrebnega.
- **Abstracti se v vault izpišejo programsko** iz JSON → Sonnet jih na izhodu ne vidi → 0 tokenov. Troši le vhod (10 abstraktov) + izhod (pregled + kratki blurbi).
- **Sinteza je personalizirana:** korak [5] v prompt vbrizga `preferences.yaml` (uteži, vklj. negativne = averzija) + definicije iz `categories.yaml`, prebrane ob vsakem runu — spremembe utežev takoj učinkujejo.
- **Feedback živi v vaultu, pobran samodejno na začetku runa** (korak [0], pred ratingom, da rating uporabi že posodobljene preference). Idempotenca prek `feedback_state.json`.

**State fajli (trajni, vsi v `Data/`):**
- `categories.yaml` — **edini vir domenskih podatkov**: `{ime: {definicija, search_terms}}`. `definicija` → rating/embedding prompt; `search_terms` → PubMed poizvedba (korak [1]). Imena identična ključem v `preferences.yaml`. **Rezerviran ključ `Case_studies`** (few-shot primeri z `naslov/abstract/vector`) → v korak [3] kot few-shot. Porabniki preskočijo ne-kategorije (entry brez `definicija`).
- `preferences.yaml` — **kategorialni** preferenčni vektor: ploska mapa `{kategorija: utež}` (float, clamp ±10; >0 gre tudi v poizvedbo, <0 averzija). Uči ga `update_preferences.py`.
- `preference_embedding.json` — **embedding** preferenca (768-dim centroid všečkov, SPECTER2). Bootstrap: `python Pipeline/embedding.py --bootstrap`; korak [0] uči le pozitivno (`max(0,rating)`).
- `embedding_cache.jsonl` — cache embeddingov po DOI/naslovu, rolling okno zadnjih 1000. Piše korak [2].
- `seen_history.json` — spomin **obdelanih** člankov (30 na run, ~30 dni). **Piše ga korak [2]** (izbranih 30); korak [1] samo bere; korak [6] obreže. (Ne-izbrani kandidati dobijo drugo šanso v 14-dnevnem oknu.)
- `shown_embeddings.json` — `{ključ: {embedding, date}}` za 10 prikazanih (substrat učenja embedding preference). Piše korak [6] (iz `selected_`), bere korak [0] (join po DOI/naslov).
- `journals.yaml` — tier-lista revij + `bonus:` mapa (tie-breaker v coarse score, korak [1]).
- `mailing_list.yaml` — `sender` (tvoj Gmail) + `recipients`. **App password NI tu** — v env `GMAIL_APP_PASSWORD`.
- `feedback_state.json` — obdelani digesti (idempotenca feedbacka).
- `config.yaml` — nastavljivi parametri (`days_back`, `max_candidates`, `retmax`, `shortlist_size`, `top_n`, `email`, `ncbi_api_key`, `history_days`, embedding). Search-termini so v `categories.yaml`, revije v `journals.yaml`. ⚠️ **Mrtvi ključi** (v yaml so, koda jih NE bere): `selection_metric`, `mmr_lambda`, `history_max` — zadnjega nadomešča `--max-history` (privzeto 200) v koraku [6].

**Git:** cel `Data/` je gitignoriran (tudi `Data/Temp/`). Predloge so v `Data_example/` (JE v gitu). Ob kloniranju kopiraj iz `Data_example/`. Debug logi (`Debug/debug_*.txt`) so skriti.

## Koraki (podrobnosti + zagon)

**[0] `harvest_feedback.py`** — Glob `News_digest_vault/*-digest.md`, iz vsakega parsira `**Vektor:**` (→ A[t]), `**Ocena (−10..10):**` (→ r, clamp ±10; prazna = preskoči) in `[DOI: …]` (→ `key`), sestavi `Data/feedback.json` → `update_preferences.py`. Ta uči **oba** objekta: `nudge_categorical` (preferences.yaml, vse ocene) + `nudge_embedding` (preference_embedding.json, le r>0, join po `key` s `shown_embeddings.json`; best-effort). Idempotenca prek `feedback_state.json`. — `python Pipeline/harvest_feedback.py`

**[1] `1_search_articles.py`** — PubMed (E-utilities, zajame tudi Nature prek MEDLINE) + bioRxiv, okno 14 dni. Coarse filter **namenoma širok** (fino relevanco naredi [2]): `score = naslov_hits*3 + abstract_hits + journal_bonus` (recency ne šteje). Ključne besede = `search_terms` **pozitivnih** kategorij; revije = `journals.yaml` (longest-match bonus). `seen_history` samo **bere**. Izhod: `Data/Temp/candidates_DATE.jsonl` (~400). — `python Pipeline/1_search_articles.py --email tvoj@email.com` (dep: `requests`, `pyyaml`)

**[2] `2_embed_filter.py`** — SPECTER2 (`allenai/specter2_base` + proximity adapter) embedda vseh ~400 (cache), cosine vs `preference_embedding.json` → **top 30** (`shortlist_size`). Izbranim pripne `embedding`+`embedding_score`, zapiše `shortlist_DATE.jsonl`, **teh 30 doda v `seen_history`** (edini pisec). Skupni modul: `embedding.py`. — `python Pipeline/2_embed_filter.py` (env `science_digest`; dep: torch/transformers/adapters/numpy/pyyaml)

**[3] `3_rate_articles.py`** ✅ v produkciji (živi runi 2026-07-12 in 2026-07-19). Vhod `shortlist_DATE.jsonl` (30). `claude-sonnet-5`, `json_schema`, `thinking=disabled`, **en klic** prek `messages.stream` + `get_final_message()` (`max_tokens=16000`) za vseh 30. V prompt gre **celotna** vsebina `categories.yaml` na kategorijo dobesedno; imena/vrstni red iz `preferences.yaml` (abecedni ključi). Skala 0..10. Izhod: `rated_DATE.jsonl` = članek + `vector: {kategorija: 0..10}` (+ ohranjen `embedding`). — `set ANTHROPIC_API_KEY=…` → `python Pipeline/3_rate_articles.py` (dep: `anthropic`, `pyyaml`)

**[4] `4_article_selection.py`** — čista matematika. `RMSD = sqrt(mean_t((A[t]−P[t])²))` čez unijo tem (manjkajoča = 0); manjši = boljše. Izbere top M (CLI `--top`, privzeto 10), doda polje `mrsd`. Bere JSONL ali JSON. (Config `selection_metric`/`mmr_lambda` še NISO vezani na kodo.) Izhod: `selected_DATE.json`. — `python Pipeline/4_article_selection.py Data/Temp/rated_*.jsonl --top 10 --out Data/Temp/selected_DATE.json` (dep: `pyyaml`)

**[5] `5_synthesize_digest.py`** ✅ v produkciji (živi runi 2026-07-12 in 2026-07-19). Sonnet (en klic prek `messages.stream` + `get_final_message()`, `thinking=disabled`, `json_schema`, `max_tokens=16000`) prebere naslove+abstracte (≤2000 zn.) + per-članek vektor → `{pregled, clanki:[{st, povezava}]}`: personaliziran pregled 500–800 besed + 2 povezovalna stavka na članek. Prompt vključuje bralčeve preference. Preostanek dokumenta (naslov, meta, **viden Vektor**, prazna **Ocena**, blurb kot blockquote, cel abstract, DOI/vir) sestavi **Python** (0 tokenov). Vault: `News_digest_vault/DATE-digest.md`. — `set ANTHROPIC_API_KEY=…` → `python Pipeline/5_synthesize_digest.py --in Data/Temp/selected_DATE.json` (dep: `anthropic`, `pyyaml`)

**[6] `6_cleanup.py`** — teče na koncu (orkestrator `required=False`). (A) **shown_embeddings** — iz `selected_DATE.json` zapiše embeddinge final-10 v `shown_embeddings.json` (substrat učenja [0]), rolling okno `--max-shown`; (B) **spomin** — obreže `seen_history.json` na `--max-history` (privzeto 200); (C) **mail** — opc. `--send-mail` prek Gmail SMTP (App Password iz env, prejemniki iz `mailing_list.yaml`; brez gesla graciozno preskoči); (D) **cleanup** — pobriše VSE datoteke v `Data/Temp/` (razen `--no-cleanup`). — `python Pipeline/6_cleanup.py --date YYYY-MM-DD [--send-mail]`

**Debug log** — orkestrator vedno (Tee, sproti) podvoji celoten izpis v `Debug/debug_DATE.txt` (preživi tudi padec sredi runa).

**Learning nudge — `update_preferences.py`** — `P[t] += α·(r/10)·(A[t]−P[t])`, α=0.1, clamp ±10. (Opomba: ker množi z `(A−P)`, negativna ocena potiska P *stran* od A — dislike članka z nizkim A[t] to kategorijo rahlo dvigne.)

**Struktura vault dokumenta** (`Vektor:` in `Ocena:` sta strojno berljivi za korak [0]):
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
> <2 stavka: kako se članek vklopi v big picture / relevanca za preference>   ← Sonnet blurb
<cel abstract>
[DOI: …](https://doi.org/…)  ·  [vir](url)
```

## Zagon celote

```
set ANTHROPIC_API_KEY=sk-...
python Pipeline/0_run_science_digest.py --email tvoj@email.com [--top 10] [--send-mail] [--no-cleanup] [--skip-feedback]
```
Dnevi/kvote se nastavljajo v `Data/config.yaml`, ne prek CLI (CLI **nima** `--days`). Pred prvim runom: `python Pipeline/embedding.py --bootstrap`.

**`run_digest.bat`** (koren projekta, JE v gitu) — dvoklik launcher za Windows: `cd` v koren, preveri `ANTHROPIC_API_KEY`, požene orkestrator, `pause` na koncu (izpis teče v živo v odprtem cmd oknu). Za Task Scheduler odstrani `pause`.
