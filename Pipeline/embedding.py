#!/usr/bin/env python3
"""Skupni embedding modul (SPECTER2) -- uporabljata ga koraka [2] in [0].

  [2] RECALL:  embeddiraj ~400 kandidatov (s cache-om) -> cosine vs preference_embedding
               -> top 30.  (embed_articles + rank_articles)
  [0] UCENJE:  po feedbacku nudge-aj preference_embedding proti vsseckom.
               (update_preference_embedding); cold-start: bootstrap_from_categories.

Model: allenai/specter2_base + 'allenai/specter2' proximity adapter (768-dim, CLS pooling).
Vhod modela: "naslov" + tokenizer.sep_token + "abstract" (SPECTER2 format).

Opombe (glej pogovor / TODO.md):
  - Windows: HF cache brez symlinkov (WinError 1314) -> spodaj nastavimo HF_HUB_DISABLE_SYMLINKS.
  - Embeddingi so ANIZOTROPNI: absolutni cosine je napihnjen (celo nesorodno ~0.8).
    Zato VEDNO rangiramo relativno (kdo je najblizji), nikoli prag na absolutni vrednosti.
  - Ocene so -10..10; preference_embedding uci LE pozitivno (rating>0 vlece; rating<=0 brez
    premika). Averzije nosi kategorialni vektor (preferences.yaml) -- delitev dela.

Zagon (samostojno):
  python Pipeline/embedding.py --selftest      # sanity check na 3 abstraktih
  python Pipeline/embedding.py --bootstrap     # zgradi Data/preference_embedding.json
"""
from __future__ import annotations

import os
# MORA biti pred importom huggingface_hub (drugace WinError 1314 pri prenosu modela).
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS", "1")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

import json
import re
import datetime as dt

import numpy as np

# --- konstante ---------------------------------------------------------------
MODEL_NAME = "allenai/specter2_base"
ADAPTER_NAME = "allenai/specter2"        # proximity adapter (sorodnost clankov)
DIM = 768
MAX_LENGTH = 512                          # SPECTER2 kontekst; naslov+abstract skoraj vedno zadosca
CACHE_FILE = "Data/embedding_cache.jsonl"
MAX_CACHE = 1000                          # rolling okno: obdrzi zadnjih N clankov (kot seen_history)
PREF_FILE = "Data/preference_embedding.json"
CATEGORIES_FILE = "Data/categories.yaml"
PREFERENCES_FILE = "Data/preferences.yaml"
MODEL_TAG = f"{MODEL_NAME}+proximity"     # oznaka v cache/pref (ne mesaj razlicnih modelov)

# --- lazy nalaganje modela (~440 MB prvic, potem cache) ----------------------
_tokenizer = None
_model = None


def _load():
    """Nalozi tokenizer + model + proximity adapter enkrat na proces."""
    global _tokenizer, _model
    if _model is None:
        from transformers import AutoTokenizer
        from adapters import AutoAdapterModel
        _tokenizer = AutoTokenizer.from_pretrained(MODEL_NAME)
        _model = AutoAdapterModel.from_pretrained(MODEL_NAME)
        _model.load_adapter(ADAPTER_NAME, source="hf", load_as="proximity", set_active=True)
        # set_active=True ZE aktivira adapter (active_adapters == Stack[proximity]).
        # Ekspliciten klic je le belt-and-suspenders. OPOMBA: adapters 1.3.0 vseeno
        # izpise "none are activated for the forward pass" -- to je NEDOLZEN kozmeticni
        # sum knjiznice; adapter DEJANSKO tece (embeddingi se razlikujejo od base, cos~0.96).
        _model.set_active_adapters("proximity")
        _model.eval()
    return _tokenizer, _model


# --- osnovni embedding -------------------------------------------------------
def embed_texts(texts: list[str], batch_size: int = 16) -> np.ndarray:
    """Vrne (N, 768) float32 matriko CLS embeddingov za ze-formatirane tekste."""
    if not texts:
        return np.zeros((0, DIM), dtype=np.float32)
    import torch
    tok, model = _load()
    chunks = []
    for i in range(0, len(texts), batch_size):
        batch = texts[i:i + batch_size]
        inp = tok(batch, padding=True, truncation=True, max_length=MAX_LENGTH,
                  return_tensors="pt", return_token_type_ids=False)
        with torch.no_grad():
            out = model(**inp)
        chunks.append(out.last_hidden_state[:, 0, :].cpu().numpy())  # [CLS] = prvi token
    return np.vstack(chunks).astype(np.float32)


def _normalize_title(title: str) -> str:
    """Kot normalize_title v 1_search_articles.py (za enak dedup/cache kljuc)."""
    return re.sub(r"[^a-z0-9]", "", (title or "").lower())


