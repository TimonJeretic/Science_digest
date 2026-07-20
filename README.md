# Science Digest

Avtomatiziran znanstveni digest. Vsak run pregleda članke iz zadnjih 14 dni na
nastavljivih področjih, izbere ~10 najbolj relevantnih glede na uporabnikove
preference, napiše celostno sintezo v Obsidian vault in se **uči iz feedbacka**
prejšnjih run-ov.

Dodana vrednost ni povzemanje posameznih člankov (abstracti gredo v vault
dobesedno), ampak **selekcija** + **sinteza čez izbor**.

---

## Kako deluje — dvostopenjska relevantnost

1. **Embedding recall** (lokalno, zastonj) — SPECTER2 embedding članka proti
   uporabnikovemu *preferenčnemu embeddingu* (centroid všečkov) zoži ~400 → 30.
2. **Kategorialni rating** (LLM) — vsak članek dobi **vektor ocen 0..10** po 22
   kategorijah; uporabnik ima *preferenčni vektor* (−10..10, negativno = averzija);
   RMSD ujemanje zoži 30 → 10.

Feedback iz vaulta nudge-a **oba** preferenčna objekta: embedding le pozitivno
(všečki vlečejo, dislike ne odriva), kategorialni vektor tudi negativno.

---

## Organizacija projekta

```
Science_digest/
├── Pipeline/                     # vse Python skripte (oštevilčene po vrstnem redu)
│   ├── 0_run_science_digest.py       orkestrator (vstopna točka)
│   ├── 1_search_articles.py          [1] scraping + coarse filter
│   ├── 2_embed_filter.py             [2] SPECTER2 embedding recall (400 → 30)
│   ├── 3_rate_articles.py            [3] vektorske ocene (LLM)
│   ├── 4_article_selection.py        [4] RMSD ranking (30 → 10)
│   ├── 5_synthesize_digest.py        [5] sinteza + zapis v vault (LLM)
│   ├── 6_cleanup.py                  [6] shown_embeddings, trim, mail, cleanup
│   ├── embedding.py                  skupni SPECTER2 modul (+ --bootstrap, --selftest)
│   ├── harvest_feedback.py           [0] poberi ocene iz vaulta
│   └── update_preferences.py         pomožno (nudge obeh preferenčnih objektov)
├── Data/                         # vse stanje (gitignorirano — osebno)
│   └── Temp/                         candidates_/shortlist_/rated_/selected_* (dnevne)
├── Data_example/                 # *.example.yaml predloge (JE v gitu)
├── News_digest_vault/            # Obsidian vault; en digest na run
├── Debug/                        # debug_DATE.txt — cel izpis runa
├── run_digest.bat                # dvoklik launcher (Windows)
├── README.md · CLAUDE.md · TODO.md
```

**Pomembno:** skripte poganjaj iz **korena projekta** (ne iz `Pipeline/`).
Med sabo se kličejo po absolutni poti, **stanje pa berejo/pišejo relativno na
delovni imenik** — tj. v `Data/`.

---

## Namestitev

Koraki [2]/[3]/[5] rabijo conda okolje **`science_digest`** (Python 3.12) s
torch/transformers/adapters. Orkestrator sam poišče ta env in se re-exec-a z
njegovim Pythonom, zato ga ni treba ročno aktivirati.

```bash
conda create -n science_digest python=3.12
conda activate science_digest
pip install torch transformers adapters numpy anthropic requests pyyaml
```

Nato podatkovni sloj:

```bash
cp Data_example/*.example.yaml Data/     # in preimenuj brez '.example'
# izpolni: config.yaml (email, ncbi_api_key), preferences.yaml (seed uteži),
#          categories.yaml, journals.yaml, mailing_list.yaml
python Pipeline/embedding.py --bootstrap  # zgradi Data/preference_embedding.json
```

`Data/` je v celoti gitignoriran (osebne preference, zgodovina, vmesne datoteke).
Ob kloniranju vedno začni iz `Data_example/`.

## Hiter zagon

```bash
set ANTHROPIC_API_KEY=sk-...                     # rabita koraka [3] in [5]
python Pipeline/0_run_science_digest.py --email tvoj@email.com
```

Ali dvoklik na `run_digest.bat` (odpre terminal z izpisom v živo).

| Zastavica | Pomen |
|---|---|
| `--top N` | koliko člankov v digest (privzeto 10) |
| `--skip-feedback` | preskoči korak [0] |
| `--send-mail` | pošlji digest po Gmailu (rabi `GMAIL_APP_PASSWORD`) |
| `--no-cleanup` | ohrani `Data/Temp/` (za debug) |

