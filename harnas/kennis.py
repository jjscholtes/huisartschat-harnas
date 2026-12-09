"""Kennislaag: bronnen laden en doorzoeken (trefwoord + betekenis + reranking), ICPC-tabel.

Zoeken op trefwoord (BM25) werkt altijd. Hybride zoeken (BM25 + embeddings) staat
standaard op 'auto' (kiest het actieve embedding-model in LM Studio); zet
HARNAS_EMBED_MODEL=off om alleen BM25 te gebruiken, of HARNAS_RERANK=1 voor extra LLM-reranking.
"""

from array import array
import hashlib
import json
import math
import os
import re
import sys
import operator
import threading
import time
import unicodedata
from collections import Counter
from pathlib import Path

from . import llm

try:  # optioneel: veel sneller cosinus-berekenen; zonder numpy valt alles terug op pure Python
    import numpy as _np
except ImportError:  # pragma: no cover
    _np = None

ROOT = Path(__file__).resolve().parent.parent
KENNIS = ROOT / "kennis"
EMBED_MODEL = os.environ.get("HARNAS_EMBED_MODEL", "auto")
RERANK = os.environ.get("HARNAS_RERANK", "")

STOP = set("""de het een en of in op van voor met bij is zijn wat welke hoe wordt worden niet ook als aan te dat
die dit er naar volgens nhg je u ik mijn me heb heeft kan kunnen moet moeten door om tot over sinds al nog
maar dan wel geen zo hij zij ze we wij jaar dag dagen week weken keer graag vraag beste dokter groet zonder""".split())

ZWAKKE_TERMEN = set("""man mannen vrouw vrouwen kind kinderen patient volwassene volwassenen ouderen oudere
mg ml mcg mmol dd per uur keer maal dosis doses dosering kuur middel middelen medicatie medicijnen behandeling
advies adviseer adviseert adviseren geadviseerd beleid standaard standaarden richtlijn richtlijnen
nederlandse voorkeur voorkeursbehandeling kompas farmacotherapeutisch nhg maand maanden
keus keuze eerste tweede derde 1e 2e 3e direct sinds gisteren vandaag klachten last arts huisarts dokter
vaak hoeveel weinig veel welk welke geef geven geeft gebruik gebruiken gebruikt neem nemen neemt
raad raden schrijf schrijven start starten""".split())
ZWAKKE_STAMMEN = {w[:6] for w in ZWAKKE_TERMEN if len(w) > 6}

# leken- en vaktaal naar elkaar (aanvulling op de trefwoorden per fragment)
SYNONIEMEN = {
    "middenoorontsteking": ["otitis", "oma"], "oorontsteking": ["otitis", "oma"], "oorpijn": ["otitis", "oma"],
    "blaasontsteking": ["cystitis", "urineweginfectie"], "plassen": ["cystitis", "urineweginfectie"],
    "longontsteking": ["pneumonie"], "suikerziekte": ["diabetes"], "suiker": ["diabetes"],
    "cholesterol": ["ldl"], "bloeddruk": ["hypertensie"], "keelontsteking": ["keelpijn"],
    "oma": ["otitis"], "uwi": ["urineweginfectie"], "dm2": ["diabetes"],
}

DREMPELS = {
    "NHG-Standaard": {"min_bm": 4.0, "min_cos": 0.54, "rel_bm": 0.32, "rel_score": 0.45, "cos_gap": 0.10},
    "NHG-aanvullend": {"min_bm": 5.5, "min_cos": 0.56, "rel_bm": 0.40, "rel_score": 0.50, "cos_gap": 0.08},
    "Farmacotherapeutisch Kompas": {"min_bm": 6.0, "min_cos": 0.58, "rel_bm": 0.45, "rel_score": 0.55, "cos_gap": 0.06},
    "patiëntinformatie": {"min_bm": 6.0, "min_cos": 0.58, "rel_bm": 0.45, "rel_score": 0.55, "cos_gap": 0.08},
    "specialistische richtlijn (2e lijn)": {"min_bm": 8.0, "min_cos": 0.60, "rel_bm": 0.50, "rel_score": 0.60, "cos_gap": 0.06},
}


