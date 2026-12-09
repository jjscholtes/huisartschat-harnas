"""Deterministische rekentools: het model rekent niet zelf.

Elke tool geeft een dict terug met 'uitkomst' (tekst met eenheid), 'waarde',
de gebruikte invoer en 'bron' (plus eventuele 'waarschuwingen').
"""

import inspect
import math
import re

UMOL_PER_MGDL = 88.42

ALIASSEN = {
    "age": "leeftijd",
    "weight": "gewicht_kg",
    "gewicht": "gewicht_kg",
    "sex": "geslacht",
    "gender": "geslacht",
    "length": "lengte_cm",
    "height": "lengte_cm",
    "lengte": "lengte_cm",
    "unit": "eenheid",
    "eenheid": "van_eenheid",
    "value": "waarde",
    "heart_rate": "hartslag",
    "hr": "hartslag",
    "pols": "hartslag",
    "frequentie": "hartslag",
    "qt": "qt_ms",
    "qt_interval": "qt_ms",
    "rr": "ademfrequentie",
    "ademhalingsfrequentie": "ademfrequentie",
    "respiratory_rate": "ademfrequentie",
    "af": "ademfrequentie",
    "sbp": "systolisch",
    "systolische_bloeddruk": "systolisch",
    "systole": "systolisch",
    "dbp": "diastolisch",
    "diastolische_bloeddruk": "diastolisch",
    "diastole": "diastolisch",
    "urea": "ureum_mmol",
    "ureum": "ureum_mmol",
    "tc": "totaal_cholesterol",
    "cholesterol": "totaal_cholesterol",
    "tg": "triglyceriden",
    "doses": "doses_per_dag",
    "giften_per_dag": "doses_per_dag",
    "mg_per_kg": "mg_per_kg_per_dag",
    "dosering_mg_kg": "mg_per_kg_per_dag",
    "max_mg": "max_mg_per_dag",
    "maximum_mg_per_dag": "max_mg_per_dag",
    "concentratie": "concentratie_mg_per_ml",
    "mg_per_ml": "concentratie_mg_per_ml",
    "acr": "acr_mg_mmol",
    "d_dimeer": "d_dimeer_ng_ml",
    "urinezuur": "urinezuur_mmol",
}


def _getal(waarde, naam, min_w=None, max_w=None, strikt_min=False):
    if isinstance(waarde, bool) or waarde is None:
        raise ValueError(f"{naam} ontbreekt")
    if isinstance(waarde, str):
        waarde = waarde.strip().replace(",", ".")
    try:
        v = float(waarde)
    except (TypeError, ValueError):
        raise ValueError(f"ongeldige waarde voor {naam}: {waarde}")
    if not math.isfinite(v):
        raise ValueError(f"ongeldige waarde voor {naam}: {waarde}")
    if min_w is not None and (v <= min_w if strikt_min else v < min_w):
        op = ">" if strikt_min else "≥"
        raise ValueError(f"{naam} moet {op} {min_w:g} zijn")
    if max_w is not None and v > max_w:
        raise ValueError(f"{naam} moet ≤ {max_w:g} zijn")
    return v


def _geheel(waarde, naam, min_w=None, max_w=None):
    v = _getal(waarde, naam, min_w=min_w, max_w=max_w)
    if not v.is_integer():
        raise ValueError(f"{naam} moet een geheel getal zijn")
    return int(v)


def _creatinine_mgdl(waarde, eenheid):
    v = _getal(waarde, "creatinine", min_w=0, strikt_min=True)
    e = (eenheid or "umol/l").lower().strip().replace("µ", "u")
    if e in ("umol/l", "umol"):
        if v < 10:
            raise ValueError("creatinine < 10 umol/l is onwaarschijnlijk laag; bedoelde u mg/dl?")
        return v / UMOL_PER_MGDL, v, "µmol/l"
    if e in ("mg/dl", "mg"):
        if v > 30:
            raise ValueError("creatinine > 30 mg/dl is onwaarschijnlijk hoog; bedoelde u umol/l?")
        return v, v, "mg/dl"
    raise ValueError(f"onbekende eenheid creatinine: {eenheid} (gebruik umol/l of mg/dl)")


def _bool(waarde, naam):
    if isinstance(waarde, bool):
        return waarde
    if isinstance(waarde, (int, float)) and waarde in (0, 1):
        return bool(waarde)
    if isinstance(waarde, str):
        s = waarde.strip().lower()
        if s in ("ja", "true", "1", "wel"):
            return True
        if s in ("nee", "false", "0", "geen", ""):
            return False
    raise ValueError(f"{naam} moet ja/nee (boolean) zijn")


def _vrouw(geslacht):
    g = (geslacht or "").strip().lower()
    if g.startswith(("v", "f")):
        return True
    if g.startswith("m"):
        return False
    raise ValueError("geslacht moet 'man' of 'vrouw' zijn")


def _normaliseer_invoer(fn, invoer):
    geldige_params = list(inspect.signature(fn).parameters)
    geldig_set = set(geldige_params)
    schoon = {k: v for k, v in (invoer or {}).items() if v not in (None, "")}
    res = {}
    for k, v in schoon.items():
        if k == "creatinine_umol" and "creatinine" in geldig_set:
            res.setdefault("creatinine", v)
            res.setdefault("eenheid", "umol/l")
            continue
        if k == "creatinine_mgdl" and "creatinine" in geldig_set:
            res.setdefault("creatinine", v)
            res.setdefault("eenheid", "mg/dl")
            continue
        if k in geldig_set:
            res[k] = v
            continue
        doel = ALIASSEN.get(k)
        if doel and doel in geldig_set:
            res.setdefault(doel, v)
        else:
            res[k] = v
    onbekend = sorted(set(res) - geldig_set)
    if onbekend:
        raise ValueError(f"onbekende parameter(s): {', '.join(onbekend)}; geldig: {', '.join(geldige_params)}")
    return res