Okno dni, kvote in ostali parametri se nastavljajo **v `Data/config.yaml`**, ne
prek CLI.

Digest pristane v `News_digest_vault/YYYY-MM-DD-digest.md`. Med branjem v
Obsidianu vpiši oceno v vrstico `**Ocena (−10..10):**` k člankom — naslednji run
jih pobere in posodobi oba preferenčna objekta.

---

## Koraki (vrstni red izvajanja)

Orkestrator `0_run_science_digest.py` požene korake [0]→[6] sekvenčno in med
njimi eksplicitno poda vmesne datoteke (imenovane po datumu, vse v `Data/Temp/`):

```
candidates_DATE.jsonl → shortlist_DATE.jsonl → rated_DATE.jsonl
                      → selected_DATE.json → vault/*.md
```

Preveri `ANTHROPIC_API_KEY` **pred** prvim plačljivim korakom in se ustavi ob
prvi napaki (izjema: korak [6] je `required=False`). Cel izpis sproti podvoji v
`Debug/debug_DATE.txt`, tako da log preživi tudi padec sredi runa.

### `harvest_feedback.py` — [0] poberi feedback (zastonj)
Teče **na začetku**, da rating uporabi že posodobljene preference. Poišče
digeste v vaultu, iz vsakega parsira `**Vektor:**`, `**Ocena (−10..10):**` in
`[DOI: …]` → `Data/feedback.json` → `update_preferences.py`, ki nudge-a
`preferences.yaml` (vse ocene) in `preference_embedding.json` (le pozitivne, join
po DOI s `shown_embeddings.json`). Prazna ocena = članek preskočen. Idempotenca
prek `feedback_state.json`.

### `1_search_articles.py` — [1] scraping + coarse filter (zastonj)
PubMed (E-utilities; zajame tudi Nature prek MEDLINE) + bioRxiv, okno 14 dni.
Coarse filter je **namenoma širok** — fino relevanco naredi korak [2]. Odvrže
brez-abstracta / corrections / errata, deduplicira po DOI/naslovu, izloči že
obdelane (`seen_history.json`, ki ga tu samo **bere**). Score =
`naslov_hits*3 + abstract_hits + journal_bonus` (**brez** recency). Ključne
besede so `search_terms` **pozitivnih** kategorij iz `categories.yaml`, bonusi
revij iz `journals.yaml` (longest-match-wins). Izhod: ~400 kandidatov v
`candidates_DATE.jsonl`.

### `2_embed_filter.py` — [2] embedding recall (lokalno, zastonj)
SPECTER2 (`allenai/specter2_base` + proximity adapter, 768-dim, CLS pooling)
embedda vseh ~400 (s cache-om v `embedding_cache.jsonl`), cosine proti
`preference_embedding.json` → **top 30** (`shortlist_size`). Izbranim pripne
`embedding` + `embedding_score`. **Teh 30 zapiše v `seen_history`** — je edini
pisec, zato ne-izbrani kandidati dobijo drugo šanso v 14-dnevnem oknu.

### `3_rate_articles.py` — [3] vektorske ocene (LLM, plačljivo)
En klic Sonneta (`claude-sonnet-5`, `json_schema`, `thinking=disabled`) oceni
vseh 30: vsakemu **vektor 0..10** po kategorijah. V prompt gre **celotna**
vsebina `categories.yaml` na kategorijo dobesedno (definicija, kaj NI, primeri),
plus rezerviran ključ `Case_studies` kot few-shot primeri. Imena/vrstni red iz
`preferences.yaml`. Članek nima negativnih ocen — negativnost pripada le
preferencam. Izhod: `rated_DATE.jsonl`.

### `4_article_selection.py` — [4] ranking (zastonj)
Čista matematika. `RMSD = sqrt(mean_t((A[t] − P[t])²))` čez unijo kategorij
(manjkajoča = 0); manjši = boljše ujemanje. Vrne **top M** (privzeto 10), doda
polje `mrsd`. Vhod bere tolerantno kot JSON seznam **ali** JSONL.

### `5_synthesize_digest.py` — [5] sinteza + vault (LLM, plačljivo)
En klic Sonneta prebere naslove + abstracte (≤2000 zn.) + per-članek vektor →
**500–800 besed personalizirane sinteze** + 2 povezovalna stavka na članek.
Prompt vključuje bralčeve preference in definicije kategorij, prebrane ob vsakem
runu — sprememba utežev takoj učinkuje. Preostanek dokumenta (naslov, meta,
viden `Vektor`, prazna `Ocena`, blurb, **cel abstract**, DOI/vir) sestavi
**čist Python — 0 tokenov**; abstraktov LLM na izhodu sploh ne vidi.