def basis(t):
    t = unicodedata.normalize("NFKD", t)
    return "".join(c for c in t if not unicodedata.combining(c)).lower()


def _is_zwak(t):
    if t.startswith("~"):
        raw = t[1:]
        return raw in ZWAKKE_STAMMEN or raw in ZWAKKE_TERMEN or raw.isdigit()
    return t in ZWAKKE_TERMEN or t.isdigit()


def tokens(t, uitbreiden=True):
    woorden = [w for w in re.findall(r"[a-z0-9]+", basis(t)) if w not in STOP and len(w) > 1]
    if uitbreiden:
        extra = [s for w in woorden for s in SYNONIEMEN.get(w, [])]
        woorden += extra
    # prefix van 6 tekens als extra token voor lange vervoegingen (bv. 'antibiotica' <-> 'antibioticum', 'dosering' <-> 'doseringen')
    return woorden + ["~" + w[:6] for w in woorden if len(w) > 6]


def _kies_embed_model():
    val = (EMBED_MODEL or "").strip()
    if val.lower() in ("", "off", "none", "0", "false"):
        return None
    if val.lower() == "auto":
        geladen, alle = llm.embed_modellen()
        meertalig_gel = [m for m in geladen if "nomic" not in m.lower()]
        meertalig_alle = [m for m in alle if "nomic" not in m.lower()]
        if meertalig_gel:
            return meertalig_gel[0]
        if meertalig_alle:
            return meertalig_alle[0]
        return geladen[0] if geladen else (alle[0] if alle else None)
    return val


def embed_status():
    """Lichtgewicht status van het embedding-model (start geen embedding-berekening)."""
    gekozen = _kies_embed_model()
    return {"instelling": EMBED_MODEL, "model": gekozen, "actief": bool(gekozen)}


def _norm_vec(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _dot(a, b):
    return sum(map(operator.mul, a, b))


def _cos(a, b):
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / (na * nb or 1)


# vragen naar keuze, dosering of duur van een middel: fragmenten met doseringen (tabellen, behandelkaarten) horen vooraan
_MIDDEL_VRAAG_RE = re.compile(
    r"\b(?:keus|keuze|dosering|dosis|doseer\w*|antibiotic\w*|antibioticum|middel\w*|medicijn\w*|geneesmiddel\w*|"
    r"hoe lang|duur|kuur|beleid|behandel\w*|voorschrijv\w*)\b")
_DOSIS_RE = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:mg|mcg|g|ml)\b|\b\d+\s*dd\b|\b\d+\s*(?:dagen|weken)\b", re.I)
MIDDEL_BOOST = 0.10


# Comorbiditeit: een waarde of term in de vraag die bij een tweede standaard hoort (bv. creatinine bij een cystitisvraag).
# Zonder zo'n cue wint de hoofdstandaard alle plekken en komt bv. dosisaanpassing bij nierfunctie nooit in de bronnen.
# (cue-patroon op accentloze tekst, standaard waaruit extra fragmenten komen, zoektekst binnen die standaard)
COMORBIDITEIT_CUES = [
    (r"\b(?:creatinine|egfr|nierfunctie|nierinsufficientie|creatinineklaring|klaring)\b", "Chronische nierschade",
     "nierfunctie eGFR creatinine chronische nierschade"),
]


def comorbiditeit_cues(vraag):
    """Lijst (standaardnaam, extra zoektekst) van tweede standaarden waar de vraag naar verwijst."""
    vb = basis(vraag)
    return [(std, zoek) for patroon, std, zoek in COMORBIDITEIT_CUES if re.search(patroon, vb)]