def cockcroft_gault(leeftijd, gewicht_kg, creatinine, geslacht, eenheid="umol/l", lengte_cm=None):
    lt = _getal(leeftijd, "leeftijd", min_w=0, max_w=130, strikt_min=True)
    gw = _getal(gewicht_kg, "gewicht_kg", min_w=0.5, max_w=350)
    scr, creat_v, eenheid_lbl = _creatinine_mgdl(creatinine, eenheid)
    vrouw = _vrouw(geslacht)
    gesl_lbl = "vrouw" if vrouw else "man"
    factor = 0.85 if vrouw else 1.0
    crcl = (140 - lt) * gw / (72 * scr) * factor

    uitkomst = f"creatinineklaring {crcl:.0f} ml/min (Cockcroft-Gault; {gesl_lbl}, {lt:g} jr, {gw:g} kg, creat {creat_v:g} {eenheid_lbl})"
    waarschuwingen = []
    if lengte_cm is not None:
        cm = _getal(lengte_cm, "lengte_cm", min_w=40, max_w=250)
        bmi_val = gw / (cm / 100.0) ** 2
        ibw = (45.5 if vrouw else 50.0) + 0.9 * (cm - 152.4)
        if bmi_val >= 30 and ibw > 0 and gw > ibw:
            adj_w = ibw + 0.4 * (gw - ibw)
            crcl_adj = (140 - lt) * adj_w / (72 * scr) * factor
            uitkomst += f"; aangepast gewicht ({adj_w:.1f} kg bij BMI {bmi_val:.1f}): {crcl_adj:.0f} ml/min"
            waarschuwingen.append(
                "Bij obesitas (BMI ≥ 30) overschat Cockcroft-Gault op totaal lichaamsgewicht de klaring; "
                "gebruik zo nodig aangepast lichaamsgewicht of CKD-EPI."
            )
    elif gw >= 100:
        waarschuwingen.append(
            "Bij obesitas kan Cockcroft-Gault op totaal lichaamsgewicht de nierfunctie overschatten; "
            "overweeg aangepast gewicht (geef lengte_cm mee) of CKD-EPI."
        )
    res = {"uitkomst": uitkomst, "waarde": round(crcl, 1)}
    if waarschuwingen:
        res["waarschuwingen"] = waarschuwingen
    return res


def ckd_epi_2021(leeftijd, creatinine, geslacht, eenheid="umol/l"):
    lt = _getal(leeftijd, "leeftijd", min_w=0, max_w=130, strikt_min=True)
    if lt < 18:
        raise ValueError("CKD-EPI 2021 is alleen gevalideerd voor volwassenen (≥ 18 jaar)")
    scr, creat_v, eenheid_lbl = _creatinine_mgdl(creatinine, eenheid)
    vrouw = _vrouw(geslacht)
    gesl_lbl = "vrouw" if vrouw else "man"
    kappa, alpha = (0.7, -0.241) if vrouw else (0.9, -0.302)
    egfr = 142 * min(scr / kappa, 1) ** alpha * max(scr / kappa, 1) ** -1.200 * 0.9938 ** lt
    if vrouw:
        egfr *= 1.012
    return {
        "uitkomst": f"eGFR {egfr:.0f} ml/min/1,73m² (CKD-EPI 2021; {gesl_lbl}, {lt:g} jr, creat {creat_v:g} {eenheid_lbl})",
        "waarde": round(egfr, 1),
        "waarschuwingen": [
            "CKD-EPI 2021 kan licht afwijken van labs met CKD-EPI 2009; onbetrouwbaar bij acuut nierfalen, "
            "sterk afwijkende spiermassa, zwangerschap of gebruik van trimethoprim/cimetidine."
        ],
    }


def hba1c_omrekenen(waarde, eenheid):
    e = (eenheid or "").lower().strip()
    if e in ("%", "procent"):
        v = _getal(waarde, "HbA1c (%)", min_w=2, max_w=25, strikt_min=True)
        mmol = (v - 2.15) * 10.929
        return {"uitkomst": f"HbA1c {v:g}% = {mmol:.0f} mmol/mol", "waarde": round(mmol, 1)}
    if e in ("mmol/mol", "mmol"):
        v = _getal(waarde, "HbA1c (mmol/mol)", min_w=10, max_w=250, strikt_min=True)
        pct = v / 10.929 + 2.15
        return {"uitkomst": f"HbA1c {v:.0f} mmol/mol = {pct:.1f}%", "waarde": round(pct, 2)}
    raise ValueError("eenheid moet '%' of 'mmol/mol' zijn")


def ldl_friedewald(totaal_cholesterol, hdl, triglyceriden):
    tc = _getal(totaal_cholesterol, "totaal_cholesterol", min_w=0, strikt_min=True)
    h = _getal(hdl, "hdl", min_w=0, strikt_min=True)
    tg = _getal(triglyceriden, "triglyceriden", min_w=0)
    if tg > 4.5:
        raise ValueError("Friedewald is onbetrouwbaar bij triglyceriden > 4,5 mmol/L: LDL direct laten bepalen")
    ldl = tc - h - tg / 2.2
    if ldl < 0:
        raise ValueError("ongeldige lipidenwaarden: berekende LDL is negatief")
    res = {
        "uitkomst": f"LDL {ldl:.1f} mmol/L (Friedewald; TC {tc:g}, HDL {h:g}, TG {tg:g} mmol/L)",
        "waarde": round(ldl, 2),
    }
    if tg > 2.5 or ldl < 1.8:
        res["waarschuwingen"] = [
            "Friedewald wordt minder nauwkeurig bij verhoogde triglyceriden (> 2,5 mmol/L) of laag LDL (< 1,8 mmol/L)."
        ]
    return res


