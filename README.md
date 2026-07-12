# Science Digest

Avtomatiziran znanstveni digest. Vsakih ~7 dni pregleda novice iz zadnjih nekaj
dni na izbranih področjih (bioinformatika, genetika, molekularna biologija/
biokemija, AI/ML …), izbere ~10 najbolj relevantnih člankov glede na uporabnikove
preference, napiše celostno sintezo v Obsidian vault in se **uči iz feedbacka**
(ocen, ki jih uporabnik vpiše med branjem).

Jedro: vsak članek dobi **vektor ocen** (0..10 po kategorijah), uporabnik nosi
**preferenčni vektor** (−10..10); ujemanje obeh (MRSD) = ocena relevantnosti.
Feedback nudge-a preferenčni vektor proti vektorjem všečnih člankov.

---

## Organizacija projekta

```
Science digest/
├── Pipeline/                 # vse Python skripte (oštevilčene po vrstnem redu)
│   ├── 0_run_science_digest.py   orkestrator (vstopna točka)
│   ├── 1_search_articles.py      korak 1: scraping
│   ├── 2_rate_articles.py        korak 2: vektorske ocene (LLM)
│   ├── 3_article_selection.py    korak 3: MRSD ranking
│   ├── 4_synthesize_digest.py    korak 4: sinteza + vault (LLM)
│   ├── harvest_feedback.py       korak 0: poberi ocene
│   └── update_preferences.py     pomožno (nudge preferenc)
├── Data/                     # vse stanje in vmesne datoteke
│   ├── categories.yaml           imena + definicije kategorij (za rating prompt)
│   ├── preferences.yaml          preferenčni vektor (uči se)
│   ├── seen_history.json         spomin pokazanih člankov (brez ponavljanja)
│   ├── feedback_state.json       obdelani digesti (idempotenca)
│   ├── config.yaml               (opcijsko) teme/keywords, days_back …
│   └── Temp/                     candidates_/rated_/selected_* (dnevne, izbrisane po runu)
├── News_digest_vault/    Obsidian vault; en digest na run
├── README.md
└── CLAUDE.md
```

**Pomembno:** skripte poganjaj iz **korena projekta** (ne iz `Pipeline/`).
Skripte se med sabo kličejo po absolutni poti, **stanje pa berejo/pišejo relativno
na delovni imenik** — tj. v `Data/`.

---

## Hiter zagon

```bash
pip install requests pyyaml anthropic          # odvisnosti
set ANTHROPIC_API_KEY=sk-...                    # rabita koraka 2 in 4 (Windows)
python Pipeline/0_run_science_digest.py --email tvoj@email.com
```

- `--top N` — koliko člankov v digest (privzeto 10).
- `--days N` — okno zajema v dneh (privzeto iz `Data/config.yaml` / 7).
- `--skip-feedback` — preskoči korak 0.

Digest pristane v `News_digest_vault/YYYY-MM-DD-digest.md`. Med
branjem v Obsidianu vpiši oceno v vrstico `**Ocena (−10..10):**` k člankom —
naslednji run jih pobere in posodobi preference.

---

## Koraki (vrstni red izvajanja)

Orkestrator `0_run_science_digest.py` požene korake 0→4 sekvenčno in med njimi
uskladi vmesne datoteke (imenovane po datumu, vse v `Data/Temp/`):

```
candidates_DATE.jsonl → rated_DATE.jsonl → selected_DATE.json → vault/*.md
```

### `0_run_science_digest.py` — orkestracija
Vstopna točka. Sekvenčno požene vseh 5 korakov, vsakemu eksplicitno poda vhod/izhod
(da ni neujemanja datumov), preveri `ANTHROPIC_API_KEY` **pred** prvim plačljivim
korakom in se ustavi ob prvi napaki.

### `harvest_feedback.py` — Korak 0: poberi feedback (zastonj)
Teče **na začetku** pipeline-a. Poišče digeste v vaultu
(`News_digest_vault/*-digest.md`), iz vsakega parsira pare
(`**Vektor:**`, `**Ocena:**`) po člankih in prek `update_preferences.py`
nudge-a `Data/preferences.yaml`. Idempotenca prek `Data/feedback_state.json`
(isti digest ne uči dvakrat). Prazna ocena = članek preskočen. Teče PRED
ratingom, da ta uporabi že posodobljene preference.