def article_key(art: dict) -> str:
    """Zrcali dedup_key iz 1_search_articles.py: doi, sicer 'title:'+normaliziran naslov."""
    doi = (art.get("doi") or "").strip().lower()
    return doi if doi else "title:" + _normalize_title(art.get("title"))


def article_text(art: dict) -> str:
    """SPECTER2 vhod: naslov + [SEP] + abstract."""
    tok, _ = _load()
    title = (art.get("title") or "").strip()
    abstract = (art.get("abstract") or "").strip()
    return title + tok.sep_token + abstract


# --- cache (jsonl po kljucu; preskoci ze izracunane med runi) -----------------
def load_cache(path: str = CACHE_FILE) -> dict[str, np.ndarray]:
    """Prebere cache -> {key: embedding}. Uposteva samo zapise trenutnega MODEL_TAG.

    Vrstni red v datoteki = recency (najstarejsi zgoraj, najnovejsi spodaj); dict ohrani
    ta vrstni red. Robustno: prazne/pokvarjene/tuje-model vrstice preskoci.
    """
    cache: dict[str, np.ndarray] = {}
    if not os.path.exists(path):
        return cache
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "_comment" in rec or rec.get("model") != MODEL_TAG:
                continue
            emb = rec.get("embedding")
            if isinstance(emb, list) and len(emb) == DIM:
                cache[rec["key"]] = np.asarray(emb, dtype=np.float32)
    return cache


