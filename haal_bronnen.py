#!/usr/bin/env python3
"""Haal openbare bronnen op en zet ze om naar de bronnenindex.

  python3 haal_bronnen.py thuisarts               # patiëntinformatie (NHG), voor e-consulten
  python3 haal_bronnen.py richtlijnendatabase     # specialistische richtlijnen (FMS), selectie
  python3 haal_bronnen.py alles

Rustig ophalen: 1 seconde tussen verzoeken. Opgehaalde pagina's worden bewaard in bronnen/<bron>/,
zodat opnieuw draaien niets dubbel downloadt (verwijder de map om te verversen).
Resultaat: kennis/thuisarts.json en kennis/richtlijnendatabase.json.

Auteursrecht: Thuisarts.nl © NHG; Richtlijnendatabase © FMS/wetenschappelijke verenigingen.
Alleen voor lokaal gebruik in dit prototype; niet verspreiden.
"""

import argparse
import html
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UA = "harnas-prototype/0.1 (lokaal onderzoek)"
PAUZE = 1.0

THUISARTS_ONDERWERPEN = ["blaasontsteking", "oorpijn", "longontsteking", "hoesten", "diabetes-type-2", "keelpijn",
                         "hoge-bloeddruk", "cholesterol", "risico-op-ziekte-van-hart-en-bloedvaten-kleiner-maken",
                         "eczeem", "jicht", "hoofdpijn", "koorts-bij-kinderen"]

RICHTLIJNEN = ["informatie-uitwisseling_tussen_huisarts_en_specialist_hasp", "urineweginfecties_uwi_bij_volwassenen",
               "onderste_luchtweginfecties", "cardiovasculair_risicomanagement_cvrm", "atriumfibrilleren", "hoofdpijn",
               "acute_buikpijn_bij_volwassenen", "acute_diverticulitis", "constitutioneel_eczeem", "copd", "depressie",
               "delier_bij_volwassenen_en_ouderen", "polyfarmacie_bij_ouderen", "schildklierfunctiestoornissen",
               "chronische_nierschade_cns", "benigne_paroxysmale_positieduizeligheid_bppd",
               "herseninfarct_en_hersenbloeding", "melanoom", "otitis_externa", "sepsis"]

MAX_WOORDEN = 220


def haal(url, cache):
    """Pagina ophalen (of uit de cache). Geeft None bij 404."""
    if cache.exists():
        return cache.read_text(encoding="utf-8")
    time.sleep(PAUZE)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=30) as r:
            tekst = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        print(f"    {e.code} {url}")
        return None
    except (urllib.error.URLError, TimeoutError) as e:
        print(f"    fout bij {url}: {getattr(e, 'reason', e)}")
        return None
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(tekst, encoding="utf-8")
    return tekst


def schoon(fragment_html):
    t = re.sub(r"<(script|style|nav|footer|header|form|button|svg|figure)[^>]*>.*?</\1>", " ", fragment_html, flags=re.S)
    t = re.sub(r"</(p|li|h\d|div|tr|dd|dt)>|<br\s*/?>", "\n", t)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    t = re.sub(r"[ \t\xa0]+", " ", t)
    return "\n".join(r.strip() for r in t.split("\n") if r.strip())


def secties(main_html, niveau="h2"):
    """Splits op koppen van het gegeven niveau: lijst van (kop, tekst)."""
    delen = re.split(rf"<{niveau}[^>]*>(.*?)</{niveau}>", main_html, flags=re.S)
    res = []
    for i in range(1, len(delen), 2):
        kop = schoon(delen[i]).replace("\n", " ").strip()
        res.append((kop, schoon(delen[i + 1])))
    return res


def knip_tekst(tekst):
    """Lange tekst in stukken van ~MAX_WOORDEN woorden, op regelgrenzen."""
    stukken, buf = [], []
    for regel in tekst.split("\n"):
        if buf and len(" ".join(buf + [regel]).split()) > MAX_WOORDEN:
            stukken.append(" ".join(buf))
            buf = []
        buf.append(regel)
    if buf:
        stukken.append(" ".join(buf))
    return stukken


def slug(t):
    return re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")[:80]


def _unieke_id(basis_id, gezien_ids):
    cand = basis_id
    n = 2
    while cand in gezien_ids:
        cand = f"{basis_id}-{n}"
        n += 1
    gezien_ids.add(cand)
    return cand


# ---- Thuisarts.nl -----------------------------------------------------------------