### `1_search_articles.py` — Korak 1: scraping + coarse filter (zastonj)
Zajame članke iz **PubMed** (E-utilities; vključno z Nature družino) in
**bioRxiv** za zadnjih N dni. Coarse filter brez LLM-a: odvrže brez-abstracta /
corrections / errata / off-topic; grobo oceni (`naslov_hits*3 + abstract_hits +
recency`); deduplicira po DOI/naslovu; izloči že pokazane (spomin
`Data/seen_history.json`, brez ponavljanja med digesti). Izhod: **top 25
kandidatov** v `Data/Temp/candidates_DATE.jsonl`.

### `2_rate_articles.py` — Korak 2: vektorske ocene (LLM, plačljivo)
En klic Sonneta (`claude-sonnet-5`, structured outputs) oceni vseh 25 kandidatov:
vsakemu da **vektor ocen 0..10** po kategorijah. Imena kategorij bere iz
`Data/preferences.yaml`, njihove definicije iz `Data/categories.yaml` (gredo v
prompt). Članek nima negativnih ocen — negativnost pripada le preferencam. Izhod:
`Data/Temp/rated_DATE.jsonl` (kandidat + polje `vector`).

### `3_article_selection.py` — Korak 3: ranking (zastonj)
Čista matematika. Za vsak ocenjen članek izračuna **MRSD** (root-mean-square
deviation) med njegovim vektorjem in preferenčnim vektorjem (unija tem, manjkajoča
= 0). Manjši MRSD = boljše ujemanje. Vrne **top M** (privzeto 10). Vhod prebere
tolerantno kot JSON seznam **ali** JSONL (izhod koraka 2 je JSONL). Izhod:
`Data/Temp/selected_DATE.json`.

### `4_synthesize_digest.py` — Korak 4: sinteza + vault (LLM, plačljivo)
En klic Sonneta (`thinking=adaptive`, effort low) prebere naslove+abstracte izbranih
člankov in napiše **500–800 besed celostne sinteze** (povezave, kaj je res novega,
katere 1–3 se najbolj splača prebrati). Nato **čist Python (0 tokenov)** sestavi
dokument: sinteza na vrhu + za vsak članek naslov, meta, **viden vektor**, prazna
**Ocena**, cel abstract in DOI/vir linki. Zapiše v
`News_digest_vault/YYYY-MM-DD-digest.md`.

### `update_preferences.py` — pomožno (kliče ga korak 0)
Nudge preferenc: `P[t] += α·(r/10)·(A[t] − P[t])`, α=0.1, clamp ±10. Vhod je
seznam `{"vector": A, "rating": r}` (r ∈ [−10, 10]). Ne kliče se neposredno v
pipeline-u — pokliče ga `harvest_feedback.py`.

---

## Stanje (`Data/`)

| Datoteka | Vloga |
|---|---|
| `categories.yaml` | Imena + definicije 14 kategorij; definicije gredo v rating prompt. Imena morajo biti identična ključem v `preferences.yaml`. |
| `preferences.yaml` | Preferenčni vektor `{kategorija: vrednost}` (float, clamp ±10). Uči se iz feedbacka. |
| `seen_history.json` | Spomin že pokazanih člankov (zadnjih ~30 dni), da se ne ponavljajo. |
| `feedback_state.json` | Seznam že obdelanih digestov (idempotenca feedbacka). |
| `config.yaml` | (opcijsko) teme/keywords, `days_back`, `max_candidates`, email, NCBI ključ. Privzetki so vgrajeni v `1_search_articles.py`. |

## Odvisnosti
- `requests` — scraping (korak 1). **Obvezno.**
- `pyyaml` — branje `config.yaml`/`preferences.yaml`/`categories.yaml`. Obvezno za korake 0/2/3.
- `anthropic` — LLM koraka 2 in 4.
- Ostalo: standardna knjižnica.

## Opombe
- **Kategorije** so definirane v `Data/categories.yaml` (14 kategorij: comp/klinična
  genetika, mol. biologija/biokemija, bioinformatika, AI/ML, rak, evolucija, medicina,
  zdravje/dolgoživost, lab metode, strukturna biologija, farmakologija, imunologija/
  mikrobiom, single-cell omika). Korak 2 bere imena iz `preferences.yaml`, definicije
  od tam; za dodajanje kategorije jo dopiši v oba fajla z istim ključem.
- **Kadenca:** za samodejni zagon poveži `0_run_science_digest.py` z Windows Task
  Schedulerjem (npr. 7-dnevna kadenca). Delovni imenik nastavi na koren projekta.