def qtc(qt_ms, hartslag, geslacht=None):
    qt = _getal(qt_ms, "qt_ms", min_w=100, max_w=1000)
    hf = _getal(hartslag, "hartslag", min_w=20, max_w=300)
    vrouw = _vrouw(geslacht) if geslacht is not None else None
    rr = 60 / hf
    bazett = qt / math.sqrt(rr)
    fridericia = qt / rr ** (1 / 3)

    waarschuwingen = []
    buiten_normale_pols = hf < 60 or hf > 100
    if buiten_normale_pols:
        waarschuwingen.append("Bij hartslag < 60 of > 100/min is Fridericia betrouwbaarder dan Bazett.")
        meetwaarde = fridericia
    else:
        meetwaarde = max(bazett, fridericia)

    grens = 460 if vrouw is True else 450
    if meetwaarde >= 500:
        duiding = "sterk verlengd (≥ 500 ms: verhoogd risico op torsades de pointes)"
        waarschuwingen.append("QTc ≥ 500 ms: verhoogd risico op torsades de pointes; beoordeel en overleg direct.")
    elif vrouw is None and 450 < meetwaarde <= 460:
        duiding = "verlengd (> 450 ms man / > 460 ms vrouw)"
    elif meetwaarde > grens:
        duiding = "verlengd"
    else:
        duiding = "niet verlengd"

    res = {
        "uitkomst": f"QTc {bazett:.0f} ms (Bazett), {fridericia:.0f} ms (Fridericia) — {duiding} (QT {qt:g} ms, HF {hf:g}/min)",
        "waarde": round(fridericia),
    }
    if waarschuwingen:
        res["waarschuwingen"] = waarschuwingen
    return res


def dosering_per_kg(gewicht_kg, mg_per_kg_per_dag, doses_per_dag, max_mg_per_dag=None, concentratie_mg_per_ml=None):
    gw = _getal(gewicht_kg, "gewicht_kg", min_w=0, max_w=350, strikt_min=True)
    mg_kg = _getal(mg_per_kg_per_dag, "mg_per_kg_per_dag", min_w=0, strikt_min=True)
    doses = _geheel(doses_per_dag, "doses_per_dag", min_w=1, max_w=24)
    per_dag = gw * mg_kg
    begrensd = ""
    if max_mg_per_dag is not None:
        max_mg = _getal(max_mg_per_dag, "max_mg_per_dag", min_w=0, strikt_min=True)
        if per_dag > max_mg:
            per_dag = max_mg
            begrensd = " (begrensd op maximum)"
    per_dosis = per_dag / doses
    uitkomst = f"{per_dag:.0f} mg/dag{begrensd} = {doses} dd {per_dosis:.0f} mg"
    res = {"uitkomst": uitkomst, "waarde": round(per_dag, 1)}
    if concentratie_mg_per_ml is not None:
        conc = _getal(concentratie_mg_per_ml, "concentratie_mg_per_ml", min_w=0, strikt_min=True)
        ml_per_dag = per_dag / conc
        ml_per_dosis = per_dosis / conc
        ml_afg = round(ml_per_dosis * 2) / 2 if ml_per_dosis >= 1 else round(ml_per_dosis, 1)
        res["uitkomst"] += f" ({ml_per_dag:.1f} ml/dag = {ml_per_dosis:.1f} ml/dosis, praktisch {ml_afg:g} ml bij {conc:g} mg/ml)"
        res["ml_per_dag"] = round(ml_per_dag, 2)
        res["ml_per_dosis"] = round(ml_per_dosis, 2)
    res["uitkomst"] += f" [gewicht {gw:g} kg, {mg_kg:g} mg/kg/dag]"
    return res


def bmi(gewicht_kg, lengte_cm, leeftijd=None):
    gw = _getal(gewicht_kg, "gewicht_kg", min_w=1, max_w=350)
    cm = _getal(lengte_cm, "lengte_cm", min_w=40, max_w=250)
    lt = _getal(leeftijd, "leeftijd", min_w=0, max_w=130, strikt_min=True) if leeftijd is not None else None
    m = cm / 100.0
    val = gw / (m * m)
    waarschuwingen = []
    if lt is not None and lt < 18:
        cat = "kind/adolescent (< 18 jr): gebruik leeftijds- en geslachtsspecifieke groeicurve (IOTF)"
        waarschuwingen.append("Volwassen BMI-afkappunten gelden niet onder 18 jaar.")
    else:
        if val < 18.5:
            cat = "ondergewicht"
        elif val < 25:
            cat = "normaal gewicht"
        elif val < 30:
            cat = "overgewicht"
        else:
            cat = "obesitas"
        if lt is None and cm < 140:
            waarschuwingen.append("Lengte < 140 cm: volwassen BMI-grenzen gelden niet onder 18 jaar.")
    res = {"uitkomst": f"BMI {val:.1f} kg/m² ({cat}) [{gw:g} kg, {cm:g} cm]", "waarde": round(val, 1)}
    if waarschuwingen:
        res["waarschuwingen"] = waarschuwingen
    return res


def cha2ds2_vasc(leeftijd, geslacht, hartfalen=False, hypertensie=False, diabetes=False, cva_tia=False, vaatziekte=False):
    lt = _getal(leeftijd, "leeftijd", min_w=0, max_w=130, strikt_min=True)
    vrouw = _vrouw(geslacht)
    onderdelen = []
    score = 0
    if _bool(hartfalen, "hartfalen"):
        score += 1
        onderdelen.append("hartfalen (+1)")
    if _bool(hypertensie, "hypertensie"):
        score += 1
        onderdelen.append("hypertensie (+1)")
    if lt >= 75:
        score += 2
        onderdelen.append("leeftijd ≥ 75 (+2)")
    elif lt >= 65:
        score += 1
        onderdelen.append("leeftijd 65-74 (+1)")
    if _bool(diabetes, "diabetes"):
        score += 1
        onderdelen.append("diabetes (+1)")
    if _bool(cva_tia, "cva_tia"):
        score += 2
        onderdelen.append("CVA/TIA (+2)")
    if _bool(vaatziekte, "vaatziekte"):
        score += 1
        onderdelen.append("vaatziekte (+1)")
    if vrouw:
        score += 1
        onderdelen.append("vrouw (+1)")

    score_va = score - (1 if vrouw else 0)
    if (not vrouw and score >= 2) or (vrouw and score >= 3):
        duiding = "indicatie voor orale antistolling"
    elif (not vrouw and score == 1) or (vrouw and score == 2):
        duiding = "overweeg orale antistolling (individuele afweging)"
    else:
        duiding = "geen indicatie voor orale antistolling"
    detail = ", ".join(onderdelen) or "geen risicofactoren"
    return {
        "uitkomst": f"CHA2DS2-VASc {score} ({duiding}; CHA2DS2-VA {score_va}; meegeteld: {detail})",
        "waarde": score,
        "onderdelen": onderdelen,
    }


