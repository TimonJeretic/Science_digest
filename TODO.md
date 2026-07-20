# TODO — embedding pipeline

**Status: prehod zaključen, pipeline je v produkciji.** Živi runi z LLM:
2026-07-12 in 2026-07-19 (digesta v vaultu, `Debug/debug_*.txt`). Zanka feedbacka
je zaprta — ocene iz 12. so bile pobrane in preference so se premaknile
(vrednosti v `preferences.yaml` niso več okrogle).

Predloge celotnega podatkovnega sloja: `Data_example/`.

## Pipeline (implementiran)

```
[0] HARVEST FEEDBACK   nudge (a) preferences.yaml IN (b) preference_embedding.json
                       (bere shown_embeddings.json → poveže Ocene po DOI → uči → počisti)
[1] SCRAPING+COARSE    PubMed+bioRxiv, okno 14 dni. Higiena + bonus revij (journals.yaml).
                       BERE seen_history (izloči obdelane). Groba relevanca → top ~400.
                       → candidates_DATE.jsonl                    (v memory NE piše)
[2] EMBED+FILTER       SPECTER2 embed vseh (cache po DOI) → cosine vs preference_embedding
                       → top 30. ZAPIŠE 30 v seen_history.  → shortlist_DATE.jsonl
[3] RATING (Sonnet)    14-dim vektor 0..10 za 30 (en klic).  → rated_DATE.jsonl
[4] FINALNI IZBOR      30→10 po RMSD (kategorialno).  → selected_DATE.json
[5] SINTEZA (Sonnet)   bogatejši kontekst → sinteza; Python sestavi ostalo → vault
[6] CLEANUP            zapiši 10 v shown_embeddings → obreži seen_history →
                       mail → pobriši temp
```

Ključni semantiki: **seen_history = kar je šlo na API (30)**; **shown_embeddings = 10 prikazanih** (substrat učenja). Okno 14 dni + dedup na API-obdelane = "druga šansa" za ne-obdelane kandidate.

## Okolje / setup ✅

- Conda env **`science_digest`** (Python 3.12.13). Aktivacija: `conda activate science_digest`.
- Nameščeno: torch 2.13.0+cpu, transformers 4.57.6, adapters 1.3.0, anthropic 0.116, numpy 2.5.1, pyyaml, requests.
- SPECTER2 (`allenai/specter2_base` + `allenai/specter2` proximity adapter) smoke-testiran ✅ (768-dim, CLS pooling, format `title + sep_token + abstract`).
- ⚠️ **Windows pasti** (za embedding skripto):
  - nastavi `HF_HUB_DISABLE_SYMLINKS=1` (sicer `WinError 1314` pri prenosu modela);
  - model se prvič prenese (~440 MB) v `~/.cache/huggingface`, potem cache;
  - embeddingi so **anizotropni** → rangiraj relativno (cosine ranking), NE prag na absolutni vrednosti.
  - `adapters` 1.3.0 ob vsakem forward izpise `"There are adapters available but none are activated for the forward pass"` — **NEDOLZEN kozmeticni sum**: proximity adapter DEJANSKO tece (`active_adapters == Stack[proximity]`; adapter-embeddingi se razlikujejo od base, cos~0.96). Ne lovi tega kot bug.
- Pipeline in Task Scheduler morata klicati python iz tega env (`...\envs\science_digest\python.exe`).

## Odprte naloge