def thuisarts():
    map_ = ROOT / "bronnen" / "thuisarts"
    fragmenten, gezien, gezien_ids = [], set(), set()
    for onderwerp in THUISARTS_ONDERWERPEN:
        hub = haal(f"https://www.thuisarts.nl/{onderwerp}", map_ / f"{onderwerp}.html")
        if not hub:
            continue
        main = re.search(r"<main.*?</main>", hub, re.S)
        paginas = sorted(set(re.findall(r'href="(/[a-z0-9\-]+/[a-z0-9\-]+)"', main.group(0) if main else hub)))
        print(f"  {onderwerp}: {len(paginas)} pagina's")
        for pad in paginas:
            if pad in gezien:
                continue
            gezien.add(pad)
            s = haal("https://www.thuisarts.nl" + pad, map_ / (pad.strip("/").replace("/", "__") + ".html"))
            if not s:
                continue
            m = re.search(r"<main.*?</main>", s, re.S)
            if not m:
                continue
            h1 = re.search(r"<h1[^>]*>(.*?)</h1>", m.group(0), re.S | re.I)
            titel = schoon(h1.group(1)) if h1 else pad
            datum = (re.findall(r'dateModified"?\s*:\s*"(\d{4}-\d{2}-\d{2})', s) or ["onbekend"])[0]
            for kop, tekst in secties(m.group(0)):
                if not tekst or kop.lower().startswith("video") or kop.lower() in ("over deze tekst", "keuzekaart in beeld"):
                    continue
                tekst = re.sub(r"Voorlezen\s*Print\s*E-mail\s*QR Code", "", tekst)
                for i, stuk in enumerate(knip_tekst(tekst), 1):
                    fragmenten.append({
                        "id": _unieke_id(f"ta-{slug(pad)}-{slug(kop)}-{i}", gezien_ids),
                        "soort": "patiëntinformatie",
                        "standaard": f"Thuisarts.nl: {titel}", "onderwerp": kop or "In het kort", "doelgroep": "patiënt",
                        "versie": datum, "url": "https://www.thuisarts.nl" + pad, "trefwoorden": [onderwerp.replace("-", " ")],
                        "tekst": stuk})
    return fragmenten


# ---- Richtlijnendatabase.nl ---------------------------------------------------------

def richtlijnendatabase():
    map_ = ROOT / "bronnen" / "richtlijnendatabase"
    fragmenten, gezien_ids = [], set()
    for rl in RICHTLIJNEN:
        start = haal(f"https://richtlijnendatabase.nl/richtlijn/{rl}", map_ / rl / "_start.html")
        if not start:
            continue
        start = html.unescape(start)
        naam = re.sub(r"^richtlijn\s*", "", _titel(start, rl), flags=re.I).strip()
        if naam.lower() in ("", "samenvatting", "startpagina"):
            naam = rl.replace("_", " ").capitalize()
        modules = sorted(set(re.findall(rf'"(/richtlijn/{re.escape(rl)}/[^"#?]+\.html)"', start)))
        print(f"  {rl}: {len(modules)} modules")
        for pad in modules:
            s = haal("https://richtlijnendatabase.nl" + pad, map_ / rl / (pad.split("/", 3)[-1].replace("/", "__")))
            if not s:
                continue
            s = html.unescape(s)
            titel = _titel(s, pad)
            vlak = re.sub(r"\s+", " ", schoon(s))
            datum = (re.findall(r"(?:Laatst beoordeeld|Laatst geautoriseerd|Beoordeeld op geldigheid)\s*:?\s*"
                                r"(\d{1,2}-\d{1,2}-\d{4}|\d{1,2} \w+ \d{4})", vlak) or ["onbekend"])[0]
            for kop, tekst in secties(s, "h2"):
                if kop not in ("Uitgangsvraag", "Aanbeveling", "Overwegingen") or not tekst:
                    continue
                for i, stuk in enumerate(knip_tekst(tekst), 1):
                    fragmenten.append({
                        "id": _unieke_id(f"rd-{slug(rl)}-{slug(titel)}-{slug(kop)}-{i}", gezien_ids),
                        "soort": "specialistische richtlijn (2e lijn)",
                        "standaard": f"Richtlijn {naam}", "onderwerp": f"{titel} > {kop}", "doelgroep": "-",
                        "versie": datum, "url": "https://richtlijnendatabase.nl" + pad, "trefwoorden": [],
                        "tekst": stuk})
    return fragmenten


def _titel(pagina, standaard):
    """Paginatitel uit <title> ('Module - Richtlijn - Richtlijnendatabase'); de h1's bevatten ook de cookiemelding."""
    t = re.findall(r"<title>(.*?)</title>", pagina, re.S)
    if not t:
        return standaard
    delen = [d.strip() for d in re.sub(r"\s+", " ", t[0]).split(" - ")]
    return delen[1] if delen[0].lower().startswith("startpagina") and len(delen) > 1 else delen[0]


def schrijf(naam, fragmenten, toelichting):
    pad = ROOT / "kennis" / f"{naam}.json"
    pad.write_text(json.dumps({"_toelichting": toelichting, "fragmenten": fragmenten}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    woorden = sum(len(f["tekst"].split()) for f in fragmenten)
    print(f"→ {len(fragmenten)} fragmenten, {woorden} woorden → {pad.relative_to(ROOT)}\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("bron", choices=["thuisarts", "richtlijnendatabase", "alles"])
    a = ap.parse_args()
    if a.bron in ("thuisarts", "alles"):
        print("Thuisarts.nl")
        schrijf("thuisarts", thuisarts(), "Thuisarts.nl (© NHG), patiëntinformatie. Alleen lokaal gebruik.")
    if a.bron in ("richtlijnendatabase", "alles"):
        print("Richtlijnendatabase.nl")
        schrijf("richtlijnendatabase", richtlijnendatabase(),
                "Richtlijnendatabase.nl (© FMS e.a.), selectie; Uitgangsvraag, Aanbeveling en Overwegingen. Alleen lokaal gebruik.")


if __name__ == "__main__":
    main()