def curb65(leeftijd, verwardheid=False, ademfrequentie=None, systolisch=None, diastolisch=None, ureum_mmol=None):
    lt = _getal(leeftijd, "leeftijd", min_w=0, max_w=130, strikt_min=True)
    onderdelen = []
    ontbrekend = []

    c = 1 if _bool(verwardheid, "verwardheid") else 0
    if c:
        onderdelen.append("verwardheid (+1)")

    heeft_ureum = ureum_mmol is not None
    if heeft_ureum:
        ur = _getal(ureum_mmol, "ureum_mmol", min_w=0, max_w=100)
        u = 1 if ur > 7 else 0
        if u:
            onderdelen.append(f"ureum {ur:g} > 7 (+1)")
    else:
        u = 0

    if ademfrequentie is not None:
        af = _getal(ademfrequentie, "ademfrequentie", min_w=1, max_w=80)
        r = 1 if af >= 30 else 0
        if r:
            onderdelen.append(f"ademfrequentie {af:g}/min (+1)")
    else:
        r = 0
        ontbrekend.append("ademfrequentie")

    if systolisch is None and diastolisch is None:
        b = 0
        ontbrekend.append("bloeddruk")
    else:
        sys_laag = systolisch is not None and _getal(systolisch, "systolisch", min_w=30, max_w=300) < 90
        dia_laag = diastolisch is not None and _getal(diastolisch, "diastolisch", min_w=10, max_w=200) <= 60
        b = 1 if (sys_laag or dia_laag) else 0
        if b:
            onderdelen.append("lage bloeddruk (+1)")

    a = 1 if lt >= 65 else 0
    if a:
        onderdelen.append(f"leeftijd {lt:g} jr (+1)")

    score = c + u + r + b + a
    if heeft_ureum:
        naam = "CURB-65"
        cat = "laag risico (thuisbehandeling mogelijk)" if score <= 1 else (
            "matig risico (overweeg ziekenhuisbeoordeling)" if score == 2 else "hoog risico (opname overwegen)"
        )
    else:
        naam = "CRB-65"
        cat = "laag risico (thuisbehandeling mogelijk)" if score == 0 else (
            "matig risico (beoordeel verwijzing/opname)" if score <= 2 else "hoog risico (spoedopname overwegen)"
        )

    detail = ", ".join(onderdelen) or "geen punten"
    uitkomst = f"{naam} {score} ({cat}; meegeteld: {detail})"
    res = {"uitkomst": uitkomst, "waarde": score, "onderdelen": onderdelen}
    if ontbrekend:
        res["uitkomst"] += f"; let op: {', '.join(ontbrekend)} niet opgegeven"
        res["waarschuwingen"] = [
            f"Niet opgegeven: {', '.join(ontbrekend)} (telt als 0 — werkelijke score kan hoger zijn)."
        ]
    return res


def wells_dvt(actieve_maligniteit=False, immobilisatie=False, bedrust_of_operatie=False,
              pijn_diep_veneustraject=False, gezwollen_been=False, kuitverschil_3cm=False,
              pitting_oedeem=False, collaterale_venen=False, eerdere_dvt=False, alternatieve_diagnose=False):
    vlaggen = [
        ("actieve_maligniteit", "actieve maligniteit (+1)", actieve_maligniteit),
        ("immobilisatie", "immobilisatie (+1)", immobilisatie),
        ("bedrust_of_operatie", "bedrust/operatie (+1)", bedrust_of_operatie),
        ("pijn_diep_veneustraject", "pijn diep veneus traject (+1)", pijn_diep_veneustraject),
        ("gezwollen_been", "gezwollen been (+1)", gezwollen_been),
        ("kuitverschil_3cm", "kuitverschil ≥ 3 cm (+1)", kuitverschil_3cm),
        ("pitting_oedeem", "pitting oedeem (+1)", pitting_oedeem),
        ("collaterale_venen", "collaterale venen (+1)", collaterale_venen),
        ("eerdere_dvt", "eerdere DVT (+1)", eerdere_dvt),
    ]
    onderdelen = [label for naam, label, v in vlaggen if _bool(v, naam)]
    score = len(onderdelen)
    if _bool(alternatieve_diagnose, "alternatieve_diagnose"):
        score -= 2
        onderdelen.append("alternatieve diagnose (-2)")
    duiding = "laag risico (D-dimeer bepalen)" if score <= 1 else "hoog risico (compressie-echografie geïndiceerd)"
    detail = ", ".join(onderdelen) or "geen criteria"
    return {
        "uitkomst": f"Wells DVT {score} ({duiding}; meegeteld: {detail})",
        "waarde": score,
        "onderdelen": onderdelen,
        "waarschuwingen": [
            "In de Nederlandse huisartsenpraktijk beveelt NHG DVT de eerstelijnsbeslisregel (dvt_oudega) aan."
        ],
    }


def dvt_oudega(geslacht, oestrogeen_of_prikpil=False, maligniteit=False, operatie_laatste_maand=False,
               geen_been_trauma=False, uitgezette_venen=False, kuitverschil_3cm=False):
    man = not _vrouw(geslacht)
    items = [
        ("mannelijk geslacht (+1)", man, 1),
        ("oestrogeen/prikpil (+1)", _bool(oestrogeen_of_prikpil, "oestrogeen_of_prikpil"), 1),
        ("maligniteit (+1)", _bool(maligniteit, "maligniteit"), 1),
        ("operatie laatste maand (+1)", _bool(operatie_laatste_maand, "operatie_laatste_maand"), 1),
        ("geen been-trauma dat zwelling verklaart (+1)", _bool(geen_been_trauma, "geen_been_trauma"), 1),
        ("uitgezette venen been (+1)", _bool(uitgezette_venen, "uitgezette_venen"), 1),
        ("kuitomvang verschil ≥ 3 cm (+2)", _bool(kuitverschil_3cm, "kuitverschil_3cm"), 2),
    ]
    onderdelen = [label for label, actief, _ in items if actief]
    score = sum(pt for _, actief, pt in items if actief)
    if score <= 3:
        duiding = "niet verhoogd: D-dimeer bepalen (afkapwaarde < 500 ng/ml of < 0,5 mg/L)"
    else:
        duiding = "verhoogd: direct compressie-echografie aanvragen"
    detail = ", ".join(onderdelen) or "geen risicofactoren"
    return {
        "uitkomst": f"Eerstelijnsbeslisregel DVT (Oudega) {score} ({duiding}; meegeteld: {detail})",
        "waarde": score,
        "onderdelen": onderdelen,
        "waarschuwingen": [
            "Niet gebruiken bij zwangerschap/kraamperiode, klachten > 30 dagen of huidig antistollingsgebruik "
            "(VKA/DOAC/heparine): vraag dan direct echografie aan."
        ],
    }


