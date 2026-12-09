#!/usr/bin/env python3
"""Retrieval-meting zonder taalmodel: staat de juiste bron in de zoekresultaten?

  python3 evaluatie/retrieval.py                  # alle casussen, productie-zoekroute (zoals de chat)
  python3 evaluatie/retrieval.py --id scabies,co_uwi_cni
  python3 evaluatie/retrieval.py --analyse        # ook de tweede zoekslag van de chat (LLM-zoektermen; vraagt LM Studio)
  python3 evaluatie/retrieval.py --json uit.json  # ook als JSON opslaan (voor vergelijk-runs)

Per casus is `verwacht` een lijst standaarden waarvan er minstens één in de top moet staan, of `verwacht_alle`
(alle genoemde standaarden moeten erin zitten, bv. cystitis + chronische nierschade). Een standaard telt als gevonden
als de naam (zonder hoofdletters/accenten) in de bronnaam van een fragment voorkomt.
Maatstaven: recall@1, recall@3, recall@k (alle hits) en MRR.
"""

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harnas import kennis, rodevlaggen, taken  # noqa: E402

CASUSSEN = ROOT / "evaluatie" / "casussen" / "retrieval.json"


def _past(standaard, gezocht):
    return any(kennis.basis(g) in kennis.basis(standaard) for g in gezocht)


def meet(casus, met_analyse=False):
    vlaggen = rodevlaggen.zoek(casus["vraag"])
    t = time.time()
    hits = taken._zoek(casus["vraag"], "chat", vlaggen=vlaggen)
    if met_analyse and taken.REKEN_HINT.search(casus["vraag"]):
        # zoals chat.beantwoord: bij cijfers de analyse-aanroep, die extra zoektermen levert
        termen = taken.analyse(casus["vraag"], None, hits[:3]).get("zoektermen") or []
        if termen:
            hits = taken._merge_hits(hits, taken._zoek(casus["vraag"] + " " + " ".join(termen), "chat", vlaggen=vlaggen))
    tijd = time.time() - t
    namen = [f.get("standaard", "") for f, _, _ in hits]
    if "verwacht_alle" in casus:
        ontbreekt = [g for g in casus["verwacht_alle"] if not _past_ergens(namen, [g])]
        return {"ok": not ontbreekt, "rang": None, "ontbreekt": ontbreekt, "namen": namen, "tijd_s": tijd}
    rang = next((i for i, n in enumerate(namen, 1) if _past(n, casus["verwacht"])), None)
    return {"ok": rang is not None, "rang": rang, "ontbreekt": [] if rang else casus["verwacht"],
            "namen": namen, "tijd_s": tijd}


def _past_ergens(namen, gezocht):
    return any(_past(n, gezocht) for n in namen)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", default="")
    ap.add_argument("--json", default="")
    ap.add_argument("--analyse", action="store_true", help="ook de LLM-zoektermen-slag meenemen (zoals in de chat)")
    a = ap.parse_args()
    ids = set(filter(None, a.id.split(",")))
    casussen = [c for c in json.loads(CASUSSEN.read_text(encoding="utf-8")) if not ids or c["id"] in ids]
    kennis.bronnen()
    res, rr = [], []
    n1 = n3 = nk = 0
    enkel = [c for c in casussen if "verwacht" in c]
    for c in casussen:
        m = meet(c, a.analyse)
        res.append({"id": c["id"], **m})
        if "verwacht" in c:
            n1 += m["rang"] == 1
            n3 += bool(m["rang"] and m["rang"] <= 3)
            nk += m["rang"] is not None
            rr.append(1 / m["rang"] if m["rang"] else 0.0)
        print(f"  {'✓' if m['ok'] else '✗'} {c['id']:<18} rang {m['rang'] or '-':<3} {m['tijd_s'] * 1000:>5.0f} ms  "
              f"{'ontbreekt: ' + ', '.join(m['ontbreekt']) if m['ontbreekt'] else ''}"
              f"{'  [top: ' + '; '.join(dict.fromkeys(n.replace('NHG-Standaard ', '')[:28] for n in m['namen'][:3])) + ']' if not m['ok'] else ''}")
    alle_ok = sum(r["ok"] for r in res)
    print(f"\n== Retrieval: {alle_ok}/{len(res)} casussen goed ==")
    if enkel:
        print(f"  recall@1 {n1}/{len(enkel)} ({100 * n1 / len(enkel):.0f}%)   recall@3 {n3}/{len(enkel)} ({100 * n3 / len(enkel):.0f}%)   "
              f"recall@k {nk}/{len(enkel)} ({100 * nk / len(enkel):.0f}%)   MRR {sum(rr) / len(rr):.3f}")
    comb = [r for r, c in zip(res, casussen) if "verwacht_alle" in c]
    if comb:
        print(f"  comorbiditeit (beide standaarden aanwezig): {sum(r['ok'] for r in comb)}/{len(comb)}")
    if a.json:
        Path(a.json).write_text(json.dumps({"retrieval": res}, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
