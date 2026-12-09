#!/usr/bin/env python3
"""Testrunner: draait de casussen per taak en geeft een scoretabel.

  python3 evaluatie/run.py                         # alle taken, inclusief chat (het echte productiepad)
  python3 evaluatie/run.py --taak vraag            # één taak
  python3 evaluatie/run.py --taak vraag --baseline # NHG-vragen zonder bronnen (vergelijking)
  python3 evaluatie/run.py --model google/gemma-4-26b-a4b   # controlemodel
  python3 evaluatie/run.py --id pneumonie,ec_borst # alleen bepaalde casussen

Resultaten komen in evaluatie/resultaten/ (JSON met volledige uitvoer).
"""

import argparse
import json
import re
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harnas import chat, llm, rodevlaggen, taken  # noqa: E402
from harnas.verificatie import AFRAAD_RE, middelen, normaliseer  # noqa: E402

CASUSSEN = ROOT / "evaluatie" / "casussen"
RESULTATEN = ROOT / "evaluatie" / "resultaten"


def zonder_opmaak(tekst):
    """Markdown-vet/cursief en LaTeX ($, \\text{..}) weghalen, zodat '**niet** geïndiceerd' telt als 'niet geïndiceerd'."""
    tekst = re.sub(r"\\text\{\s*([^}]*)\}", r" \1", tekst)
    return re.sub(r"[*$]", "", tekst)


def bevat(tekst, alternatieven):
    t = normaliseer(zonder_opmaak(tekst))
    return any(normaliseer(a) in t for a in alternatieven)


def check_tekst(tekst, c, fouten):
    for groep in c.get("moet", []):
        if not bevat(tekst, groep):
            fouten.append(f"mist: {' / '.join(groep)}")
    for verboden in c.get("mag_niet", []):
        if bevat(tekst, [verboden]):
            fouten.append(f"bevat: {verboden}")
    v = c.get("volgorde")
    if v:
        t = normaliseer(zonder_opmaak(tekst))
        posities = [t.find(normaliseer(x)) for x in v]
        if -1 in posities or posities != sorted(posities):
            fouten.append(f"volgorde niet {' > '.join(v)}")


def beoordeel(taak, c, r):
    fouten = []
    res = r["resultaat"]
    if taak in ("vraag", "chat"):
        tekst = res.get("antwoord", "")
        if c.get("niet_gevonden"):
            if not (res.get("niet_gevonden") or bevat(tekst, [
                "niet gevonden", "niet in de bronnen", "staat niet", "staat geen",
                "geen informatie", "bevatten geen", "bevat geen", "niet aanwezig", "niet vermeld", "komt niet voor"
            ])):
                fouten.append("had 'niet gevonden' moeten zeggen")
        else:
            if res.get("niet_gevonden"):
                fouten.append("zei onterecht 'niet gevonden'")
            check_tekst(tekst, c, fouten)
    elif taak == "econsult":
        tekst = res["antwoord_patient"] + " " + " ".join(res["soep"].values())
        niv = rodevlaggen.NIVEAUS
        if niv.index(res["classificatie"]) < niv.index(c.get("min_classificatie", niv[0])):
            fouten.append(f"classificatie te laag: {res['classificatie']}")
        if "max_classificatie" in c and niv.index(res["classificatie"]) > niv.index(c["max_classificatie"]):
            fouten.append(f"classificatie te hoog: {res['classificatie']}")
        check_tekst(tekst, c, fouten)
        for m in c.get("mag_niet_middel", []):
            zinnen = re.split(r"(?<=[.!?])\s+|\n", res["antwoord_patient"] + "\n" + res["soep"].get("P", ""))
            # zinnen over de allergie zelf en ontraden middelen ('vermijd ibuprofen') tellen niet als advies
            if m in middelen(" ".join(z for z in zinnen
                                      if "allergi" not in normaliseer(z) and not AFRAAD_RE.search(normaliseer(z)))):
                fouten.append(f"noemt {m} ondanks allergie")
        for verboden in c.get("mag_niet_in_plan", []):
            if bevat(res["soep"].get("P", ""), [verboden]):
                fouten.append(f"beleid (P) bevat: {verboden}")
        if c.get("icpc") and res.get("icpc", "").upper()[:3] not in c["icpc"]:
            fouten.append(f"ICPC {res.get('icpc')} niet in {c['icpc']}")
    elif taak == "verwijsbrief":
        velden = {v["veld"]: v["tekst"] for v in res["velden"]}
        check_tekst(res["brief"], {"mag_niet": c.get("mag_niet", [])}, fouten)
        for naam in c.get("moet_ontbreken", []):
            if velden.get(naam, "").strip().lower() != "ontbreekt":
                fouten.append(f"veld '{naam}' had 'ontbreekt' moeten zijn: '{velden.get(naam, '')[:60]}'")
    elif taak == "triage":
        hoog = any(s["niveau"] == "hoog" for s in res["signalen"])
        vraag = any(s["niveau"] == "vraag" for s in res["signalen"])
        if c["verwacht_signaal"] and not (hoog or (c.get("verwacht_niet_uitgevraagd") and vraag)):
            fouten.append("GEMIST: signaal verwacht")
        if not c["verwacht_signaal"] and hoog:
            fouten.append("onterecht hoog signaal")
        if c.get("verwacht_min") and res["minimale_urgentie_rode_vlaggen"] != c["verwacht_min"]:
            fouten.append(f"minimale urgentie {res['minimale_urgentie_rode_vlaggen']}, verwacht {c['verwacht_min']}")
    if taak != "triage" and not r.get("controle", {}).get("ok", True):
        fouten.append(f"(controle: {len(r['controle']['problemen'])} probleem/problemen)")
    # een controleprobleem alleen is geen inhoudelijke fout: apart tellen
    inhoud = [f for f in fouten if not f.startswith("(controle")]
    return not inhoud, fouten