def years_longembolie(tekenen_dvt=False, hemoptoe=False, le_meest_waarschijnlijk=False, d_dimeer_ng_ml=None):
    items = [
        ("klinische tekenen trombosebeen (+1)", _bool(tekenen_dvt, "tekenen_dvt")),
        ("hemoptoë (+1)", _bool(hemoptoe, "hemoptoe")),
        ("longembolie meest waarschijnlijke diagnose (+1)", _bool(le_meest_waarschijnlijk, "le_meest_waarschijnlijk")),
    ]
    onderdelen = [label for label, actief in items if actief]
    score = len(onderdelen)
    afkap = 1000 if score == 0 else 500
    afkap_mgl = "1,0" if score == 0 else "0,5"
    detail = ", ".join(onderdelen) or "0 YEARS-items"
    if d_dimeer_ng_ml is not None:
        dd = _getal(d_dimeer_ng_ml, "d_dimeer_ng_ml", min_w=0, max_w=100000)
        if 0 < dd <= 20:
            raise ValueError(
                "d_dimeer_ng_ml ≤ 20 is onwaarschijnlijk in ng/ml; bedoelde u mg/L? (vermenigvuldig met 1000 voor ng/ml)"
            )
        conclusie = (
            f"D-dimeer {dd:g} ng/ml < afkapwaarde {afkap} ng/ml ({afkap_mgl} mg/L): longembolie voldoende uitgesloten"
            if dd < afkap
            else f"D-dimeer {dd:g} ng/ml ≥ afkapwaarde {afkap} ng/ml ({afkap_mgl} mg/L): direct verwijzen voor beeldvorming (CT-angiografie)"
        )
    else:
        conclusie = f"D-dimeer-afkapwaarde {afkap} ng/ml ({afkap_mgl} mg/L)"
    return {
        "uitkomst": f"YEARS-algoritme {score} ({conclusie}; meegeteld: {detail})",
        "waarde": score,
        "onderdelen": onderdelen,
        "waarschuwingen": [
            "Alleen bij ABCDE-stabiele patiënten; niet gebruiken bij zwangerschap/kraamperiode, "
            "klachten > 30 dagen of huidig antistollingsgebruik."
        ],
    }


def jicht_janssens(geslacht, eerdere_monoartritis=False, binnen_1_dag=False, roodheid=False, mtp1=False,
                   cv_voorgeschiedenis=False, urinezuur_boven_035=False, urinezuur_mmol=None):
    man = not _vrouw(geslacht)
    if urinezuur_mmol is not None:
        uz = _getal(urinezuur_mmol, "urinezuur_mmol", min_w=0, max_w=2.0, strikt_min=True)
        uz_hoog = uz > 0.35
        uz_label = f"urinezuur {uz:g} > 0,35 mmol/L (+3,5)"
    else:
        uz_hoog = _bool(urinezuur_boven_035, "urinezuur_boven_035")
        uz_label = "urinezuur > 0,35 mmol/L (+3,5)"

    items = [
        ("mannelijk geslacht (+2)", man, 2.0),
        ("eerdere vergelijkbare monoartritis (+2)", _bool(eerdere_monoartritis, "eerdere_monoartritis"), 2.0),
        ("binnen 1 dag ontstaan (+0,5)", _bool(binnen_1_dag, "binnen_1_dag"), 0.5),
        ("roodheid gewricht (+1)", _bool(roodheid, "roodheid"), 1.0),
        ("MTP1-gewricht aangedaan (+2,5)", _bool(mtp1, "mtp1"), 2.5),
        ("cardiovasculaire voorgeschiedenis (+1,5)", _bool(cv_voorgeschiedenis, "cv_voorgeschiedenis"), 1.5),
        (uz_label, uz_hoog, 3.5),
    ]
    onderdelen = [label for label, actief, _ in items if actief]
    score = round(sum(pt for _, actief, pt in items if actief), 1)
    if score >= 8:
        duiding = "hoge waarschijnlijkheid jicht (> 85%)"
    elif score <= 4:
        duiding = "lage waarschijnlijkheid jicht (< 5%)"
    else:
        duiding = "onzekere waarschijnlijkheid (tussen 4 en 8)"
    detail = ", ".join(onderdelen) or "geen criteria"
    return {
        "uitkomst": f"Jicht-beslisregel (Janssens) {score:g} ({duiding}; meegeteld: {detail})",
        "waarde": score,
        "onderdelen": onderdelen,
    }


def kdigo_nierschade(egfr, acr_mg_mmol):
    g_val = _getal(egfr, "egfr", min_w=0, max_w=200, strikt_min=True)
    a_val = _getal(acr_mg_mmol, "acr_mg_mmol", min_w=0, max_w=2000)

    if g_val >= 90:
        g = "G1"
    elif g_val >= 60:
        g = "G2"
    elif g_val >= 45:
        g = "G3a"
    elif g_val >= 30:
        g = "G3b"
    elif g_val >= 15:
        g = "G4"
    else:
        g = "G5"

    if a_val < 3:
        a = "A1"
    elif a_val <= 30:
        a = "A2"
    else:
        a = "A3"

    if g in ("G1", "G2") and a == "A1":
        risico, toelichting = "groen", "geen verhoogd risico"
    elif (g in ("G1", "G2") and a == "A2") or (g == "G3a" and a == "A1"):
        risico, toelichting = "geel", "licht verhoogd risico"
    elif (g in ("G1", "G2") and a == "A3") or (g == "G3a" and a == "A2") or (g == "G3b" and a == "A1"):
        risico, toelichting = "oranje", "matig verhoogd risico"
    else:
        risico, toelichting = "rood", "sterk verhoogd risico"

    stadium = f"{g}{a}"
    return {
        "uitkomst": (
            f"Chronische nierschade stadium {stadium} — risicocategorie {risico} "
            f"({toelichting}; eGFR {g_val:g} ml/min/1,73m², ACR {a_val:g} mg/mmol)"
        ),
        "waarde": stadium,
        "risico": risico,
    }