def _kop_boost(kern_q, f):
    if not kern_q:
        return 0.0
    koptekst = set(tokens(" ".join([f.get("standaard", ""), f.get("onderwerp", ""),
                                    " ".join(f.get("trefwoorden", []))]), uitbreiden=False))
    treffers = sum(1 for t in kern_q if t in koptekst)
    return 0.18 * (treffers / len(kern_q))


def _mismatch_straf(vraag_basis, f):
    straf = 1.0
    kop = basis(" ".join([f.get("standaard", ""), f.get("onderwerp", ""), f.get("doelgroep", ""),
                          (f.get("url") or "").replace("-", " ")]))
    if re.search(r"\b(?:type 2|dm2|diabetes 2)\b", vraag_basis) and "type 1" in kop and "type 2" not in kop:
        straf *= 0.35
    elif re.search(r"\b(?:type 1|dm1|diabetes 1)\b", vraag_basis) and "type 2" in kop and "type 1" not in kop:
        straf *= 0.35
    if re.search(r"\bzwanger", vraag_basis) and not re.search(r"\bniet[- ]zwanger", vraag_basis) and "niet zwanger" in kop:
        straf *= 0.5
    is_kind_q = bool(re.search(r"\b(?:baby|zuigeling|kind|kinderen|peuter|maanden)\b", vraag_basis))
    is_volw_q = bool(re.search(r"\b(?:volwassen|volwassene|volwassenen|oudere|ouderen)\b", vraag_basis))
    kop_kind = bool(re.search(r"\b(?:kind|kinderen|zuigeling|baby|peuter)\b", kop))
    kop_volw = bool(re.search(r"\b(?:volwassen|volwassene|volwassenen|oudere|ouderen)\b", kop))
    if is_kind_q and kop_volw and not kop_kind:
        straf *= 0.65
    elif is_volw_q and kop_kind and not kop_volw:
        straf *= 0.65
    return straf


def _llm_rerank(vraag, fragmenten):
    schema = {"type": "object", "properties": {"relevant": {"type": "array", "items": {"type": "integer"}}},
              "required": ["relevant"]}
    lijst = "\n".join(f"{idx}. {f.get('standaard', '')} - {f.get('onderwerp', '')}: {f.get('tekst', '')[:180]}"
                      for idx, f in enumerate(fragmenten, 1))
    prompt = (f"Vraag: {vraag}\n\nKandidaten:\n{lijst}\n\n"
              "Geef de nummers van de kandidaten die inhoudelijk relevant zijn om deze vraag te beantwoorden, "
              "op volgorde van relevantie (meest relevant eerst). Geef een lege lijst als niets past.")
    res = llm.chat([{"role": "user", "content": prompt}], schema=schema, max_tokens=200)
    gekozen = []
    for n in res.get("relevant", []):
        if isinstance(n, int) and 1 <= n <= len(fragmenten) and n not in gekozen:
            gekozen.append(n)
    return gekozen


