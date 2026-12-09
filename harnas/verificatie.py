"""Controleur: kijkt elk antwoord na voordat een mens het ziet.

- getallen & eenheden: elk getal moet voorkomen in een bron, rekenresultaat of de invoer
  (na normalisatie en eenheidsomrekening: '0,5 g' = '500 mg', '1 week' = '7 dagen', '3 dd 500 mg' = '1500 mg/dag')
- dosis-in-context: een dosering mag niet van een ander middel of andere doelgroep (volwassene vs. kind) komen
- geneesmiddelen: elk genoemd middel moet in een bron of de invoer staan
- eerste keus: een als 'eerste keus' genoemd middel moet ook in de bron 1e keus zijn
- allergie: geen middel uit een groep waarvoor de patiënt allergisch is
- contra-indicaties & interacties: o.a. eGFR < 30, NSAID + antistolling, zwangerschap (incl. à terme) en kind < 8 jr
- ICPC & citaten: genoemde ICPC-code moet bestaan; geciteerde tekst (verwijsbrief/triage) moet in de invoer staan
"""

import json
import re

from .kennis import ICPC, KENNIS, basis

GETALWOORDEN = {"twee": "2", "drie": "3", "vier": "4", "vijf": "5", "zes": "6", "zeven": "7",
                "acht": "8", "negen": "9", "tien": "10", "veertien": "14"}
FREQ = {"eenmaal": "1", "tweemaal": "2", "driemaal": "3", "viermaal": "4"}

BASIS_GENEESMIDDELEN = """amoxicilline clavulaanzuur feneticilline flucloxacilline nitrofurantoine fosfomycine trimethoprim
cotrimoxazol doxycycline minocycline tetracycline azitromycine claritromycine erytromycine ciprofloxacine
levofloxacine ofloxacine moxifloxacine metronidazol cefalexine cefuroxim paracetamol ibuprofen naproxen
diclofenac celecoxib etoricoxib meloxicam tramadol oxycodon morfine codeine metformine gliclazide tolbutamide
glimepiride insuline sitagliptine dapagliflozine empagliflozine semaglutide liraglutide dulaglutide simvastatine
atorvastatine rosuvastatine pravastatine ezetimibe hydrochloorthiazide chloortalidon amlodipine lisinopril
enalapril perindopril ramipril losartan valsartan candesartan irbesartan metoprolol bisoprolol furosemide
spironolacton acetylsalicylzuur clopidogrel apixaban rivaroxaban edoxaban dabigatran acenocoumarol fenprocoumon
omeprazol pantoprazol prednisolon salbutamol beclometason budesonide fluticason tiotropium cetirizine loratadine
xylometazoline oxymetazoline levothyroxine sertraline citalopram paroxetine amitriptyline oxazepam temazepam
diazepam lorazepam macrogol domperidon ondansetron methotrexaat isotretinoine colchicine allopurinol""".split()

FK_UITGESLOTEN = {
    "water", "zalf", "creme", "olie", "suiker", "zout", "alcohol", "ethanol", "glucose", "kalium",
    "natrium", "calcium", "magnesium", "fosfaat", "ijzer", "jodium", "kool", "lucht", "melk", "zink",
    "vitamine", "zuurstof", "stikstof", "zetmeel", "glycerine", "vaseline", "paraffine", "ureum",
    "lactose", "menthol", "kamfer", "caffeine", "nicotine", "albumine", "rhesus", "cortisol",
    "testosteron", "progesteron", "oestradiol", "adrenaline", "noradrenaline", "dopamine",
    "serotonine", "histamine", "melatonine", "retinol", "opium", "arginine", "betaine",
}

NSAID = {"ibuprofen", "naproxen", "diclofenac", "celecoxib", "etoricoxib", "meloxicam"}
ANTISTOLLING = {"apixaban", "rivaroxaban", "edoxaban", "dabigatran", "acenocoumarol", "fenprocoumon"}
TETRACYCLINE = {"doxycycline", "minocycline", "tetracycline"}
FLUORCHINOLON = {"ciprofloxacine", "levofloxacine", "ofloxacine", "moxifloxacine"}
TERATOGEEN_OVERIG = {
    "isotretinoine", "methotrexaat", "lisinopril", "enalapril", "perindopril", "ramipril",
    "losartan", "valsartan", "candesartan", "irbesartan",
    "simvastatine", "atorvastatine", "rosuvastatine", "pravastatine",
}
NIER_ONDER_30 = NSAID | {"nitrofurantoine", "metformine", "dabigatran"}

AFRAAD_RE = re.compile(
    r"\b(?:geen|niet|nooit|vermijd\w*|vermeden|mijd\w*|contra-?indic\w*|gecontra\w*|afgeraden|af\s+te\s+raden|"
    r"ontraden|ontraad\w*|stop\w*|staak|staken|onveilig\w*|gevaar\w*|liever\s+geen|pas\s+op)\b"
)


def _sleutel(g):
    return g.replace("th", "t").rstrip("e")


