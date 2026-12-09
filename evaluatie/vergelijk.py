#!/usr/bin/env python3
"""Vergelijk twee evaluatieruns en laat regressies zien.

  python3 evaluatie/vergelijk.py                      # nieuwste run tegen de vorige met dezelfde taken en hetzelfde model
  python3 evaluatie/vergelijk.py oud.json nieuw.json  # twee bestanden (namen in evaluatie/resultaten/ of paden)
  python3 evaluatie/vergelijk.py oud1.json oud2.json --met nieuw1.json nieuw2.json   # runs per taak samenvoegen

Eindigt met exitcode 1 als er regressies zijn (een casus die eerst goed was en nu niet meer),
zodat je het ook in een script kunt gebruiken.
"""

import json
import sys
from pathlib import Path

RESULTATEN = Path(__file__).resolve().parent / "resultaten"


def _pad(naam):
    p = Path(naam)
    return p if p.exists() else RESULTATEN / naam


def laad(namen):
    uit = {}
    meta = []
    for n in namen:
        d = json.loads(_pad(n).read_text(encoding="utf-8"))
        meta.append((d.get("model"), d.get("baseline")))
        for r in d["resultaten"]:
            uit[(r["taak"], r["id"])] = r
    return uit, meta


def _taken_van(pad):
    d = json.loads(pad.read_text(encoding="utf-8"))
    return d.get("model"), d.get("baseline"), frozenset(r["taak"] for r in d["resultaten"])


def automatisch():
    runs = sorted(RESULTATEN.glob("*.json"))
    if len(runs) < 2:
        sys.exit("te weinig runs in evaluatie/resultaten/ om te vergelijken")
    nieuw = runs[-1]
    kenmerk = _taken_van(nieuw)
    for oud in reversed(runs[:-1]):
        if _taken_van(oud) == kenmerk:
            return [oud.name], [nieuw.name]
    sys.exit(f"geen eerdere run met dezelfde taken en hetzelfde model als {nieuw.name}")


def _ctrl_ok(r):
    return r["uitvoer"].get("controle", {}).get("ok", True)


def _tijd(r):
    return r["uitvoer"].get("tijd_s", 0) or 0


def main(argv):
    if not argv:
        oud_namen, nieuw_namen = automatisch()
    elif "--met" in argv:
        i = argv.index("--met")
        oud_namen, nieuw_namen = argv[:i], argv[i + 1:]
    elif len(argv) == 2:
        oud_namen, nieuw_namen = [argv[0]], [argv[1]]
    else:
        sys.exit(__doc__)
    oud, meta_oud = laad(oud_namen)
    nieuw, meta_nieuw = laad(nieuw_namen)
    print(f"oud:   {', '.join(oud_namen)}  (model {meta_oud[0][0]})")
    print(f"nieuw: {', '.join(nieuw_namen)}  (model {meta_nieuw[0][0]})\n")

    gemeenschappelijk = sorted(set(oud) & set(nieuw))
    alleen_nieuw = sorted(set(nieuw) - set(oud))
    regressies, verbeterd = [], []
    for sleutel in gemeenschappelijk:
        o, n = oud[sleutel], nieuw[sleutel]
        if o["ok"] and not n["ok"]:
            regressies.append((sleutel, n))
        elif not o["ok"] and n["ok"]:
            verbeterd.append((sleutel, n))
        elif o["ok"] and n["ok"] and _ctrl_ok(o) and not _ctrl_ok(n):
            regressies.append((sleutel, {**n, "fouten": ["(controle werd rood)"] + n["fouten"]}))

    taken = sorted({t for t, _ in gemeenschappelijk})
    print(f"{'taak':<14}{'oud':>8}{'nieuw':>8}{'ctrl oud':>10}{'ctrl nieuw':>12}{'tijd oud':>10}{'tijd nieuw':>12}")
    for t in taken:
        ks = [k for k in gemeenschappelijk if k[0] == t]
        n = len(ks)
        print(f"{t:<14}{sum(oud[k]['ok'] for k in ks):>5}/{n:<2}{sum(nieuw[k]['ok'] for k in ks):>5}/{n:<2}"
              f"{sum(_ctrl_ok(oud[k]) for k in ks):>7}/{n:<2}{sum(_ctrl_ok(nieuw[k]) for k in ks):>9}/{n:<2}"
              f"{sum(_tijd(oud[k]) for k in ks) / n:>9.1f}s{sum(_tijd(nieuw[k]) for k in ks) / n:>11.1f}s")
    if verbeterd:
        print("\nVerbeterd:")
        for (t, i), _ in verbeterd:
            print(f"  ✓ {t}/{i}")
    if regressies:
        print("\nREGRESSIES:")
        for (t, i), r in regressies:
            print(f"  ✗ {t}/{i}: {'; '.join(r['fouten'])}")
    if alleen_nieuw:
        print(f"\nNieuwe casussen (niet vergelijkbaar): {', '.join(f'{t}/{i}' for t, i in alleen_nieuw)}")
        nieuw_ok = sum(nieuw[k]["ok"] for k in alleen_nieuw)
        print(f"  daarvan goed: {nieuw_ok}/{len(alleen_nieuw)}")
    if not regressies:
        print("\nGeen regressies.")
    return 1 if regressies else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
