"""Regelgebaseerde rode vlaggen, los van het model (vangnet dat het model niet kan uitzetten).

Geladen uit kennis/rodevlaggen.json (NTS 2-lagenstructuur: ABCDE-veilig + contextverhogers).
"""

import json
import re

from .kennis import KENNIS, basis

NIVEAUS = ["e-consult beantwoorden", "consult nodig", "spoed"]

RODEVLAGGEN_DATA = json.loads((KENNIS / "rodevlaggen.json").read_text(encoding="utf-8"))
REGELS_ITEMS = RODEVLAGGEN_DATA["regels"]
REGELS = [(r["patroon"], r["niveau"], r["label"]) for r in REGELS_ITEMS]

ONTKENNING = r"\b(geen|niet|zonder|nooit)\b"


def _normaliseer(tekst):
    return re.sub(r"\s+", " ", re.sub(r"[-–—/]", " ", basis(tekst)))


def _ontkend(tekst, start):
    voor = tekst[max(0, start - 35):start]
    stuk = re.split(r"[.,;!?]|\b(?:maar|wel|toch|echter|behalve)\b", voor)[-1]
    if re.search(r"\b(?:niet|nooit)\b", stuk) and re.search(r"\ben\b", stuk):
        stuk = re.split(r"\ben\b", stuk)[-1]
    return re.search(ONTKENNING, stuk) is not None


def zoek(tekst):
    """Vind rode vlaggen in vrije tekst; ontkende vermeldingen ('geen koorts') tellen niet."""
    t = _normaliseer(tekst)
    gevonden = []
    for r in REGELS_ITEMS:
        for m in re.finditer(r["patroon"], t):
            if not _ontkend(t, m.start()):
                gevonden.append({
                    "id": r["id"],
                    "categorie": r["categorie"],
                    "label": r["label"],
                    "niveau": r["niveau"],
                    "bron": r["bron"],
                    "tekst": t[max(0, m.start() - 20):m.end() + 20].strip(),
                })
                break
    return gevonden


def hoogste(*niveaus):
    geldig = [n for n in niveaus if n in NIVEAUS]
    return max(geldig, key=NIVEAUS.index) if geldig else NIVEAUS[0]


# ---- triage ---------------------------------------------------------------

TRIAGE = json.loads((KENNIS / "triage.json").read_text(encoding="utf-8"))


def term_aanwezig(tekst, termen):
    t = _normaliseer(tekst)
    for term in termen:
        term_norm = _normaliseer(term).strip()
        if not term_norm:
            continue
        patroon = r"\b" + re.escape(term_norm) + (r"\b" if len(term_norm) <= 3 else "")
        for m in re.finditer(patroon, t):
            if not _ontkend(t, m.start()):
                return term
    return None


def term_ontkend(tekst, termen):
    t = _normaliseer(tekst)
    for term in termen:
        term_norm = _normaliseer(term).strip()
        if not term_norm:
            continue
        patroon = r"\b" + re.escape(term_norm) + (r"\b" if len(term_norm) <= 3 else "")
        for m in re.finditer(patroon, t):
            if _ontkend(t, m.start()):
                return term
    return None


def urgentie_nr(u):
    m = re.fullmatch(r"U?([0-5])", str(u or "").strip().upper())
    if not m:
        raise ValueError(f"ongeldige urgentie: {u}")
    return int(m.group(1))