class Bronnen:
    def __init__(self, paden=None):
        self.fragmenten = []
        if paden is None:
            paden = sorted(KENNIS.glob("*.json"))
        for pad in paden:
            data = json.loads(Path(pad).read_text(encoding="utf-8"))
            for f in data.get("fragmenten", []):
                f.setdefault("bron", data.get("_toelichting", ""))
                f.setdefault("soort", "NHG-Standaard")
                self.fragmenten.append(f)
        self._docs = [tokens(self._doctekst(f), uitbreiden=False) for f in self.fragmenten]
        self._tf = [Counter(d) for d in self._docs]
        self._df = Counter(t for d in self._docs for t in set(d))
        # inverted index: term -> fragmenten die de term bevatten (BM25 hoeft dan niet alle documenten langs)
        self._post = {}
        for i, tf in enumerate(self._tf):
            for t in tf:
                self._post.setdefault(t, []).append(i)
        self._avg = sum(len(d) for d in self._docs) / max(len(self._docs), 1)
        self._obj_idx = {id(f): i for i, f in enumerate(self.fragmenten)}
        self._dosisrijk = [len(_DOSIS_RE.findall(f.get("tekst", ""))) >= 3 for f in self.fragmenten]
        self._vecs = None
        self._vecs_model = None
        self._embed_fout_tot = 0.0
        self._vec_lock = threading.Lock()

    @staticmethod
    def _doctekst(f):
        return " ".join([f.get("standaard", ""), f.get("onderwerp", ""), f.get("doelgroep", ""),
                         " ".join(f.get("trefwoorden", [])), f.get("tekst", "")])

    def _bm25(self, vraag, indices=None, k1=1.5, b=0.75):
        q = list(dict.fromkeys(tokens(vraag)))
        n = len(self._docs)
        doel = range(n) if indices is None else indices
        toegestaan = None if indices is None else set(indices)
        scores = dict.fromkeys(doel, 0.0)
        kern = set()
        for t in q:
            post = self._post.get(t)
            if not post:
                continue
            zwak = _is_zwak(t)
            gewicht = 0.2 if zwak else (0.3 if t.startswith("~") else 1.0)
            df = self._df[t]
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            for i in post:
                if toegestaan is not None and i not in toegestaan:
                    continue
                f = self._tf[i][t]
                scores[i] += gewicht * idf * f * (k1 + 1) / (f + k1 * (1 - b + b * len(self._docs[i]) / self._avg))
                if not zwak:
                    kern.add(i)
        for i in scores:
            if i not in kern:
                scores[i] = 0.0
        return scores

    def _embeddings(self, model):
        if not self.fragmenten:
            return []
        with self._vec_lock:
            if self._vecs is not None and self._vecs_model == model:
                return self._vecs
            slug = re.sub(r"[^a-z0-9]+", "_", model.lower()).strip("_")
            cache_dir = KENNIS / ".cache"
            meta_pad = cache_dir / f"{slug}.meta.json"
            bin_pad = cache_dir / f"{slug}.f32"
            teksten = [self._doctekst(f) for f in self.fragmenten]
            hashes = [hashlib.sha1(t.encode("utf-8")).hexdigest()[:16] for t in teksten]
            sleutel = hashlib.sha1(json.dumps(teksten).encode("utf-8")).hexdigest()
            vecs = None
            oud = {}
            if meta_pad.exists() and bin_pad.exists():
                try:
                    meta = json.loads(meta_pad.read_text(encoding="utf-8"))
                    dim = int(meta.get("dim", 0))
                    aantal_oud = int(meta.get("aantal", 0))
                    if dim > 0 and aantal_oud > 0:
                        arr = array("f")
                        arr.frombytes(bin_pad.read_bytes())
                        if sys.byteorder != "little":
                            arr.byteswap()
                        if len(arr) == aantal_oud * dim:
                            oude_vecs = [list(arr[j * dim:(j + 1) * dim]) for j in range(aantal_oud)]
                            if meta.get("sleutel") == sleutel and aantal_oud == len(teksten):
                                vecs = oude_vecs
                            elif isinstance(meta.get("hashes"), list) and len(meta["hashes"]) == aantal_oud:
                                oud = dict(zip(meta["hashes"], oude_vecs))
                except (OSError, ValueError, json.JSONDecodeError):
                    vecs = None
                    oud = {}
            if vecs is None:
                vecs = [oud.get(h) for h in hashes]
                ontbrekend = [i for i, v in enumerate(vecs) if v is None]
                if oud:
                    print(f"[kennis] incrementele cache ({model}): {len(teksten) - len(ontbrekend)} hergebruikt, {len(ontbrekend)} nieuw", flush=True)
                for start in range(0, len(ontbrekend), 64):
                    batch_idx = ontbrekend[start:start + 64]
                    nieuwe_vecs = [_norm_vec(v) for v in llm.embed([teksten[i] for i in batch_idx], model)]
                    for idx_f, vec in zip(batch_idx, nieuwe_vecs):
                        vecs[idx_f] = vec
                    if len(ontbrekend) > 64:
                        print(f"[kennis] embeddings ({model}): {min(start + 64, len(ontbrekend))}/{len(ontbrekend)}", flush=True)
                dim = len(vecs[0]) if vecs else 0
                cache_dir.mkdir(parents=True, exist_ok=True)
                arr = array("f", (x for v in vecs for x in v))
                if sys.byteorder != "little":
                    arr.byteswap()
                bin_tmp = cache_dir / f"{slug}.f32.tmp"
                meta_tmp = cache_dir / f"{slug}.meta.tmp"
                bin_tmp.write_bytes(arr.tobytes())
                os.replace(bin_tmp, bin_pad)
                meta_tmp.write_text(json.dumps({"sleutel": sleutel, "dim": dim, "aantal": len(teksten), "hashes": hashes}), encoding="utf-8")
                os.replace(meta_tmp, meta_pad)
            self._vecs = vecs
            self._vecs_model = model
            return self._vecs

    def _cosinussen(self, qv, vecs, toegestaan):
        """Cosinus (vectoren zijn genormaliseerd) van de vraag met de toegestane fragmenten."""
        if _np is None:
            return {i: _dot(qv, vecs[i]) for i in toegestaan}
        if getattr(self, "_mat_van", None) is not vecs:
            self._mat = _np.asarray(vecs, dtype=_np.float32)
            self._mat_van = vecs
        scores = (self._mat @ _np.asarray(qv, dtype=_np.float32)).tolist()
        return {i: scores[i] for i in toegestaan}

    def zoek(self, vraag, k=5, min_score=None, soorten=None, standaard=None):
        """Geef de k beste fragmenten terug als lijst van (fragment, score, methode).

        soorten: alleen fragmenten van deze soort(en), bv. {"NHG-Standaard"} of {"patiëntinformatie"}.
        standaard: alleen fragmenten waarvan de standaardnaam deze tekst bevat (zonder hoofdletters/accenten).
        """
        std = basis(standaard) if standaard else None
        toegestaan = [i for i, f in enumerate(self.fragmenten)
                      if (not soorten or f["soort"] in soorten) and (not std or std in basis(f.get("standaard", "")))]
        if not toegestaan:
            return []
        cfg_lijst = [DREMPELS[s] for s in (soorten or ()) if s in DREMPELS] or [DREMPELS["NHG-Standaard"]]
        min_bm = min(c["min_bm"] for c in cfg_lijst) if min_score is None else min_score
        min_cos = min(c["min_cos"] for c in cfg_lijst)
        rel_bm = min(c["rel_bm"] for c in cfg_lijst)
        rel_score = min(c["rel_score"] for c in cfg_lijst)
        cos_gap = max(c["cos_gap"] for c in cfg_lijst)

        bm = self._bm25(vraag, indices=toegestaan)
        middel_vraag = bool(_MIDDEL_VRAAG_RE.search(basis(vraag)))

        def middel_boost(i):
            return MIDDEL_BOOST if middel_vraag and self._dosisrijk[i] else 0.0
        volgorde_bm = sorted(toegestaan, key=lambda i: -bm[i])
        vraag_basis = basis(vraag)
        kern_q = list(dict.fromkeys(w for w in tokens(vraag, uitbreiden=True) if not w.startswith("~") and not _is_zwak(w)))

        embed_model = _kies_embed_model()
        if embed_model and time.monotonic() >= self._embed_fout_tot:
            try:
                qv = _norm_vec(llm.embed([vraag], embed_model)[0])
                vecs = self._embeddings(embed_model)
                cos = self._cosinussen(qv, vecs, toegestaan)
                volgorde_em = sorted(toegestaan, key=lambda i: -cos[i])
                rrf = Counter()
                for rang, i in enumerate(i for i in volgorde_bm if bm[i] > 0):
                    rrf[i] += 1 / (60 + rang)
                for rang, i in enumerate(volgorde_em):
                    rrf[i] += 1 / (60 + rang)
                best_cos = cos[volgorde_em[0]]
                kandidaten = [i for i, _ in rrf.most_common()
                              if (bm[i] >= min_bm or cos[i] >= min_cos)
                              and (best_cos < min_cos or cos[i] >= best_cos - cos_gap or bm[i] >= min_bm)][:max(k * 4, 16)]
                if not kandidaten:
                    return []
                max_rrf = max((rrf[i] for i in kandidaten), default=0.0) or 1.0
                scores = {}
                for i in kandidaten:
                    base = 0.55 * max(0.0, cos[i]) + 0.30 * min(bm[i] / 25.0, 1.0) + 0.15 * (rrf[i] / max_rrf)
                    scores[i] = (base + _kop_boost(kern_q, self.fragmenten[i]) + middel_boost(i)) * _mismatch_straf(vraag_basis, self.fragmenten[i])
                gesorteerd = sorted(kandidaten, key=lambda i: -scores[i])
                best_rerank = scores[gesorteerd[0]]
                gesorteerd = [i for i in gesorteerd if scores[i] >= rel_score * best_rerank]
                if RERANK.lower() in ("1", "true", "ja", "aan") and len(gesorteerd) > 1:
                    try:
                        keuzes = _llm_rerank(vraag, [self.fragmenten[i] for i in gesorteerd])
                        gesorteerd = [gesorteerd[n - 1] for n in keuzes]
                    except Exception:  # noqa: BLE001
                        pass
                gesorteerd = self._diversifieer_standaarden(gesorteerd, k, soorten)
                return [(self.fragmenten[i], round(scores[i], 4), "hybride") for i in gesorteerd[:k]]
            except Exception as e:  # noqa: BLE001  terugvallen op alleen trefwoorden
                self._embed_fout_tot = time.monotonic() + 30.0
                print(f"[kennis] embeddings niet beschikbaar ({e}); alleen trefwoorden")

        # relatieve drempel: fragmenten die veel slechter scoren dan de beste vallen af (minder ruis in de prompt)
        best_bm = bm[volgorde_bm[0]]
        drempel = max(min_bm, rel_bm * best_bm)
        kandidaten = [i for i in volgorde_bm if bm[i] >= drempel][:max(k * 4, 16)]
        if not kandidaten:
            return []
        max_bm = best_bm or 1.0
        factor = {i: (1.0 + _kop_boost(kern_q, self.fragmenten[i]) + middel_boost(i)) * _mismatch_straf(vraag_basis, self.fragmenten[i])
                  for i in kandidaten}
        reranked = {i: (bm[i] / max_bm) * factor[i] for i in kandidaten}
        gesorteerd = sorted(kandidaten, key=lambda i: -reranked[i])
        best_rerank = reranked[gesorteerd[0]]
        gesorteerd = [i for i in gesorteerd if reranked[i] >= rel_score * best_rerank]
        if RERANK.lower() in ("1", "true", "ja", "aan") and len(gesorteerd) > 1:
            try:
                keuzes = _llm_rerank(vraag, [self.fragmenten[i] for i in gesorteerd])
                gesorteerd = [gesorteerd[n - 1] for n in keuzes]
            except Exception:  # noqa: BLE001
                pass
        gesorteerd = self._diversifieer_standaarden(gesorteerd, k, soorten)
        return [(self.fragmenten[i], round(bm[i] * factor[i], 2), "trefwoord") for i in gesorteerd[:k]]

    def _diversifieer_standaarden(self, indices, k, soorten, max_per_std=2):
        """Beperk bij NHG-zoekopdrachten (k >= 3) tot max_per_std fragmenten per standaard zodat
        comorbiditeit/tweede richtlijn (bv. UWI naast CNS) niet weggedrukt wordt."""
        if not indices or k < 3 or soorten != NHG:
            return indices
        gekozen, over = [], []
        telling = Counter()
        for i in indices:
            std = self.fragmenten[i].get("standaard", "")
            if telling[std] < max_per_std:
                gekozen.append(i)
                telling[std] += 1
            else:
                over.append(i)
        return gekozen + over

    def beste_kern_bm(self, vraag, hits):
        """Hoogste BM25-score onder gegeven hits (0.0 als geen enkele hit een kernterm uit de vraag raakt)."""
        if not hits or not self.fragmenten:
            return 0.0
        indices = [self._obj_idx[id(h[0] if isinstance(h, tuple) else h)]
                   for h in hits if id(h[0] if isinstance(h, tuple) else h) in self._obj_idx]
        if not indices:
            return 0.0
        return max(self._bm25(vraag, indices=indices).values(), default=0.0)

    def vul_tabellen_aan(self, hits, max_extra=2):
        """Voeg tabelfragmenten van dezelfde standaard toe als opgehaalde tekst naar een tabel verwijst."""
        if not hits or max_extra <= 0:
            return list(hits or [])
        gezien_ids = {f.get("id") for f, _, _ in hits if f.get("id")}
        gezien_objs = {id(f) for f, _, _ in hits}
        extra = []
        bezochte_refs = set()
        for f, score, _ in hits:
            std = f.get("standaard")
            if not std:
                continue
            for m in re.finditer(r"\b(?:zie|volgens|in)\s+(?:ook\s+)?tabel\s+([a-z]?\d+[a-z]?)\b",
                                 f.get("tekst", ""), re.I):
                ref = m.group(1)
                sleutel = (std, ref.lower())
                if sleutel in bezochte_refs:
                    continue
                bezochte_refs.add(sleutel)
                pat = re.compile(rf"(?<![A-Z])Tabel\s+{re.escape(ref)}(?:\s*:|\s+[A-Z])")
                for idx, cand in enumerate(self.fragmenten):
                    if cand.get("standaard") != std:
                        continue
                    m_def = pat.search(cand.get("tekst", ""))
                    if not m_def:
                        continue
                    cid = cand.get("id")
                    if id(cand) not in gezien_objs and (not cid or cid not in gezien_ids):
                        gezien_objs.add(id(cand))
                        if cid:
                            gezien_ids.add(cid)
                        extra.append((cand, round(score * 0.99, 4), "tabel"))
                        if len(extra) >= max_extra:
                            return list(hits) + extra
                    staart = cand.get("tekst", "")[-180:]
                    if (m_def.start() >= len(cand.get("tekst", "")) - 180
                            or re.search(r"Tabel\s+[a-zA-Z]?\d+[a-zA-Z]?(?:\s*:|\s+[A-Z])", staart)):
                        if idx + 1 < len(self.fragmenten):
                            volg = self.fragmenten[idx + 1]
                            vid = volg.get("id")
                            if (volg.get("standaard") == std and id(volg) not in gezien_objs
                                    and (not vid or vid not in gezien_ids)):
                                gezien_objs.add(id(volg))
                                if vid:
                                    gezien_ids.add(vid)
                                extra.append((volg, round(score * 0.98, 4), "tabel"))
                                if len(extra) >= max_extra:
                                    return list(hits) + extra
                    break
        return list(hits) + extra