def _laad_fk_middelen():
    pad = KENNIS / "fk_index.json"
    if not pad.exists():
        return []
    try:
        items = json.loads(pad.read_text(encoding="utf-8")).get("items", [])
    except (OSError, json.JSONDecodeError):
        return []
    basis_sleutels = {_sleutel(g) for g in BASIS_GENEESMIDDELEN}
    gezien = set(BASIS_GENEESMIDDELEN)
    extra = []
    for it in items:
        if it.get("type") != "preparaat":
            continue
        naam = basis(it.get("zoeknaam") or "").replace("th", "t")
        if not re.fullmatch(r"[a-z][a-z\-]{4,}", naam):
            continue
        if naam in FK_UITGESLOTEN or naam in gezien:
            continue
        if any(bs in naam for bs in basis_sleutels) or _sleutel(naam) in basis_sleutels:
            continue
        gezien.add(naam)
        extra.append(naam)
    return sorted(extra)


EXTRA_FK_MIDDELEN = _laad_fk_middelen()
GENEESMIDDELEN = BASIS_GENEESMIDDELEN + EXTRA_FK_MIDDELEN
_FK_PREFIX = {}
for _g in EXTRA_FK_MIDDELEN:
    _st = _sleutel(_g)
    _FK_PREFIX.setdefault(_st[:4], []).append((_st, _g))

ALLERGIEGROEPEN = {
    "penicilline": ["amoxicilline", "feneticilline", "flucloxacilline", "clavulaanzuur"],
    "amoxicilline": ["amoxicilline", "feneticilline", "flucloxacilline", "clavulaanzuur"],
    "betalactam": ["amoxicilline", "feneticilline", "flucloxacilline", "clavulaanzuur", "cefalexine", "cefuroxim"],
    "sulfa": ["cotrimoxazol"],
    "nsaid": list(NSAID),
    "ibuprofen": list(NSAID),
    "nitrofurantoine": ["nitrofurantoine"],
    "trimethoprim": ["trimethoprim", "cotrimoxazol"],
    "macrolide": ["azitromycine", "claritromycine", "erytromycine"],
    "tetracycline": list(TETRACYCLINE),
    "fluorchinolon": list(FLUORCHINOLON),
}


def normaliseer(t):
    t = basis(t or "")
    t = (t.replace("–", "-").replace("—", "-").replace("×", "x").replace("µ", "u")
          .replace("≤", "<=").replace("≥", ">=").replace("th", "t"))
    while True:
        nieuw = re.sub(r"(?<![.\d])([1-9]\d*)\.(\d{3})(?!\d)", r"\1\2", t)
        if nieuw == t:
            break
        t = nieuw
    for w, d in FREQ.items():
        t = re.sub(rf"\b{w}\s+(?:daags|per dag)", f"{d} dd", t)
    for w, d in GETALWOORDEN.items():
        t = re.sub(rf"\b{w}\b", d, t)
    t = re.sub(r"(\d+)\s*d\.?d\.?(?=\d)", r"\1 dd ", t)
    t = re.sub(r"(\d+)\s*(?:x|keer|maal)\s*(?:per dag|daags|per etmaal|per 24 uur|p/d)", r"\1 dd", t)
    t = re.sub(r"(\d+)\s*d\.?d\.?(?![a-z])", r"\1 dd", t)
    t = re.sub(r"(\d),(\d)", r"\1.\2", t)
    return re.sub(r"\s+", " ", t)


def _massa_naar_mg(waarde, eenheid):
    e = eenheid.lower()
    if e in ("g", "gram"):
        return waarde * 1000.0
    if e == "mg":
        return waarde
    if e in ("ug", "mcg", "microgram"):
        return waarde / 1000.0
    return None


def _eenheid_bij_positie(t, start, end, waarde):
    """Bepaal (dimensie, kanonieke_waarde) als het getal op t[start:end] een ondersteunde eenheid heeft."""
    voor = t[max(0, start - 6):start].rstrip()
    na = t[end:]
    if voor.endswith("/"):
        return None

    m_massa = re.match(r"\s*(g|gram|mg|ug|mcg|microgram)\b(?!\s*(?:/|per\s*(?:kg|kilo|ml|l|liter|dl|mmol|g|gram)))", na)
    if m_massa:
        return ("massa_mg", _massa_naar_mg(waarde, m_massa.group(1)))

    # Eerste getal in een bereik of combinatie, bv. '500-1000 mg' of '500/125 mg'
    m_combo = re.match(
        r"\s*(?:/|-|tot|of)\s*\d+(?:\.\d+)?\s*(g|gram|mg|ug|mcg|microgram)\b"
        r"(?!\s*(?:/|per\s*(?:kg|kilo|ml|l|liter|dl|mmol|g|gram)))",
        na,
    )
    if m_combo:
        return ("massa_mg", _massa_naar_mg(waarde, m_combo.group(1)))

    m_vol = re.match(r"\s*(l|liter|ml)\b(?!\s*/)", na)
    if m_vol:
        eenh = m_vol.group(1)
        return ("volume_ml", waarde * 1000.0 if eenh in ("l", "liter") else waarde)

    m_len = re.match(r"\s*(m|meter|cm)\b(?![2²/])", na)
    if m_len:
        eenh = m_len.group(1)
        return ("lengte_cm", waarde * 100.0 if eenh in ("m", "meter") else waarde)

    m_tijd = re.match(r"\s*(uur|uren|dag|dagen|dgn|etmaal|etmalen|week|weken|wk|wkn)\b", na)
    if m_tijd:
        eenh = m_tijd.group(1)
        if eenh in ("uur", "uren"):
            return ("tijd_uur", waarde)
        if eenh in ("dag", "dagen", "dgn", "etmaal", "etmalen"):
            return ("tijd_uur", waarde * 24.0)
        return ("tijd_uur", waarde * 168.0)

    return None