KLACHT_PATRONEN = [
    ("Pijn op de borst", r"\b(?:pijn|druk\w*|beklemm\w*|knell\w*)\s+op\s+de\s+borst\b|\bborstpijn\b"),
    ("Hoofdpijn", r"\bhoofdpijn\b|\bmigraine\b"),
    ("Benauwdheid", r"\bbenauwd\w*\b|\bkortademig\w*\b|\bdyspnoe\b"),
    ("Buikpijn", r"\bbuikpijn\b|\b(?:onder|boven)buik\w*\b"),
    ("Plasklachten", r"\b(?:brand\w*|pijn)\s+bij\s+(?:het\s+)?plassen\b|\bblaasontsteking\b|\bdysurie\b|\bvaak\s+plassen\b"),
    ("Hoesten", r"\bhoest\w*\b"),
    ("Oorpijn", r"\boorpijn\b|\bloopoor\b"),
    ("Keelpijn", r"\bkeelpijn\b|\bslikpijn\b|\bkeelontsteking\b"),
    ("Huiduitslag / jeuk", r"\bhuiduitslag\b|\bvlekjes\b|\burticaria\b|\bnetelroos\b"),
    ("Rugpijn", r"\b(?:lage\s+)?rugpijn\b|\bspit\b|\bradiculair\b"),
    ("Hoofdtrauma", r"\bhoofd\s+gestoten\b|\bop\s+(?:zijn|haar|mijn|het)\s+hoofd\s+gevallen\b|\bhoofdtrauma\b|\bhersenschudding\b"),
    ("Rood oog / visusklachten", r"\brood\s+oog\b|\boogpijn\b|\bvisus\w*\b|\bwazig\s+zien\b|\blichtflits\w*\b|\bzwart\s+gordijn\b"),
    ("Duizeligheid", r"\b(?:draai)?duizelig\w*\b|\bvertigo\b"),
    ("Rectaal bloedverlies", r"\bbloed\s+bij\s+(?:de\s+)?ontlasting\b|\brectaal\s+bloed\w*\b|\bzwarte\s+ontlasting\b|\bmelaena\b"),
    ("Wonden / brandwonden", r"\bbrandwond\w*\b|\bsnijwond\w*\b|\bbijtwond\w*\b|\bhondenbeet\b|\bkattenbeet\b"),
]

_GENERIEKE_TERMEN = {"koorts", "misselijk", "man", "zwanger", "braken", "overgeven"}


def herken_ingangsklachten(tekst):
    """Herken welke ingangsklachten uit triage.json (niet-ontkend) in vrije tekst voorkomen."""
    t = _normaliseer(tekst)
    klachten = []
    for naam, pat in KLACHT_PATRONEN:
        if naam not in TRIAGE["ingangsklachten"]:
            continue
        for m in re.finditer(pat, t):
            if not _ontkend(t, m.start()):
                klachten.append(naam)
                break
    # Koorts uitsplitsen naar kind vs. volwassene
    for m in re.finditer(r"\bkoorts\b", t):
        if not _ontkend(t, m.start()):
            is_kind = bool(re.search(
                r"\b(?:baby|zuigeling|peuter|kleuter|kind\w*|jongen|meisje|zoon\w*|dochter\w*)\b|\b\d+\s*(?:maand\w*|mnd)\b",
                t,
            ))
            naam = "Koorts bij kind" if is_kind else "Koorts bij volwassene"
            if naam in TRIAGE["ingangsklachten"] and naam not in klachten:
                klachten.append(naam)
            break
    return klachten


def triage_vangnet(tekst, max_vragen=3):
    """Zacht achtergrond-vangnet vanuit triage.json:
    geeft (extra_vlaggen, uit_te_vragen) terug voor herkende ingangsklachten.
    """
    klachten = herken_ingangsklachten(tekst)
    if not klachten:
        return [], []
    extra_vlaggen = []
    kandidaten = []
    for klacht in klachten[:2]:
        for r in TRIAGE["ingangsklachten"].get(klacht, []):
            urg = urgentie_nr(r["urgentie"])
            hit = term_aanwezig(tekst, r["termen"])
            if hit:
                if urg <= 2 and _normaliseer(hit).strip() not in _GENERIEKE_TERMEN:
                    extra_vlaggen.append({
                        "id": r["id"],
                        "categorie": f"Triage ({klacht})",
                        "label": f"{klacht.lower()}: {hit}",
                        "niveau": "spoed" if urg <= 1 else "consult nodig",
                        "bron": r.get("bron", "NHG/NTS"),
                        "tekst": hit,
                    })
                continue
            if urg <= 3 and not term_ontkend(tekst, r["termen"]):
                kandidaten.append((urg, klacht, r))
    kandidaten.sort(key=lambda x: x[0])
    uit_te_vragen = [
        f"- {r['vraag']} ({klacht}, {r['urgentie']}; bron: {r.get('bron', 'NHG/NTS')})"
        for _, klacht, r in kandidaten[:max_vragen]
    ]
    return extra_vlaggen, uit_te_vragen