ICPC = json.loads((KENNIS / "icpc.json").read_text(encoding="utf-8"))["codes"]


def icpc_lijst():
    return "\n".join(f"{c} {o}" for c, o in ICPC.items())


def icpc_geldig(code):
    return (code or "").strip().upper()[:3] in ICPC


_bronnen = None
_fk_cache = None
_LOCK = threading.Lock()


NHG = {"NHG-Standaard"}
AANVULLEND = {"NHG-aanvullend"}
FK = {"Farmacotherapeutisch Kompas"}
PATIENT = {"patiëntinformatie"}
SPECIALIST = {"specialistische richtlijn (2e lijn)"}


def _fk_data():
    global _fk_cache
    if _fk_cache is None:
        pad = KENNIS / "fk_index.json"
        _fk_cache = json.loads(pad.read_text(encoding="utf-8")) if pad.exists() else {"items": [], "koppelingen": []}
    return _fk_cache


def fk_links(hits, vraag="", max_links=5):
    """Vind relevante Farmacotherapeutisch Kompas-verwijzingen bij gevonden NHG-bronnen of de vraag."""
    fk = _fk_data()
    if not fk.get("koppelingen") and not fk.get("items"):
        return []
    frags = [h[0] if isinstance(h, tuple) else h for h in (hits or [])]
    urls = {f.get("url") for f in frags if f.get("url")}
    standaarden = [basis(f.get("standaard", "")) for f in frags if f.get("soort") in NHG | AANVULLEND]
    res, gezien = [], set()
    for k in fk.get("koppelingen", []):
        nhg_u = k.get("nhg_url")
        nhg_r = basis(k.get("nhg_richtlijn", ""))
        if (nhg_u and nhg_u in urls) or (nhg_r and any(nhg_r in s for s in standaarden)):
            u = k.get("fk_url")
            if u and u not in gezien:
                gezien.add(u)
                res.append({"titel": k["fk_indicatie"], "type": "indicatie", "url": u})
                if len(res) >= max_links:
                    return res
    if vraag and len(res) < max_links:
        vb = basis(vraag)
        preparaten = [it for it in fk.get("items", []) if it.get("type") == "preparaat"]
        overig = [it for it in fk.get("items", []) if it.get("type") in ("indicatie", "geneesmiddelgroep")]
        for item in preparaten + overig:
            is_prep = item.get("type") == "preparaat"
            naam = (item.get("zoeknaam") if is_prep else item.get("titel")) or ""
            naam = naam.strip()
            if len(naam) < 5:
                continue
            if re.search(r"\b" + re.escape(basis(naam)) + r"\b", vb):
                u = item.get("url")
                if u and u not in gezien:
                    gezien.add(u)
                    res.append({"titel": item.get("titel") or naam, "type": item["type"], "url": u})
                    if len(res) >= max_links:
                        break
    return res