def _getallen_intern(t):
    # Negeer markdown-opsommingsnummers aan het begin van een regel ('1. ', '2. ', '3. **Kop:**')
    t = re.sub(r"(?m)^\s*\d{1,2}\.\s+(?=\S)", "", t or "")
    t = normaliseer(t)
    res = []
    for m in re.finditer(r"\d+(?:\.\d+)?", t):
        voor = t[m.start() - 1] if m.start() else " "
        na = t[m.end():m.end() + 4]
        alpha_voor = re.search(r"[a-z]+$", t[:m.start()]) if voor.isalpha() else None
        if (alpha_voor and "." not in m.group() and len(alpha_voor.group()) <= 6) or voor == "[" or re.match(r"(e|ste|de)\b", na):
            continue
        val = float(m.group())
        ctx = t[max(0, m.start() - 25):m.end() + 15].strip()
        eenh = _eenheid_bij_positie(t, m.start(), m.end(), val)
        res.append((val, ctx, eenh))
    return res


def getallen(t):
    """Getallen met een stukje context. Codes (U71, SGLT2, B1) en rangtelwoorden (1e) tellen niet mee."""
    return [(val, ctx) for val, ctx, _ in _getallen_intern(t)]


def hoeveelheden(tekst):
    """Extraheer kanonieke (dimensie, waarde)-paren uit tekst, inclusief dagdosis-som ('3 dd 500 mg' -> 1500 mg)."""
    res = set()
    for _, _, eenh in _getallen_intern(tekst):
        if eenh is not None:
            res.add(eenh)

    t = normaliseer(tekst)
    if re.search(r"\been\s+week\b", t):
        res.add(("tijd_uur", 168.0))
    if re.search(r"\been\s+(?:dag|etmaal)\b", t):
        res.add(("tijd_uur", 24.0))

    # '3 dd 500 mg' -> zowel 500 mg als 1500 mg/dag
    for m in re.finditer(
        r"\b(\d+)\s*dd\s*(\d+(?:\.\d+)?)(?:/(\d+(?:\.\d+)?))?\s*(g|gram|mg|ug|mcg|microgram)\b"
        r"(?!\s*(?:/|per\s*(?:kg|kilo|ml|l|liter|dl|mmol|g|gram)))",
        t,
    ):
        n = int(m.group(1))
        d1 = _massa_naar_mg(float(m.group(2)), m.group(4))
        res.add(("massa_mg", d1))
        res.add(("massa_mg", n * d1))
        if m.group(3):
            d2 = _massa_naar_mg(float(m.group(3)), m.group(4))
            res.add(("massa_mg", d2))
            res.add(("massa_mg", n * d2))

    # '500 mg tablet, 3 dd 1 tablet' -> ook 1500 mg/dag
    for m in re.finditer(
        r"\b(\d+(?:\.\d+)?)(?:/(\d+(?:\.\d+)?))?\s*(g|gram|mg|ug|mcg|microgram)\b"
        r"[^.;\n]{0,25}?\b(\d+)\s*dd\b",
        t,
    ):
        n = int(m.group(4))
        d1 = _massa_naar_mg(float(m.group(1)), m.group(3))
        res.add(("massa_mg", n * d1))
        if m.group(2):
            d2 = _massa_naar_mg(float(m.group(2)), m.group(3))
            res.add(("massa_mg", n * d2))

    # '1500 mg/dag in 3 doses' -> ook 500 mg per dosis
    for m in re.finditer(
        r"\b(\d+(?:\.\d+)?)\s*(g|gram|mg|ug|mcg|microgram)\s*(?:/dag|per\s+dag)\b"
        r"[^.;\n]{0,25}?\b(\d+)\s*(?:doses|giften|dd)\b",
        t,
    ):
        tot = _massa_naar_mg(float(m.group(1)), m.group(2))
        n = int(m.group(3))
        if n > 0:
            res.add(("massa_mg", tot))
            res.add(("massa_mg", tot / n))

    return res


def _hoeveelheid_gedekt(eenh, bekende_hoeveelheden):
    if eenh is None:
        return False
    dim, w = eenh
    for b_dim, b_w in bekende_hoeveelheden:
        if b_dim == dim and abs(w - b_w) <= max(0.01, 0.005 * abs(b_w)):
            return True
    return False


def middelen(t):
    t = normaliseer(t)
    t_compact = t.replace("-", "")
    gevonden = {g for g in BASIS_GENEESMIDDELEN if _sleutel(g) in t or _sleutel(g) in t_compact}
    for tok in set(re.findall(r"[a-z]{4,}", t) + re.findall(r"[a-z]{4,}", t_compact)):
        for st, g in _FK_PREFIX.get(tok[:4], ()):
            if tok.startswith(st):
                gevonden.add(g)
    return gevonden