def tis_eczeem(roodheid, oedeem_papels, krabeffecten):
    r = _geheel(roodheid, "roodheid", min_w=0, max_w=3)
    o = _geheel(oedeem_papels, "oedeem_papels", min_w=0, max_w=3)
    k = _geheel(krabeffecten, "krabeffecten", min_w=0, max_w=3)
    score = r + o + k
    ernst = "mild eczeem" if score < 3 else ("matig eczeem" if score <= 5 else "ernstig eczeem")
    return {
        "uitkomst": f"TIS-score {score} ({ernst}; roodheid {r}, oedeem/papels {o}, krabeffecten {k})",
        "waarde": score,
    }


STOFFEN_OMREKEN = {
    "glucose": ("glucose", 18.018, "mmol/L", 2),
    "cholesterol": ("cholesterol", 38.67, "mmol/L", 2),
    "totaal_cholesterol": ("cholesterol", 38.67, "mmol/L", 2),
    "ldl": ("LDL-cholesterol", 38.67, "mmol/L", 2),
    "hdl": ("HDL-cholesterol", 38.67, "mmol/L", 2),
    "triglyceriden": ("triglyceriden", 88.57, "mmol/L", 2),
    "tg": ("triglyceriden", 88.57, "mmol/L", 2),
    "creatinine": ("creatinine", 88.42, "µmol/l", 1),
}


def eenheid_omrekenen(stof, waarde, van_eenheid):
    s = (stof or "").strip().lower().replace(" ", "_")
    if s not in STOFFEN_OMREKEN:
        raise ValueError("ondersteunde stoffen: glucose, cholesterol, ldl, hdl, triglyceriden, creatinine")
    label, factor, nl_eenheid, dec = STOFFEN_OMREKEN[s]
    v = _getal(waarde, "waarde", min_w=0, strikt_min=True)
    e = (van_eenheid or "").strip().lower().replace("µ", "u")
    if e in ("mg/dl", "mg"):
        omgerekend = v / factor if nl_eenheid == "mmol/L" else v * factor
        fmt = f"{omgerekend:.{dec}f}" if nl_eenheid == "mmol/L" else f"{omgerekend:.0f}"
        return {
            "uitkomst": f"{label} {v:g} mg/dL = {fmt} {nl_eenheid}",
            "waarde": round(omgerekend, dec),
        }
    if e in ("mmol/l", "mmol") and nl_eenheid == "mmol/L":
        mgdl = v * factor
        return {
            "uitkomst": f"{label} {v:g} mmol/L = {mgdl:.0f} mg/dL",
            "waarde": round(mgdl, 1),
        }
    if e in ("umol/l", "umol") and nl_eenheid == "µmol/l":
        mgdl = v / factor
        return {
            "uitkomst": f"{label} {v:g} µmol/l = {mgdl:.2f} mg/dL",
            "waarde": round(mgdl, 2),
        }
    raise ValueError(f"ongeldige eenheid '{van_eenheid}' voor {label} (gebruik mg/dL of {nl_eenheid})")