def bronnen():
    """Laadt alle bronnen. HARNAS_BRONNEN: lijst met nhg, fk, thuisarts, richtlijnendatabase (standaard: alle aanwezige).

    Voor de NHG-laag wordt de volledige tekst gebruikt als die is geïmporteerd, anders de samenvattingen
    (HARNAS_NHG=samenvattingen|volledig|beide om dat te forceren).
    """
    global _bronnen
    with _LOCK:
        if _bronnen is None:
            keuze = [x.strip() for x in os.environ.get("HARNAS_BRONNEN", "nhg,fk,thuisarts,richtlijnendatabase").split(",") if x.strip()]
            paden = []
            if "nhg" in keuze:
                volledig = KENNIS / "nhg_volledig.json"
                aanvullend = KENNIS / "nhg_aanvullend.json"
                nhg = os.environ.get("HARNAS_NHG", "auto")
                if nhg in ("samenvattingen", "beide") or (nhg == "auto" and not volledig.exists()):
                    paden.append(KENNIS / "nhg.json")
                if nhg in ("volledig", "beide") or (nhg == "auto" and volledig.exists()):
                    paden.append(volledig)
                if nhg != "samenvattingen" and aanvullend.exists():
                    paden.append(aanvullend)
            for naam in ("fk", "thuisarts", "richtlijnendatabase"):
                if naam in keuze and (KENNIS / f"{naam}.json").exists():
                    paden.append(KENNIS / f"{naam}.json")
            _bronnen = Bronnen(paden)
            print(f"[kennis] {len(_bronnen.fragmenten)} fragmenten uit {', '.join(p.name for p in paden)}")
        return _bronnen