def _vind_middelen(stuk, vooruit=False):
    compact = stuk.replace("-", "")
    gevonden = []
    for g in BASIS_GENEESMIDDELEN:
        s = _sleutel(g)
        pos = stuk.find(s) if vooruit else stuk.rfind(s)
        if pos < 0:
            pos = compact.find(s) if vooruit else compact.rfind(s)
        if pos >= 0:
            gevonden.append((pos, g))
    for bron_str in (stuk, compact):
        for m in re.finditer(r"[a-z]{4,}", bron_str):
            tok = m.group(0)
            for st, g in _FK_PREFIX.get(tok[:4], ()):
                if tok.startswith(st):
                    gevonden.append((m.start(), g))
    return gevonden


def _alle_middel_posities(zin):
    """Alle (start, eind, middel)-voorkomens in een genormaliseerde zin."""
    gevonden = []
    for g in BASIS_GENEESMIDDELEN:
        s = _sleutel(g)
        for m in re.finditer(re.escape(s), zin):
            gevonden.append((m.start(), m.end(), g))
    for m in re.finditer(r"[a-z]{4,}", zin):
        tok = m.group(0)
        for st, g in _FK_PREFIX.get(tok[:4], ()):
            if tok.startswith(st):
                gevonden.append((m.start(), m.end(), g))
    # Dedupliceer overlappende matches voor hetzelfde middel
    uniek = {}
    for st, en, g in gevonden:
        uniek.setdefault((st, g), (st, en, g))
    return sorted(uniek.values())


def eerste_keus(t):
    t = normaliseer(t)
    res = set()
    for m in re.finditer(r"(?:1e|eerste)\s*keu(?:s|ze)", t):
        voor = t[max(0, m.start() - 50):m.start()]
        deelzin = re.split(r"[.,;:]", voor)[-1]
        if re.search(r"\b(?:niet|geen)\b", deelzin):
            continue
        voor_middelen = _vind_middelen(deelzin, vooruit=False)
        if voor_middelen:
            res.add(max(voor_middelen)[1])
            continue

        stuk = t[m.end():m.end() + 70]
        stuk = re.split(r"[.;]|(?:2e|tweede|3e|derde)\s*keu(?:s|ze)|\bbij (?:allergie|contra)", stuk)[0]
        gevonden = _vind_middelen(stuk, vooruit=True)
        if gevonden:
            eerste_pos, g = min(gevonden)
            aanloop = stuk[:min(eerste_pos, 25)]
            if not re.search(r"\b(?:niet|geen)\b", aanloop):
                res.add(g)
    return res


_VASTE_DOSIS_RE = re.compile(
    r"(?:(?P<dd_voor>\d+)\s*dd\s*)?"
    r"(?P<v1>\d+(?:\.\d+)?)"
    r"(?:\s*(?P<sep>/|-|tot|of)\s*(?P<v2>\d+(?:\.\d+)?))?"
    r"\s*(?P<eenh>g|gram|mg|ug|mcg|microgram)\b"
    r"(?!\s*(?:/|per\s*(?:kg|kilo|ml|l|liter|dl|mmol|g|gram)))"
)


def _dosis_matches(zin):
    """Geef per vaste massa-dosis in zin: (start, eind, lijst_mg_waarden, bereik_tuple_of_None, ruwe_tekst)."""
    out = []
    for m in _VASTE_DOSIS_RE.finditer(zin):
        voor = zin[:m.start()].rstrip()
        if voor.endswith("/"):
            continue
        eenh = m.group("eenh")
        v1 = _massa_naar_mg(float(m.group("v1")), eenh)
        dd_voor = int(m.group("dd_voor")) if m.group("dd_voor") else None
        na_stuk = zin[m.end():m.end() + 25]
        m_dd_na = re.search(r"\b(\d+)\s*dd\b", na_stuk)
        dd_na = int(m_dd_na.group(1)) if m_dd_na else None
        dd = dd_voor or dd_na

        waarden = [v1]
        bereik = None
        if dd:
            waarden.append(dd * v1)
        if m.group("v2"):
            v2 = _massa_naar_mg(float(m.group("v2")), eenh)
            waarden.append(v2)
            if dd:
                waarden.append(dd * v2)
            if m.group("sep") in ("-", "tot", "of") and v1 <= v2:
                bereik = (v1, v2)
        out.append((m.start(), m.end(), waarden, bereik, m.group(0).strip()))
    return out


def _middel_doses_uit_tekst(tekst, max_afstand=75):
    """Koppel vaste mg-doseringen aan het dichtstbijzijnde geneesmiddel in dezelfde regel/zin."""
    doses = {}
    bereiken = {}
    for ruwe_regel in re.split(r"[\n|]|(?<=[.!?])\s+", tekst or ""):
        zin = normaliseer(ruwe_regel)
        if not zin:
            continue
        mids = _alle_middel_posities(zin)
        if not mids:
            continue
        for d_start, d_end, mg_lijst, bereik, ruw in _dosis_matches(zin):
            # Zoek middelen kort vóór de dosis zonder ander losstaand middel ertussen
            voor_mids = [(st, en, g) for st, en, g in mids if en <= d_start and d_start - en <= max_afstand]
            gekozen = []
            if voor_mids:
                laatste_st, laatste_en, laatste_g = voor_mids[-1]
                gekozen = [laatste_g]
                # Neem combinatiemiddel mee als het met '/' of '+' of '-' direct ervoor vastzit (bv. amoxicilline/clavulaanzuur)
                for st, en, g in reversed(voor_mids[:-1]):
                    tussen = zin[en:laatste_st].strip()
                    if tussen in ("/", "+", "-", "en", "met"):
                        gekozen.append(g)
                        laatste_st = st
                    else:
                        break
            else:
                # Of direct ná de dosis ('2 dd 100 mg nitrofurantoine')
                na_mids = [(st, en, g) for st, en, g in mids if st >= d_end and st - d_end <= 25]
                if na_mids:
                    gekozen = [na_mids[0][2]]

            for g in gekozen:
                doses.setdefault(g, []).extend((w, ruw) for w in mg_lijst)
                if bereik:
                    bereiken.setdefault(g, []).append(bereik)
    return doses, bereiken


