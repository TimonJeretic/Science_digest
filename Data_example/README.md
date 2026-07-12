# Data_example — predloge celotnega podatkovnega sloja (nova, embedding pipeline)

Ta mapa je **ilustracija ideje**: kako izgleda vsak fajl v `Data/` po prehodu na
embedding-based pipeline. Ni v uporabi ob runu — pravi fajli živijo v `Data/`
(gitignorirani). Ko postavljaš sistem, kopiraj + izpolni ustrezne datoteke v `Data/`.

Legenda:
- ✍️  **ti urejaš** (ročne predloge — semena, definicije, nastavitve)
- 🤖  **sistem generira/uči** (ne urejaj ročno; tu le za prikaz formata)
- 🆕  **novo v embedding pipeline**

| Datoteka | Vir | Kdo | Vloga |
|---|---|---|---|
| `categories.yaml` | korak [3] rating | ✍️ | 14 kategorij + definicije (gredo v rating prompt) |
| `preferences.yaml` | korak [0] učenje | ✍️ začne, 🤖 uči | kategorialni preferenčni vektor (−10..10) |
| `journals.yaml` 🆕 | korak [1] coarse | ✍️ | tieri revij → bonus v coarse filtru (»dobre revije«) |
| `mailing_list.yaml` | korak [6] mail | ✍️ | pošiljatelj + prejemniki (geslo v env `GMAIL_APP_PASSWORD`) |
| `config.yaml` | vsi koraki | ✍️ | prepiše privzetke (okno, velikosti, embedding model …) |
| `preference_embedding.json` 🆕 | korak [0] učenje | 🤖 | naučen embedding-profil (centroid všečkov) |
| `shown_embeddings.json` 🆕 | korak [6] → [0] | 🤖 | embeddingi prikazanih 10 (substrat za feedback naslednjič) |
| `seen_history.json` | korak [1]/[6] | 🤖 | spomin že **API-jem obdelanih** člankov (dedup) |
| `feedback_state.json` | korak [0] | 🤖 | idempotenca feedbacka (obdelani digesti) |
| `embedding_cache.jsonl` 🆕 | korak [2] | 🤖 | cache embeddingov po DOI (da ne računamo dvakrat) |
| `candidates_DATE.jsonl` | korak [1]/[2] | 🤖 | ~400 kandidatov (+ embedding + embedding_score) |
| `rated_DATE.jsonl` | korak [3] | 🤖 | ~30 shortlist + `vector` (Sonnetove ocene) |
| `selected_DATE.json` | korak [4] | 🤖 | finalnih 10 + `mrsd` |

## Dve pomembni semantiki (nova pipeline)

**`seen_history.json` = kar je šlo na API.** V spomin gre finalnih ~30 (shortlist, ki jih
oceni Sonnet), NE vseh 400. Tako dobi ~370 ne-ocenjenih kandidatov **še eno šanso**, da
naslednjič pridejo v top 30 — a noben članek ne gre dvakrat na Sonnet. (Okno je 14 dni.)

**`shown_embeddings.json` = substrat učenja.** Feedback lahko podaš le za prikazanih 10
(tam je v vaultu `**Ocena:**`). Zato ob izpisu shranimo embeddinge teh 10; naslednji teden
korak [0] prebere tvoje ocene iz vaulta, jih poveže po DOI z embeddingom in nudge-a
`preference_embedding.json`. Dva ločena preferenčna objekta se učita hkrati:
kategorialni (`preferences.yaml`) in embedding (`preference_embedding.json`).