### `6_cleanup.py` — [6] pospravljanje (zastonj)
(A) iz `selected_DATE.json` zapiše embeddinge final-10 v `shown_embeddings.json`
(substrat učenja koraka [0]); (B) obreže `seen_history.json` na `--max-history`;
(C) opcijsko pošlje mail prek Gmail SMTP (App Password iz `GMAIL_APP_PASSWORD`,
prejemniki iz `mailing_list.yaml`; brez gesla graciozno preskoči); (D) pobriše
**vse** v `Data/Temp/`.

### `embedding.py` / `update_preferences.py` — pomožna modula
`embedding.py` je skupni SPECTER2 modul (embed/cache/cosine/rank + bootstrap +
nudge); uporabljata ga koraka [0] in [2]. Samostojno:
`--selftest` (sanity check) ali `--bootstrap` (zgradi preferenčni embedding).
`update_preferences.py` dela nudge `P[t] += α·(r/10)·(A[t] − P[t])`, α=0.1,
clamp ±10; kliče ga `harvest_feedback.py`.

---

## Stanje (`Data/`)

| Datoteka | Vloga |
|---|---|
| `categories.yaml` | **Edini vir domenskih podatkov**: `{ime: {definicija, search_terms}}`. `definicija` → rating/embedding prompt, `search_terms` → PubMed poizvedba. Rezerviran ključ `Case_studies` = few-shot primeri. Imena identična ključem v `preferences.yaml`. |
| `preferences.yaml` | Kategorialni preferenčni vektor `{kategorija: utež}` (float, clamp ±10; >0 gre tudi v poizvedbo, <0 averzija). Uči se iz feedbacka. |
| `preference_embedding.json` | 768-dim centroid všečkov (SPECTER2). Uči se le pozitivno. |
| `embedding_cache.jsonl` | Cache embeddingov po DOI/naslovu, rolling okno 1000. |
| `seen_history.json` | Spomin **obdelanih** člankov (30 na run). Piše korak [2], bere [1], obreže [6]. |
| `shown_embeddings.json` | Embeddingi 10 prikazanih člankov — substrat učenja embedding preference. |
| `journals.yaml` | Tier-lista revij + `bonus:` mapa (tie-breaker v coarse score). |
| `mailing_list.yaml` | `sender` + `recipients`. App password **ni** tu — v env `GMAIL_APP_PASSWORD`. |
| `feedback_state.json` | Že obdelani digesti (idempotenca feedbacka). |
| `config.yaml` | Edini vir nastavljivih parametrov: `days_back`, `max_candidates`, `retmax`, `shortlist_size`, `top_n`, `history_days`, email, NCBI ključ, embedding. (`selection_metric`, `mmr_lambda`, `history_max` so zaenkrat **mrtvi ključi** — koda jih ne bere.) |

## Odvisnosti

| Paket | Za kaj | |
|---|---|---|
| `requests` | scraping (korak [1]) | obvezno |
| `pyyaml` | branje yaml stanja | obvezno |
| `numpy` | embedding matematika | obvezno |
| `torch`, `transformers`, `adapters` | SPECTER2 (korak [2]) | obvezno |
| `anthropic` | LLM koraka [3] in [5] | obvezno |

## Opombe

- Za dodajanje kategorije jo dopiši v `categories.yaml` **in** `preferences.yaml` z istim ključem.
- **Windows pasti:** `HF_HUB_DISABLE_SYMLINKS=1` je nastavljen v `embedding.py`
  pred importom (sicer `WinError 1314`); model se prvič prenese ~440 MB.
  Opozorilo `adapters` knjižnice *"none are activated for the forward pass"* je
  nedolžen kozmetični šum — adapter dejansko teče.
- **Embeddingi so anizotropni** — absolutni cosine je napihnjen (celo nesorodni
  pari ~0.8). Zato vedno rangiramo relativno, nikoli s pragom na absolutni
  vrednosti.
- **Kadenca:** za samodejni zagon poveži `run_digest.bat` z Windows Task
  Schedulerjem (npr. 7-dnevna kadenca), delovni imenik = koren projekta. V tem
  primeru odstrani `pause` iz `.bat`, sicer naloga visi in čaka na tipko.