def _mg_in_lijst_of_bereik(w, bekende_lijst, bekende_bereiken=()):
    for bw in bekende_lijst:
        if abs(w - bw) <= max(0.01, 0.005 * abs(bw)):
            return True
    for lo, hi in bekende_bereiken:
        if lo - 0.01 <= w <= hi + 0.01:
            return True
    return False


def _reken_regels(toegestaan):
    return "\n".join(
        blok for blok in re.split(r"\n\s*\n", toegestaan or "")
        if blok.lstrip().startswith("[R")
    )


def dosis_context(uitvoer, toegestaan, invoer=""):
    """Controleer of een vaste mg-dosis niet van een ander middel of verkeerde leeftijdsgroep (kind vs. volwassene) komt."""
    problemen = []
    reken_tekst = _reken_regels(toegestaan)
    vrijgesteld_mg = [w for dim, w in hoeveelheden(reken_tekst + "\n" + (invoer or "")) if dim == "massa_mg"]

    bron_doses_map, bron_bereiken_map = _middel_doses_uit_tekst((toegestaan or "") + "\n" + (invoer or ""), max_afstand=110)
    bron_doses = {g: [w for w, _ in paren] for g, paren in bron_doses_map.items()}

    # Per fragment bijhouden welke massa_mg-waarden voorkomen in fragmenten die middel g noemen
    frag_mg_per_middel = {}
    for blok in re.split(r"\n\s*\n", toegestaan or ""):
        blok_mids = middelen(blok)
        blok_mg = [w for dim, w in hoeveelheden(blok) if dim == "massa_mg"]
        for g in blok_mids:
            frag_mg_per_middel.setdefault(g, []).extend(blok_mg)

    # 1. Middel-dosis-verwisseling
    gezien_dosis = set()
    for ruwe_zin in re.split(r"[\n]|(?<=[.!?])\s+", uitvoer or ""):
        zin_norm = normaliseer(ruwe_zin)
        if not zin_norm or AFRAAD_RE.search(zin_norm):
            continue
        uit_doses, _ = _middel_doses_uit_tekst(ruwe_zin, max_afstand=50)
        for g, paren in uit_doses.items():
            bekend_voor_g = bron_doses.get(g, [])
            bereik_voor_g = bron_bereiken_map.get(g, [])
            if not bekend_voor_g:
                continue
            for w, ruw in paren:
                if _mg_in_lijst_of_bereik(w, bekend_voor_g, bereik_voor_g) or _mg_in_lijst_of_bereik(w, vrijgesteld_mg):
                    continue
                bij_ander_middel = any(
                    ander != g and _mg_in_lijst_of_bereik(w, d_lijst, bron_bereiken_map.get(ander, []))
                    for ander, d_lijst in bron_doses.items()
                )
                in_eigen_fragment = _mg_in_lijst_of_bereik(w, frag_mg_per_middel.get(g, []))
                if bij_ander_middel or not in_eigen_fragment:
                    sleutel = (g, round(w, 3))
                    if sleutel not in gezien_dosis:
                        gezien_dosis.add(sleutel)
                        problemen.append({
                            "type": "dosering",
                            "detail": f"dosering '{ruw}' bij {g} komt niet overeen met de bron voor {g}",
                        })

    # 2. Doelgroep-verwisseling (volwassenendosis voor kind < 12 jr of kinderdosis voor volwassene)
    inv_norm = normaliseer(invoer)
    is_kind = bool(
        re.search(
            r"\b(?:baby|zuigeling|peuter|kleuter)\b|\b\d+\s*(?:maand(?:en)?|mnd)\b|"
            r"\b(?:kind|jongen|meisje|zoon|dochter)\b[^.\n]{0,30}\b(?:[1-9]|1[01])\s*(?:jaar|jr)\b|"
            r"\b(?:[1-9]|1[01])\s*-?jarige\b",
            inv_norm,
        )
        and not re.search(r"\bvolwassen", inv_norm)
    )
    is_volw = bool(
        re.search(
            r"\bvolwassen\w*\b|"
            r"\b(?:man|vrouw|heer|mevrouw|patient)\b[^.\n]{0,30}\b(?:1[89]|[2-9]\d|1\d\d)\s*(?:jaar|jr)\b|"
            r"\b(?:1[89]|[2-9]\d)\s*-?jarige\b",
            inv_norm,
        )
        and not re.search(r"\b(?:kind\w*|baby|zuigeling|peuter|kleuter|zoon|dochter)\b", inv_norm)
    )

    if is_kind or is_volw:
        volw_mg, kind_mg, neutraal_mg = [], [], list(vrijgesteld_mg)
        for blok in re.split(r"\n\s*\n", toegestaan or ""):
            if blok.lstrip().startswith("[R"):
                continue
            for seg in re.split(r"[\n|]|(?<=[.!?])\s+", blok):
                s = normaliseer(seg)
                if not s:
                    continue
                seg_mg = [w for dim, w in hoeveelheden(seg) if dim == "massa_mg"]
                if not seg_mg:
                    continue
                noemt_volw = bool(re.search(r"volwassen\w*|\bvanaf\s+(?:12|16|18)\s*jaar\b", s))
                noemt_kind = bool(re.search(r"\b(?:kind\w*|zuigeling\w*|peuter\w*|kleuter\w*)\b", s))
                if noemt_volw and not noemt_kind:
                    volw_mg.extend(seg_mg)
                elif noemt_kind and not noemt_volw:
                    kind_mg.extend(seg_mg)
                else:
                    neutraal_mg.extend(seg_mg)

        gezien_dg = set()
        for ruwe_zin in re.split(r"[\n]|(?<=[.!?])\s+", uitvoer or ""):
            z = normaliseer(ruwe_zin)
            if not z or AFRAAD_RE.search(z):
                continue
            if is_kind and not re.search(r"\bvolwassen", z):
                for _, _, mg_lijst, _, ruw in _dosis_matches(z):
                    for w in mg_lijst:
                        if _mg_in_lijst_of_bereik(w, volw_mg) and not _mg_in_lijst_of_bereik(w, kind_mg + neutraal_mg):
                            if round(w, 3) not in gezien_dg:
                                gezien_dg.add(round(w, 3))
                                problemen.append({
                                    "type": "doelgroep",
                                    "detail": f"dosering '{ruw}' staat in de bron bij volwassenen, terwijl de vraag over een kind gaat",
                                })
            elif is_volw and not re.search(r"\b(?:kind\w*|zuigeling\w*|peuter\w*|kleuter\w*)\b", z):
                for _, _, mg_lijst, _, ruw in _dosis_matches(z):
                    for w in mg_lijst:
                        if _mg_in_lijst_of_bereik(w, kind_mg) and not _mg_in_lijst_of_bereik(w, volw_mg + neutraal_mg):
                            if round(w, 3) not in gezien_dg:
                                gezien_dg.add(round(w, 3))
                                problemen.append({
                                    "type": "doelgroep",
                                    "detail": f"dosering '{ruw}' staat in de bron bij kinderen, terwijl de vraag over een volwassene gaat",
                                })
    return problemen