- [x] **Setup embedding sistema (SPECTER2)** — okolje + install + smoke-test. ✅
- [x] **Skupni modul `Pipeline/embedding.py`** — embed/cache/cosine/rank + bootstrap (uteženo iz definicij kategorij) + nudge (0..10, le pozitivno). Selftest + bootstrap + end-to-end rank preverjeni. ✅
- [x] **Korak 0 (feedback → oba objekta)** — `harvest_feedback.py` zdaj pobere tudi `key` (DOI/naslov) iz vaulta in ga da v `feedback.json`. `update_preferences.py`: `nudge_categorical` (preferences.yaml, vse ocene, tudi averzije) + `nudge_embedding` (preference_embedding.json, LE rating>0, join po `key` s `shown_embeddings.json`; best-effort — brez stacka/bootstrapa/shown se tiho preskoči). Cold-start bootstrap = `embedding.bootstrap_from_categories` (✅). Ocene ostajajo **−10..10**. ✅ (end-to-end peskovnik: kategorialna matematika ročno preverjena; embedding nudge le iz pozitivnega vsečka).
- [x] **Korak 1** — okno 14 dni, max_candidates 400 (+retmax 500). Search-termini niso vec v skripti: `categories.yaml` je gnezden `{ime: {definicija, search_terms}}`, poizvedba = OR `search_terms` **pozitivnih** kategorij (preferences.yaml > 0). `journals.yaml` dobi `bonus:` mapo (tier→tocke) → `journal_bonus` (longest-match-wins) v coarse_score. PubMed zdaj pobere ime revije. Vsi porabniki categories.yaml (rate/synth/embedding) posodobljeni na gnezdeno obliko. ✅ (offline testirano; ziv PubMed run se ne)
- [x] **Korak 2 (embed + filter)** — `2_embed_filter.py`: `candidates_DATE.jsonl` → SPECTER2 embed vseh (cache) → cosine vs `preference_embedding.json` → **top 30** (`shortlist_size`) → `shortlist_DATE.jsonl` (+`embedding`+`embedding_score`). **Teh 30 zapiše v `seen_history`** (edini pisec; korak [1] memory samo bere → ne-izbrani dobijo drugo šanso). ✅ (smoke-testiran: bio izbran, beton odrezan; `add_to_seen` dedup OK; adapter aktiven).
- [x] **Korak 3 (rating)** — `3_rate_articles.py` (preimenovan iz 2_): vhod `shortlist_*.jsonl` (30). Prompt dobi **CELOTNO vsebino `categories.yaml`** za vsako kategorijo (definicija, "kaj NI", primeri, search_terms) — serializirano dobesedno, brez cherry-pickanja polj, da nova polja avtomatsko pridejo v prompt. Skala/schema/`thinking=disabled`/Sonnet nespremenjeni. ✅ **V živo preverjeno** (22 kategorij, vektorji v digestih 07-12 in 07-19). Opc. kasneje: MeSH termini iz PubMeda, sidrana lestvica.
- [x] **Korak 4 (RMSD izbor)** — `4_article_selection.py` (preimenovan iz 3_). Preverjeno: **ne rabi sprememb** — MRSD teče čez unijo kategorij (kategorij-agnostičen), 22 kategorij + averzije delujejo brez sprememb. Docstring osvežen. Opc. kasneje: MMR (`mmr_lambda`).
- [x] **Korak 5 (sinteza)** — `5_synthesize_digest.py` (preimenovan iz 4_). Vhod/izhod preverjeni: `selected_DATE.json` → vault `.md`; `embedding` se NE pošlje LLM-u; `Vektor:`/`Ocena:` strojno berljivi. ✅ **V živo preverjeno** (oba digesta).
- [x] **Korak 6 (cleanup)** — `6_cleanup.py` (preimenovan iz 5_): [A] iz `selected_DATE.json` zapiše embeddinge final-10 v `shown_embeddings.json` (obreže na `--max-shown`), [B] obreže `seen_history` (`--max-history`), [C] opc. mail, [D] pobriše **VSE** v `Data/Temp`. Vrstni red A→B→C→D (shown bere selected pred brisanjem). ✅ (peskovnik: shown zapisan z embeddingi, Temp počiščen).
- [x] **Orchestrator** `0_run_science_digest.py` — prenovljen na [0]→[6] (dodan [2] embed_filter; artefakti candidates→shortlist→rated→selected; API-check pred [3]/[5]; [6] cleanup). ✅ **Offline end-to-end preverjen** (fake `anthropic` modul za [3]/[5], pravi ostali koraki, fabricirani kandidati; cela veriga + zaprta zanka [0] deluje).
- [x] **`Case_studies` v categories.yaml** — uporabnik dodal rezerviran ključ `Case_studies` (seznam few-shot primerov z `naslov/abstract/vector`). `3_rate_articles` jih zdaj renderira kot **few-shot** (`render_examples`, zasidran vektor). Vsi ostali porabniki (`5_synthesize` defs, `1_search` topics, `embedding.bootstrap`) preskočijo ne-kategorije (dict brez `definicija`). ✅
- [x] **Re-bootstrap `preference_embedding.json`** — osvežen 2026-07-19 (`n_liked_seen: 0`, model `specter2_base+proximity`). ✅
- [x] Kopiraj `Data_example/*` → `Data/` in izpolni — `Data/` je poln in v uporabi (config, preferences, journals, mailing_list, categories). ✅

## Odprte naloge (aktualne)

- [ ] **`Data_example/categories.example.yaml`** — dokumentiraj `Case_studies` strukturo. Preverjeno: ključa **ni** v predlogi, čeprav ga `3_rate_articles.py` uporablja kot few-shot. Ob kloniranju ni reproducibilno.
- [ ] **`Vektor:` vrstica je predolga** — vseh 22 dim, večina ničel (glej digest 07-19). Predlog: izpiši le ne-ničelne. ⚠️ Vpliva na parser v koraku [0] — spremeni oba hkrati.
- [ ] **Artefakt v sintezi** — v `2026-07-19-digest.md` se en odstavek začne z `": drugi zelo vreden branja…"`. Odvečen `":` iz LLM izhoda; ali pobegli delimiter v post-procesiranju koraka [5]. Za pogledati ob naslednjem runu.
- [ ] **`--from-step N` v orkestratorju** — resume od padlega koraka (vmesne datoteke so že poimenovane po datumu, torej gre za majhen `state.json` + zastavico). Zavrnjena alternativa: Nextflow (glej Odločitve).
- [ ] **Mrtvi ključi v `config.yaml`** — `selection_metric`, `mmr_lambda`, `history_max` niso nikjer prebrani (grep čez `Pipeline/`). `history_max` še posebej zavaja: dejansko vrednost nosi `--max-history` (privzeto 200) v koraku [6], zato sprememba v yaml ne naredi ničesar. Ali priklopi ali pobriši (v `Data/` in `Data_example/`).
- [ ] **Packaging za distribucijo** (če gre projekt ven): `pyproject.toml` + konzolni entry point; opcijski embedding prek API-ja, da torch ni obvezna odvisnost.

## Odločitve (zaključene)
- **Orkestrator ostane Python, ne Nextflow.** Nextflow rabi JVM+bash (na Windowsu praktično le prek WSL), rešuje pa paralelizem čez veliko vzorcev na HPC/cloudu — mi imamo 7 zaporednih korakov, en run, en stroj. Edina uporabna lastnost (resume) je 20 vrstic Pythona.
- Embedding model: **SPECTER2** (`allenai/specter2_base` + proximity adapter).
- seen_history beleži **30** (API-obdelane), ne 10 ne 400.
- Rating korak **ostane** (transparentnost + aversije + učni substrat).
- Finalna metrika: **RMSD**.

## Odprte odločitve
- [x] Okolje za install → **dedicated conda env `science_digest` (py3.12)**.