def save_cache(cache: dict[str, np.ndarray], path: str = CACHE_FILE) -> None:
    """Prepise cel cache (en zapis na vrstico), v obstojecem vrstnem redu (recency)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for key, emb in cache.items():
            f.write(json.dumps({"key": key, "model": MODEL_TAG,
                                "embedding": [round(float(x), 6) for x in emb]}) + "\n")


def embed_articles(arts: list[dict], use_cache: bool = True,
                   max_cache: int = MAX_CACHE) -> dict[str, np.ndarray]:
    """Vrne {article_key: embedding}; izracuna le manjkajoce.

    Rolling okno (kot seen_history): vsak clanek tega runa se prestavi na dno cache-a
    (najnovejsi), nato obdrzimo le zadnjih max_cache zapisov. Tako se cache ne siri neomejeno;
    nedavno videni clanki ostanejo, davno videni izpadejo z vrha.
    """
    cache = load_cache() if use_cache else {}
    todo = [a for a in arts if article_key(a) not in cache]
    if todo:
        new_embs = embed_texts([article_text(a) for a in todo])
        for a, e in zip(todo, new_embs):
            cache[article_key(a)] = e
    # premakni vse clanke tega runa na dno (najnovejsi) -> pop + ponovni vstavek
    for a in arts:
        k = article_key(a)
        cache[k] = cache.pop(k)
    # rezultat zgradimo PRED obrezovanjem (letosnji clanki so vedno vkljuceni)
    result = {article_key(a): cache[article_key(a)] for a in arts}
    # rolling okno: obdrzi le zadnjih max_cache (spodnje = najnovejse)
    if len(cache) > max_cache:
        cache = dict(list(cache.items())[-max_cache:])
    if use_cache:
        save_cache(cache)
    return result


# --- podobnost / rangiranje --------------------------------------------------
def cosine(a: np.ndarray, b: np.ndarray) -> float:
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    if na == 0 or nb == 0:
        return 0.0
    return float(a @ b / (na * nb))


def cosine_scores(pref: np.ndarray, mat: np.ndarray) -> np.ndarray:
    """Vektoriziran cosine med pref (768,) in vsako vrstico mat (N,768) -> (N,)."""
    if mat.shape[0] == 0:
        return np.zeros((0,), dtype=np.float32)
    pn = pref / (np.linalg.norm(pref) or 1.0)
    mn = mat / (np.linalg.norm(mat, axis=1, keepdims=True) + 1e-12)
    return (mn @ pn).astype(np.float32)


def rank_articles(arts: list[dict], pref: np.ndarray, use_cache: bool = True) -> list[dict]:
    """Doda vsakemu clanku 'embedding_score' (cosine vs pref) in vrne sortirane (padajoce)."""
    key2emb = embed_articles(arts, use_cache=use_cache)
    mat = np.vstack([key2emb[article_key(a)] for a in arts]) if arts else np.zeros((0, DIM))
    scores = cosine_scores(pref, mat)
    for a, s in zip(arts, scores):
        a["embedding_score"] = round(float(s), 6)
    return sorted(arts, key=lambda a: a["embedding_score"], reverse=True)


# --- preference embedding: bootstrap + ucenje + I/O ---------------------------
def bootstrap_from_categories(categories: dict, prefs: dict) -> np.ndarray:
    """Cold-start: utezeno povprecje embeddingov DEFINICIJ kategorij.

    Utezi = pozitivni deli preferenc (negativne -> 0; averzije nosi kategorialni
    vektor, ne embedding). Vsako definicijo embeddiramo kot naslov(=ime)+[SEP]+definicija.
    """
    # samo prave kategorije (dict z 'definicija'); preskoci npr. 'Case_studies' (few-shot seznam)
    cats = [c for c, e in categories.items() if isinstance(e, dict) and "definicija" in e]
    weights = np.array([max(0.0, float(prefs.get(c, 0.0))) for c in cats], dtype=np.float32)
    if weights.sum() == 0:
        weights = np.ones(len(cats), dtype=np.float32)   # brez preferenc -> enakomerno
    # categories[c] je {definicija, search_terms}; za embedding rabimo le definicijo
    texts = [{"title": c.replace("_", " "), "abstract": categories[c]["definicija"]}
             for c in cats]
    embs = embed_texts([article_text(t) for t in texts])
    centroid = (weights[:, None] * embs).sum(axis=0) / weights.sum()
    return centroid.astype(np.float32)


def update_preference_embedding(pref: np.ndarray, emb: np.ndarray,
                                rating: float, alpha: float = 0.1) -> np.ndarray:
    """Nudge proti vssecku. Ocena -10..10, LE pozitivno vlecenje (nikoli odrivanje).

    P += alpha * (rating/10) * (emb - P);  rating<=0 -> max(0,rating)=0 -> brez premika.
    """
    scale = alpha * max(0.0, float(rating)) / 10.0
    return (pref + scale * (emb - pref)).astype(np.float32)


def load_preference(path: str = PREF_FILE) -> np.ndarray | None:
    """Prebere preference_embedding.json (vektor kot list) -> (768,) ali None, ce ga ni."""
    if not os.path.exists(path):
        return None
    data = json.load(open(path, encoding="utf-8"))
    vec = data.get("vector")
    if not isinstance(vec, list) or len(vec) != DIM:
        return None
    if data.get("model") not in (MODEL_TAG, None):
        print(f"[opozorilo] {path}: model '{data.get('model')}' != '{MODEL_TAG}'.")
    return np.asarray(vec, dtype=np.float32)


def save_preference(pref: np.ndarray, path: str = PREF_FILE, n_liked_seen: int = 0) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    data = {
        "model": MODEL_TAG,
        "dim": DIM,
        "n_liked_seen": n_liked_seen,
        "updated": dt.date.today().isoformat(),
        "vector": [round(float(x), 6) for x in pref],
    }
    json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=None)


# --- CLI: selftest + bootstrap ----------------------------------------------
def _cli():
    import argparse
    ap = argparse.ArgumentParser(description="SPECTER2 embedding modul (selftest/bootstrap).")
    ap.add_argument("--selftest", action="store_true", help="sanity check na 3 abstraktih")
    ap.add_argument("--bootstrap", action="store_true",
                    help="zgradi Data/preference_embedding.json iz categories+preferences")
    args = ap.parse_args()

    if args.selftest:
        arts = [
            {"title": "Genome-wide association study of type 2 diabetes", "doi": "x1",
             "abstract": "GWAS across 400,000 individuals identifies risk loci for T2D."},
            {"title": "Population genetics of complex trait heritability", "doi": "x2",
             "abstract": "Population-scale sequencing estimates SNP heritability of complex traits."},
            {"title": "Mechanical properties of graphene-reinforced concrete", "doi": "x3",
             "abstract": "Compressive strength gains in cement composites with graphene oxide."},
        ]
        embs = embed_articles(arts, use_cache=False)
        e = [embs[article_key(a)] for a in arts]
        print(f"shape: {e[0].shape}")
        print(f"cos(genetika1, genetika2) = {cosine(e[0], e[1]):.3f}  (naj bo VISOK)")
        print(f"cos(genetika1, beton)     = {cosine(e[0], e[2]):.3f}  (naj bo NIZEK)")

    if args.bootstrap:
        import yaml
        categories = yaml.safe_load(open(CATEGORIES_FILE, encoding="utf-8"))
        prefs = yaml.safe_load(open(PREFERENCES_FILE, encoding="utf-8")) or {}
        pref = bootstrap_from_categories(categories, prefs)
        save_preference(pref, n_liked_seen=0)
        print(f"Bootstrap -> {PREF_FILE}  (dim={pref.shape[0]}, norm={np.linalg.norm(pref):.3f})")

    if not (args.selftest or args.bootstrap):
        ap.print_help()


if __name__ == "__main__":
    _cli()