def _niet_ontkend_in(tekst, patroon):
    for m in re.finditer(patroon, tekst):
        voor = tekst[max(0, m.start() - 35):m.start()]
        stuk = re.split(r"[.,;!\n]|\b(?:maar|wel|toch|echter)\b", voor)[-1]
        if not re.search(r"\b(?:geen|niet|zonder|nooit|uitgesloten|gestopt)\b", stuk):
            return m
    return None


def _positief_genoemde_middelen(uitvoer):
    """Middelen die in het antwoord worden genoemd zonder afraad-/waarschuwingswoord in hetzelfde zinsdeel.
    Als een vervolgbijzin na ', maar' / ', echter' een afraadwoord bevat zonder eigen geneesmiddel
    (bv. 'Nitrofurantoïne is 1e keus, maar gecontra-indiceerd vanaf 36 weken'), slaat dat terug op het voorgaande deel."""
    positief = set()
    for zin in re.split(r"(?<=[.!?])\s+|\n", uitvoer or ""):
        delen = re.split(r"[;]|,\s*(?:maar|echter|niet|geen)\b", zin)
        for idx, deel in enumerate(delen):
            d_norm = normaliseer(deel)
            if not d_norm or AFRAAD_RE.search(d_norm):
                continue
            if idx + 1 < len(delen):
                volg = delen[idx + 1]
                v_norm = normaliseer(volg)
                if v_norm and AFRAAD_RE.search(v_norm) and not middelen(volg):
                    continue
            positief |= middelen(deel)
    return positief