TOOLS = {
    "cockcroft_gault": (
        cockcroft_gault,
        "leeftijd, gewicht_kg, creatinine, geslacht, eenheid ('umol/l' of 'mg/dl'), lengte_cm (optioneel bij obesitas)",
        "Cockcroft & Gault (Nephron 1976); let op bij obesitas (NHG/KNMP)",
    ),
    "ckd_epi_2021": (
        ckd_epi_2021,
        "leeftijd, creatinine, geslacht, eenheid ('umol/l' of 'mg/dl')",
        "CKD-EPI 2021 rasvrij (Inker et al., NEJM 2021) / NHG Chronische nierschade",
    ),
    "hba1c_omrekenen": (
        hba1c_omrekenen,
        "waarde, eenheid ('%' of 'mmol/mol')",
        "IFCC-NGSP master equation (NHG Diabetes mellitus type 2)",
    ),
    "ldl_friedewald": (
        ldl_friedewald,
        "totaal_cholesterol, hdl, triglyceriden (alle mmol/L)",
        "Friedewald-formule (mmol/L) / NHG CVRM",
    ),
    "qtc": (
        qtc,
        "qt_ms, hartslag, geslacht (optioneel: 'man' of 'vrouw')",
        "Bazett (1920) & Fridericia (1920); grenswaarden NHG/NVVC (man > 450 ms, vrouw > 460 ms, ≥ 500 ms hoog risico)",
    ),
    "dosering_per_kg": (
        dosering_per_kg,
        "gewicht_kg, mg_per_kg_per_dag, doses_per_dag, max_mg_per_dag (optioneel), concentratie_mg_per_ml (optioneel voor suspensie-ml)",
        "Gewichtsdosering (controleer altijd tegen Kinderformularium / FK)",
    ),
    "bmi": (
        bmi,
        "gewicht_kg, lengte_cm, leeftijd (optioneel)",
        "WHO BMI-indeling (volwassenen ≥ 18 jaar) / NHG Obesitas",
    ),
    "cha2ds2_vasc": (
        cha2ds2_vasc,
        "leeftijd, geslacht, hartfalen, hypertensie, diabetes, cva_tia, vaatziekte (booleans optioneel)",
        "NHG-Standaard Atriumfibrilleren (CHA2DS2-VASc); ESC 2024 gebruikt CHA2DS2-VA",
    ),
    "curb65": (
        curb65,
        "leeftijd, verwardheid, ademfrequentie, systolisch, diastolisch, ureum_mmol (optioneel; zonder ureum = CRB-65)",
        "CURB-65 / CRB-65 (Lim et al., Thorax 2003; ondersteunend naast klinisch oordeel in NHG Acuut hoesten)",
    ),
    "dvt_oudega": (
        dvt_oudega,
        "geslacht, oestrogeen_of_prikpil, maligniteit, operatie_laatste_maand, geen_been_trauma, uitgezette_venen, kuitverschil_3cm (booleans)",
        "NHG-Standaard Diepveneuze trombose en longembolie (Tabel 1: Eerstelijnsbeslisregel DVT / Oudega)",
    ),
    "wells_dvt": (
        wells_dvt,
        "actieve_maligniteit, immobilisatie, bedrust_of_operatie, pijn_diep_veneustraject, gezwollen_been, kuitverschil_3cm, pitting_oedeem, collaterale_venen, eerdere_dvt, alternatieve_diagnose",
        "Wells DVT-score (2e lijn; voor de Nederlandse 1e lijn heeft dvt_oudega uit NHG DVT de voorkeur)",
    ),
    "years_longembolie": (
        years_longembolie,
        "tekenen_dvt, hemoptoe, le_meest_waarschijnlijk (booleans), d_dimeer_ng_ml (optioneel)",
        "NHG-Standaard Diepveneuze trombose en longembolie (Tabel 2: YEARS-algoritme)",
    ),
    "jicht_janssens": (
        jicht_janssens,
        "geslacht, eerdere_monoartritis, binnen_1_dag, roodheid, mtp1, cv_voorgeschiedenis, urinezuur_boven_035 (booleans), urinezuur_mmol (optioneel)",
        "NHG-Standaard Artritis (Diagnostische beslisregel jicht / Janssens)",
    ),
    "kdigo_nierschade": (
        kdigo_nierschade,
        "egfr, acr_mg_mmol",
        "NHG-Standaard Chronische nierschade (KDIGO-stadiëring eGFR en ACR)",
    ),
    "tis_eczeem": (
        tis_eczeem,
        "roodheid, oedeem_papels, krabeffecten (0-3)",
        "NHG-Standaard Eczeem (Three-Item-Severity score)",
    ),
    "eenheid_omrekenen": (
        eenheid_omrekenen,
        "stof ('glucose', 'cholesterol', 'ldl', 'hdl', 'triglyceriden', 'creatinine'), waarde, van_eenheid ('mg/dl', 'mmol/l', 'umol/l')",
        "Standaard molaire omrekenfactoren klinische chemie (NVKC)",
    ),
}


_NUM = {"type": "number"}
_OPT_NUM = {"type": ["number", "null"]}
_INT = {"type": "integer"}
_BOOL = {"type": "boolean"}
_GESLACHT = {"type": "string", "enum": ["man", "vrouw"]}
_OPT_GESLACHT = {"type": ["string", "null"], "enum": ["man", "vrouw", None]}
_CREAT_EENH = {"type": "string", "enum": ["umol/l", "mg/dl"]}


def _obj(props, req):
    return {"type": "object", "properties": props, "required": list(req), "additionalProperties": False}


TOOL_SCHEMAS = {
    "cockcroft_gault": _obj(
        {"leeftijd": _NUM, "gewicht_kg": _NUM, "creatinine": _NUM, "geslacht": _GESLACHT,
         "eenheid": _CREAT_EENH, "lengte_cm": _OPT_NUM},
        ["leeftijd", "gewicht_kg", "creatinine", "geslacht"],
    ),
    "ckd_epi_2021": _obj(
        {"leeftijd": _NUM, "creatinine": _NUM, "geslacht": _GESLACHT, "eenheid": _CREAT_EENH},
        ["leeftijd", "creatinine", "geslacht"],
    ),
    "hba1c_omrekenen": _obj(
        {"waarde": _NUM, "eenheid": {"type": "string", "enum": ["%", "mmol/mol"]}},
        ["waarde", "eenheid"],
    ),
    "ldl_friedewald": _obj(
        {"totaal_cholesterol": _NUM, "hdl": _NUM, "triglyceriden": _NUM},
        ["totaal_cholesterol", "hdl", "triglyceriden"],
    ),
    "qtc": _obj(
        {"qt_ms": _NUM, "hartslag": _NUM, "geslacht": _OPT_GESLACHT},
        ["qt_ms", "hartslag"],
    ),
    "dosering_per_kg": _obj(
        {"gewicht_kg": _NUM, "mg_per_kg_per_dag": _NUM, "doses_per_dag": _INT,
         "max_mg_per_dag": _OPT_NUM, "concentratie_mg_per_ml": _OPT_NUM},
        ["gewicht_kg", "mg_per_kg_per_dag", "doses_per_dag"],
    ),
    "bmi": _obj(
        {"gewicht_kg": _NUM, "lengte_cm": _NUM, "leeftijd": _OPT_NUM},
        ["gewicht_kg", "lengte_cm"],
    ),
    "cha2ds2_vasc": _obj(
        {"leeftijd": _NUM, "geslacht": _GESLACHT, "hartfalen": _BOOL, "hypertensie": _BOOL,
         "diabetes": _BOOL, "cva_tia": _BOOL, "vaatziekte": _BOOL},
        ["leeftijd", "geslacht"],
    ),
    "curb65": _obj(
        {"leeftijd": _NUM, "verwardheid": _BOOL, "ademfrequentie": _OPT_NUM,
         "systolisch": _OPT_NUM, "diastolisch": _OPT_NUM, "ureum_mmol": _OPT_NUM},
        ["leeftijd"],
    ),
    "dvt_oudega": _obj(
        {"geslacht": _GESLACHT, "oestrogeen_of_prikpil": _BOOL, "maligniteit": _BOOL,
         "operatie_laatste_maand": _BOOL, "geen_been_trauma": _BOOL,
         "uitgezette_venen": _BOOL, "kuitverschil_3cm": _BOOL},
        ["geslacht"],
    ),
    "wells_dvt": _obj(
        {"actieve_maligniteit": _BOOL, "immobilisatie": _BOOL, "bedrust_of_operatie": _BOOL,
         "pijn_diep_veneustraject": _BOOL, "gezwollen_been": _BOOL, "kuitverschil_3cm": _BOOL,
         "pitting_oedeem": _BOOL, "collaterale_venen": _BOOL, "eerdere_dvt": _BOOL,
         "alternatieve_diagnose": _BOOL},
        [],
    ),
    "years_longembolie": _obj(
        {"tekenen_dvt": _BOOL, "hemoptoe": _BOOL, "le_meest_waarschijnlijk": _BOOL,
         "d_dimeer_ng_ml": _OPT_NUM},
        [],
    ),
    "jicht_janssens": _obj(
        {"geslacht": _GESLACHT, "eerdere_monoartritis": _BOOL, "binnen_1_dag": _BOOL,
         "roodheid": _BOOL, "mtp1": _BOOL, "cv_voorgeschiedenis": _BOOL,
         "urinezuur_boven_035": _BOOL, "urinezuur_mmol": _OPT_NUM},
        ["geslacht"],
    ),
    "kdigo_nierschade": _obj(
        {"egfr": _NUM, "acr_mg_mmol": _NUM},
        ["egfr", "acr_mg_mmol"],
    ),
    "tis_eczeem": _obj(
        {"roodheid": _INT, "oedeem_papels": _INT, "krabeffecten": _INT},
        ["roodheid", "oedeem_papels", "krabeffecten"],
    ),
    "eenheid_omrekenen": _obj(
        {"stof": {"type": "string", "enum": ["glucose", "cholesterol", "ldl", "hdl", "triglyceriden", "creatinine"]},
         "waarde": _NUM, "van_eenheid": {"type": "string", "enum": ["mg/dl", "mmol/l", "umol/l"]}},
        ["stof", "waarde", "van_eenheid"],
    ),
}