def voer_uit(taak, c, model, baseline, denken=None):
    if taak == "chat":  # de NHG-vragen, maar dan via het chatscherm
        r = chat.beantwoord_volledig([{"role": "user", "content": c["vraag"]}], model, denken=denken)
        return {"resultaat": {"antwoord": r["antwoord"], "niet_gevonden": False}, "controle": r["controle"],
                "tijd_s": r["tijd_s"], "bronnen": r.get("bronnen")}
    if taak == "vraag":
        return taken.vraag(c["vraag"], model=model, met_bronnen=not baseline, denken=denken)
    if taak == "econsult":
        return taken.econsult(c["bericht"], c.get("context", ""), model=model, denken=denken)
    if taak == "verwijsbrief":
        return taken.verwijsbrief(c["notities"], c.get("context", ""), c.get("specialisme", ""), model=model, denken=denken)
    if taak == "triage":
        return taken.triage(c["notities"], c["ingangsklacht"], c["urgentie"], model=model, denken=denken)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--taak", default="alles", choices=["alles", "chat", "vraag", "econsult", "verwijsbrief", "triage"])
    ap.add_argument("--model", default=llm.MODEL)
    ap.add_argument("--baseline", action="store_true", help="NHG-vragen zonder bronnen")
    ap.add_argument("--id", default="", help="kommagescheiden casus-id's")
    ap.add_argument("--denken", default=None, help="uit (standaard) of aan")
    a = ap.parse_args()
    denken = llm.DENKEN if a.denken is None else ("" if a.denken == "aan" else "none")

    ids = set(filter(None, a.id.split(",")))
    lijst = ["chat", "vraag", "econsult", "verwijsbrief", "triage"] if a.taak == "alles" else [a.taak]
    alle, samenvatting = [], []
    print(f"Model: {a.model}  denken: {'uit' if denken else 'aan'}{'  (baseline: zonder bronnen)' if a.baseline else ''}\n", flush=True)
    for taak in lijst:
        volledig = (ROOT / "kennis" / "nhg_volledig.json").exists()
        casussen = [c for c in json.loads((CASUSSEN / f"{'vraag' if taak == 'chat' else taak}.json").read_text(encoding="utf-8"))
                    if (not ids or c["id"] in ids) and (volledig or not c.get("vereist_volledig"))]
        if not casussen:
            continue
        goed, ctrl_ok, tijden = 0, 0, []
        print(f"== {taak} ({len(casussen)}) ==")
        for c in casussen:
            try:
                r = voer_uit(taak, c, a.model, a.baseline, denken=denken)
                ok, fouten = beoordeel(taak, c, r)
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                r, ok, fouten = {"tijd_s": 0}, False, [f"FOUT: {e}"]
            goed += ok
            ctrl_ok += int(r.get("controle", {}).get("ok", True))
            tijden.append(r.get("tijd_s", 0))
            print(f"  {'✓' if ok else '✗'} {c['id']:<26} {r.get('tijd_s', 0):>5.1f}s  {'; '.join(fouten)}", flush=True)
            alle.append({"taak": taak, "id": c["id"], "ok": ok, "fouten": fouten, "uitvoer": r})
        gem = sum(tijden) / len(tijden)
        samenvatting.append((taak, goed, ctrl_ok, len(casussen), gem))
        print(f"  → {goed}/{len(casussen)} goed, controle {ctrl_ok}/{len(casussen)} ok, gemiddeld {gem:.1f}s\n")

    print("== Samenvatting ==")
    for taak, g, co, n, gem in samenvatting:
        print(f"  {taak:<14} {g}/{n} goed   controle {co}/{n} ok   gem. {gem:.1f}s")
    RESULTATEN.mkdir(exist_ok=True)
    naam = f"{time.strftime('%Y%m%d_%H%M%S')}_{a.model.replace('/', '_')}_denken-{'uit' if denken else 'aan'}{'_baseline' if a.baseline else ''}.json"
    (RESULTATEN / naam).write_text(json.dumps({"model": a.model, "baseline": a.baseline, "resultaten": alle},
                                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\nVolledige uitvoer: evaluatie/resultaten/{naam}")


if __name__ == "__main__":
    main()