def contra_indicaties(uitvoer, invoer="", toegestaan=""):
    """Controleer harde contra-indicaties en interacties op basis van de patiëntcontext (invoer + [R..])."""
    geadviseerd = _positief_genoemde_middelen(uitvoer)
    if not geadviseerd:
        return []

    inv = normaliseer(invoer)
    reken = normaliseer(_reken_regels(toegestaan))
    patient_ctx = inv + "\n" + reken
    problemen = []

    # 1. eGFR of creatinineklaring < 30 ml/min
    egfr_onder_30 = False
    for m in re.finditer(r"\b(?:egfr|creatinineklaring|klaring|nierfunctie)\s*(?:van|is|:|=)?\s*(\d+(?:\.\d+)?)\b", patient_ctx):
        if 0 < float(m.group(1)) < 30:
            egfr_onder_30 = True
            break
    if not egfr_onder_30 and _niet_ontkend_in(inv, r"\b(?:egfr|klaring)\s*<\s*(?:30|2\d|1\d)\b"):
        egfr_onder_30 = True

    if egfr_onder_30:
        for mid in sorted(geadviseerd & NIER_ONDER_30):
            problemen.append({
                "type": "contra-indicatie",
                "detail": f"{mid} geadviseerd terwijl eGFR/klaring < 30 ml/min is (gecontra-indiceerd)",
            })

    # 2. Systemisch NSAID bij gebruik van antistolling (DOAC/VKA)
    antistolling_pat = (
        r"\b(?:" + "|".join(_sleutel(a) for a in ANTISTOLLING)
        + r"|doac\w*|vka\w*|antistolling\w*|bloedverdunner\w*|coumarine\w*)\b"
    )
    if _niet_ontkend_in(inv, antistolling_pat):
        for mid in sorted(geadviseerd & NSAID):
            problemen.append({
                "type": "interactie",
                "detail": f"{mid} (NSAID) geadviseerd bij gebruik van antistolling (sterk verhoogd bloedingsrisico)",
            })

    # 3. Zwangerschap (gehele zwangerschap, 3e trimester en à terme)
    zwanger_m = _niet_ontkend_in(
        inv,
        r"\b(?:zwanger\w*|gravid\w*|\d+\s*weken\s+zwanger|(?:1e|2e|3e|eerste|tweede|derde)\s+trimester|a\s+terme|uitgerekend\w*)\b",
    )
    if zwanger_m and not re.search(r"\b(?:voor|na)\s+de\s+zwangerschap\b|\bkinderwens\b", inv[max(0, zwanger_m.start() - 15):zwanger_m.end() + 20]):
        for mid in sorted(geadviseerd & (TETRACYCLINE | FLUORCHINOLON | TERATOGEEN_OVERIG)):
            problemen.append({
                "type": "contra-indicatie",
                "detail": f"{mid} geadviseerd tijdens zwangerschap (gecontra-indiceerd)",
            })
        is_derde_trim = bool(re.search(
            r"\b(?:(?:3e|derde)\s+trimester|(?:2[89]|3\d|4[0-2])\s*weken\s+zwanger|a\s+terme|uitgerekend\w*|rond\s+de\s+bevalling|laatste\s+weken)\b",
            inv,
        ))
        is_a_terme = bool(re.search(
            r"\b(?:a\s+terme|uitgerekend\w*|(?:3[6-9]|4[0-2])\s*weken\s+zwanger|rond\s+de\s+bevalling|vlak\s+voor\s+de\s+bevalling)\b",
            inv,
        ))
        if is_derde_trim:
            for mid in sorted(geadviseerd & NSAID):
                problemen.append({
                    "type": "contra-indicatie",
                    "detail": f"{mid} (NSAID) geadviseerd in het 3e trimester / à terme (gecontra-indiceerd)",
                })
        if is_a_terme and "nitrofurantoine" in geadviseerd:
            problemen.append({
                "type": "contra-indicatie",
                "detail": "nitrofurantoine geadviseerd à terme / rond de bevalling (gecontra-indiceerd)",
            })

    # 4. Jonge kinderen (< 8 jaar): geen tetracyclinen (doxycycline)
    kind_onder_8 = bool(
        re.search(
            r"\b(?:baby|zuigeling|peuter|kleuter)\b|\b\d+\s*(?:maand(?:en)?|mnd)\b|"
            r"\b(?:kind|jongen|meisje|zoon|dochter)\b[^.\n]{0,25}\b[0-7]\s*(?:jaar|jr)\b|"
            r"\b[1-7]\s*-?jarige\b",
            inv,
        )
        and not re.search(r"\bvolwassen", inv)
    )
    if kind_onder_8:
        for mid in sorted(geadviseerd & TETRACYCLINE):
            problemen.append({
                "type": "contra-indicatie",
                "detail": f"{mid} geadviseerd bij een kind < 8 jaar (gecontra-indiceerd)",
            })

    return problemen


SPOED_WOORDEN_RE = re.compile(
    r"\b(?:spoed\w*|112|huisartsenpost|ambulance|alarm\w*|acuut|acute|direct\s+(?:contact|bellen|verwijz\w*)|"
    r"onmiddellijk|nu\s+bellen|rode\s+vlag\w*)\b"
)


def alarmsignaal_genoemd(uitvoer, vlaggen):
    """Bij een spoed-vlag moet het antwoord zelf ook spoed/alarm benoemen; anders is de arts afhankelijk van de banner."""
    spoed = [v for v in (vlaggen or ()) if v.get("niveau") == "spoed"]
    if not spoed or SPOED_WOORDEN_RE.search(normaliseer(uitvoer or "")):
        return []
    labels = ", ".join(v.get("label", "?") for v in spoed)
    return [{"type": "alarmsignaal", "detail": f"de regels vonden een alarmsignaal ({labels}), maar het antwoord noemt geen spoed of alarm"}]


_ONBEKEND_MIDDEL_RE = re.compile(
    r"\b([a-z]{3,}(?:cilline|mycine|floxacine|statine|pril|sartan|olol|dipine|zepam|zolam|prazol|tidine|triptyline|"
    r"oxetine|formine|gliptine|gliflozine|glutide|vir|azol|sone|solon|cycline|profen|coxib|fenac|xaban|gatran|"
    r"coumarol|procoumon|barbital|codon|morfine|tinib|zumab|ximab))\s*(?:\d+(?:\.\d+)?)\s*(?:mg|mcg|ug|g)\b"
)