_TOOL_PATRONEN = [
    ("ckd_epi_2021", r"ckd-?epi|egfr|creatinine|nierfunctie"),
    ("cockcroft_gault", r"cockcroft|creatinineklaring|\bklaring\b"),
    ("kdigo_nierschade", r"kdigo|\bacr\b|albumine.?creatinine"),
    ("dosering_per_kg", r"\d\s*(?:kg|kilo)|mg/kg|per dosis|suspensie|mg/ml|mg/5\s*ml|gewicht"),
    ("dvt_oudega", r"oudega|kuitverschil|kuitomvang|trombosebeen|\bdvt\b"),
    ("wells_dvt", r"\bwells\b"),
    ("years_longembolie", r"\byears\b|longembolie|hemopto|d-?dimeer"),
    ("curb65", r"curb-?65|crb-?65|(?:ademfrequentie|ademhalingsfrequentie|\baf\b|\brr\b|bloeddruk|ureum)\s*(?:van\s*|:?\s*)?\d"),
    ("cha2ds2_vasc", r"cha2ds2|chads|(?:atriumfibrilleren|boezemfibrilleren).{0,80}(?:antistolling|score|risico|doac|hypertensie|diabetes|cva|tia)"),
    ("qtc", r"\bqtc\b|\bqt\b"),
    ("hba1c_omrekenen", r"hba1c|mmol/mol"),
    ("ldl_friedewald", r"friedewald|triglycerid|\bldl\b.*\bhdl\b|\bhdl\b.*\bldl\b"),
    ("bmi", r"\bbmi\b|lengte.*\bcm\b|\bcm\b.*\bkg\b"),
    ("jicht_janssens", r"janssens|mtp-?1|urinezuur"),
    ("tis_eczeem", r"tis-?score|krabeffecten"),
    ("eenheid_omrekenen", r"mg/dl|omreken"),
]


def kandidaat_tools(tekst, max_tools=4):
    """Selecteer alleen de relevante rekentools voor deze vraag (houdt JSON-schema klein en snel)."""
    t = tekst or ""
    hits = [naam for naam, pat in _TOOL_PATRONEN if re.search(pat, t, re.I)]
    if not hits and re.search(r"\bbereken\w*\b", t, re.I):
        return ["dosering_per_kg", "ckd_epi_2021", "cockcroft_gault", "bmi"]
    return hits[:max_tools]


def analyse_schema(tool_namen=None):
    """Bouw een compact, strikt per-tool JSON-schema voor taken.analyse()."""
    if tool_namen is None:
        tool_namen = list(TOOLS)
    geldig = [n for n in tool_namen if n in TOOL_SCHEMAS]
    if not geldig:
        berek_schema = {"type": "array", "maxItems": 0, "items": {"type": "string"}}
    elif len(geldig) == 1:
        n = geldig[0]
        berek_schema = {
            "type": "array",
            "maxItems": 2,
            "items": _obj({"tool": {"type": "string", "enum": [n]}, "invoer": TOOL_SCHEMAS[n]}, ["tool", "invoer"]),
        }
    else:
        berek_schema = {
            "type": "array",
            "maxItems": 2,
            "items": {
                "anyOf": [
                    _obj({"tool": {"type": "string", "enum": [n]}, "invoer": TOOL_SCHEMAS[n]}, ["tool", "invoer"])
                    for n in geldig
                ]
            },
        }
    return {
        "type": "object",
        "properties": {
            "samenvatting": {"type": "string"},
            "zoektermen": {"type": "array", "maxItems": 6, "items": {"type": "string"}},
            "berekeningen": berek_schema,
        },
        "required": ["samenvatting", "zoektermen", "berekeningen"],
        "additionalProperties": False,
    }


def beschrijving(namen=None):
    items = [(n, TOOLS[n]) for n in namen if n in TOOLS] if namen is not None else list(TOOLS.items())
    return "\n".join(f"- {naam}({params})" for naam, (_, params, _) in items)


def voer_uit(naam, invoer):
    if naam not in TOOLS:
        return {"tool": naam, "fout": "onbekende tool"}
    fn, _, bron = TOOLS[naam]
    try:
        schoon = _normaliseer_invoer(fn, invoer)
        res = fn(**schoon)
        return {"tool": naam, "invoer": schoon, "bron": bron, **res}
    except Exception as e:  # noqa: BLE001
        return {"tool": naam, "invoer": invoer, "bron": bron, "fout": str(e)}