def onbekende_middelen(uitvoer, toegestaan, invoer=""):
    """Een woord dat eruitziet als een geneesmiddel met een dosering, maar dat niet in onze lijst of de bronnen staat.

    Zachte waarschuwing: de middelenlijst is niet volledig, dus het geneesmiddel-check zou dit stilletjes missen.
    """
    uit = normaliseer(uitvoer)
    samen = normaliseer((toegestaan or "") + " " + (invoer or ""))
    res, gezien = [], set()
    for m in _ONBEKEND_MIDDEL_RE.finditer(uit):
        woord = m.group(1)
        if woord in gezien or middelen(woord) or woord in samen:
            continue
        gezien.add(woord)
        res.append({"type": "onbekend middel", "detail": f"'{woord}' met dosering staat niet in de middelenlijst of de bronnen; controleer handmatig"})
    return res


def icpc_in_tekst(uitvoer):
    """Als het antwoord expliciet een ICPC-code noemt ('ICPC: U71'), controleer of die in de tabel staat."""
    problemen = []
    gezien = set()
    for m in re.finditer(r"\bicpc(?:-?code)?\s*[:=\-(]?\s*([A-Za-z]\d{2})\b", uitvoer or "", flags=re.I):
        code = m.group(1).upper()
        if code not in ICPC and code not in gezien:
            gezien.add(code)
            problemen.append({"type": "icpc", "detail": f"ICPC-code '{code}' staat niet in de ICPC-tabel"})
    return problemen


def controleer(uitvoer, toegestaan, invoer=""):
    """uitvoer: tekst om te controleren; toegestaan: bronnen + rekenresultaten; invoer: tekst van patiënt/arts."""
    problemen = []
    samen = (toegestaan or "") + " " + (invoer or "")
    bekend = {round(g, 2) for g, _ in getallen(samen)}
    bekende_hoeveelheden = hoeveelheden(samen)

    for g, ctx, eenh in _getallen_intern(uitvoer):
        if round(g, 2) not in bekend and not _hoeveelheid_gedekt(eenh, bekende_hoeveelheden):
            problemen.append({"type": "getal", "detail": f"'{g:g}' staat niet in bron, rekenresultaat of invoer", "context": ctx})

    for mid in sorted(middelen(uitvoer) - middelen(samen)):
        problemen.append({"type": "geneesmiddel", "detail": f"{mid} staat niet in de bronnen of de invoer"})

    bron_eerste = eerste_keus(toegestaan)
    if bron_eerste:
        for mid in sorted(eerste_keus(uitvoer) - bron_eerste):
            problemen.append({"type": "eerste keus", "detail": f"{mid} genoemd als eerste keus; bron noemt {', '.join(sorted(bron_eerste))}"})

    problemen += dosis_context(uitvoer, toegestaan, invoer)
    problemen += allergie(uitvoer, invoer)
    problemen += contra_indicaties(uitvoer, invoer, toegestaan)
    problemen += icpc_in_tekst(uitvoer)
    problemen += onbekende_middelen(uitvoer, toegestaan, invoer)
    return problemen


def _allergie_groepen():
    groepen = {**ALLERGIEGROEPEN}
    for g in GENEESMIDDELEN:
        if g not in groepen:
            groepen[g] = [g]
    return groepen


def allergie(uitvoer, invoer):
    inv = normaliseer(invoer)
    if not re.search(r"allergi|overgevoelig", inv):
        return []
    inv_compact = inv.replace("-", "")
    # zinnen die over de allergie zelf gaan ('u bent allergisch voor X') tellen niet als voorschrift
    zinnen = [z for z in re.split(r"(?<=[.!?])\s+|\n", uitvoer) if not re.search(r"allergi|overgevoelig", normaliseer(z))]
    genoemd = middelen(" ".join(zinnen))
    res = []
    gezien = set()
    for stof, groep in _allergie_groepen().items():
        sleutel = re.escape(_sleutel(stof))
        patroon = rf"(?:allergi|overgevoelig)[^.\n]{{0,40}}{sleutel}|{sleutel}[^.\n]{{0,20}}(?:allergi|overgevoelig)"
        actief = False
        for tekst in (inv, inv_compact):
            for m in re.finditer(patroon, tekst):
                voor = tekst[max(0, m.start() - 30):m.start()].split(".")[-1].split(",")[-1].split(";")[-1].split("\n")[-1]
                if not re.search(r"\b(?:geen|niet|zonder|nooit)\b", voor) and not re.search(r"\b(?:geen|niet|zonder|nooit)\b", m.group(0)):
                    actief = True
                    break
            if actief:
                break
        if actief:
            for mid in sorted(genoemd & set(groep)):
                if mid not in gezien:
                    gezien.add(mid)
                    res.append({"type": "allergie", "detail": f"{mid} genoemd terwijl de invoer een {stof}-allergie vermeldt"})
    return res


def citaat_in_invoer(citaat, invoer, drempel=0.8):
    c = set(re.findall(r"[a-z0-9]+", normaliseer(citaat)))
    if not c:
        return True
    i = set(re.findall(r"[a-z0-9]+", normaliseer(invoer)))
    return len(c & i) / len(c) >= drempel
