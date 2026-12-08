#!/usr/bin/env python3
"""Importeer NHG-Standaarden die je zelf hebt opgeslagen (HTML of PDF) naar de bronnenindex.

1. Open een standaard op richtlijnen.nhg.org in je browser.
2. Sla op: Archief > Bewaar als… > "Webpagina, alleen HTML" (of Afdrukken > Bewaar als PDF).
3. Zet de bestanden in de map  bronnen/nhg/
4. python3 importeer_nhg.py

Resultaat: kennis/nhg_volledig.json (opgeknipt per sectie, met standaard, sectiepad en versie).
De harnas gebruikt dit bestand automatisch zodra het bestaat (in plaats van de samenvattingen).
"""

import argparse
import json
import re
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MAP = ROOT / "bronnen" / "nhg"
UIT = ROOT / "kennis" / "nhg_volledig.json"
UIT_AANVULLEND = ROOT / "kennis" / "nhg_aanvullend.json"
UIT_FK = ROOT / "kennis" / "fk_index.json"
UIT_FK_TEKST = ROOT / "kennis" / "fk.json"

MAX_WOORDEN = 220       # doelgrootte van een prozafragment (HTML/PDF)
JSON_MAX_WOORDEN = 300  # ruimere bundeling voor omvangrijke JSON-bundels (NHG + FK)
MIN_WOORDEN = 8         # kleinere stukken (binnen dezelfde sectie) worden samengevoegd
OVERLAP_WOORDEN = 35    # overlap binnen dezelfde sectie bij opknippen
MAX_TABEL_WOORDEN = 350 # tabellen tot deze grootte blijven één geheel

KOPPEN = {"h1", "h2", "h3", "h4", "h5"}
BLOKKEN = {"p", "li", "dd", "dt", "caption", "figcaption"}
NEGEER = {"script", "style", "nav", "header", "footer", "noscript", "svg", "button", "form"}


class NHGHtml(HTMLParser):
    """Zet HTML om naar een lijst (niveau, kop), ('tabel', dict) en (None, tekst)-regels."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.regels, self._buf, self._negeer_stack = [], [], []
        self.titel = ""
        self._in_title = False
        self._tabel = None
        self._in_thead = False
        self._rij = None
        self._rij_alleen_th = True
        self._cel_buf = None

    def handle_starttag(self, tag, attrs):
        if tag in NEGEER:
            self._negeer_stack.append(tag)
            return
        if self._negeer_stack:
            return
        if tag == "title":
            self._in_title = True
        elif tag == "table":
            self._flush()
            self._tabel = []
        elif self._tabel is not None:
            if tag == "thead":
                self._in_thead = True
            elif tag == "tr":
                self._rij = []
                self._rij_alleen_th = True
            elif tag in ("th", "td"):
                if self._rij is None:
                    self._rij = []
                if tag == "td":
                    self._rij_alleen_th = False
                self._cel_buf = []
            elif tag in ("br", "p", "li") and self._cel_buf is not None:
                self._cel_buf.append(" ")
        elif tag in KOPPEN | BLOKKEN | {"br", "div", "section"}:
            self._flush()

    def handle_startendtag(self, tag, attrs):
        if self._negeer_stack:
            return
        if self._cel_buf is not None and tag == "br":
            self._cel_buf.append(" ")
        elif self._tabel is None and tag in KOPPEN | BLOKKEN | {"br", "div", "section"}:
            self._flush()

    def handle_endtag(self, tag):
        if tag in NEGEER and tag in self._negeer_stack:
            idx = len(self._negeer_stack) - 1 - self._negeer_stack[::-1].index(tag)
            del self._negeer_stack[idx:]
            return
        if self._negeer_stack:
            return
        if tag == "title":
            self._in_title = False
        elif self._tabel is not None:
            if tag in ("th", "td") and self._cel_buf is not None:
                cel = re.sub(r"\s+", " ", "".join(self._cel_buf)).strip()
                self._rij.append(cel)
                self._cel_buf = None
            elif tag == "tr":
                self._sluit_rij()
            elif tag == "thead":
                self._in_thead = False
            elif tag == "table":
                self._sluit_tabel()
        elif tag in KOPPEN:
            self._flush(kop=int(tag[1]))
        elif tag in BLOKKEN | {"div", "section"}:
            self._flush()

    def _sluit_rij(self):
        if self._rij is not None and any(self._rij):
            self._tabel.append((self._in_thead or self._rij_alleen_th, self._rij))
        self._rij = None

    def _sluit_tabel(self):
        self._sluit_rij()
        if self._tabel:
            heeft_kop = self._tabel[0][0] and len(self._tabel) > 1
            kop = self._tabel[0][1] if heeft_kop else None
            rijen = [r for _, r in (self._tabel[1:] if heeft_kop else self._tabel)]
            if rijen or kop:
                self.regels.append(("tabel", {"kop": kop, "rijen": rijen}))
        self._tabel = None
        self._in_thead = False

    def handle_data(self, data):
        if self._in_title:
            self.titel += data
        elif not self._negeer_stack:
            if self._cel_buf is not None:
                self._cel_buf.append(data)
            elif self._tabel is None:
                self._buf.append(data)

    def _flush(self, kop=None):
        if self._tabel is not None:
            self._sluit_tabel()
        tekst = re.sub(r"\s+", " ", "".join(self._buf)).strip()
        self._buf = []
        if tekst:
            self.regels.append((kop, tekst))


def lees_html(pad):
    p = NHGHtml()
    p.feed(pad.read_text(encoding="utf-8", errors="replace"))
    p._flush()
    return p.titel.strip(), p.regels


def lees_pdf(pad):
    try:
        tekst = subprocess.run(["pdftotext", "-layout", str(pad), "-"], capture_output=True, text=True, check=True).stdout
    except FileNotFoundError as e:
        raise RuntimeError("pdftotext niet gevonden (installeer poppler, bv. brew install poppler)") from e
    regels = []
    for alinea in re.split(r"\n\s*\n", tekst):
        a = re.sub(r"\s+", " ", alinea).strip()
        if not a:
            continue
        # korte regel zonder eindpunt die met een hoofdletter begint: waarschijnlijk een kop
        is_kop = len(a.split()) <= 8 and not a.endswith((".", ":", ";")) and a[:1].isupper()
        regels.append((3 if is_kop else None, a))
    return "", regels


def standaardnaam(titel, regels, pad):
    for kandidaat in [titel] + [t for k, t in regels if k == 1 and isinstance(t, str)]:
        m = re.search(r"(NHG-Standaard|NHG-richtlijn|NHG-Behandelrichtlijn)\s+[^|–\-]+", kandidaat or "")
        if m:
            return m.group(0).strip()
    naam = pad.stem.replace("_", " ").replace("-", " ").strip()
    return f"NHG-Standaard {naam[:1].upper()}{naam[1:]}"


def versie(regels):
    tekst = " ".join(t for _, t in regels[:300] if isinstance(t, str))
    m = re.search(r"(?:Versie|Herzien|Herziening|Gepubliceerd|Laatste wijziging|Bijgewerkt)[^0-9]{0,30}?"
                  r"((?:\d{1,2} )?(?:januari|februari|maart|april|mei|juni|juli|augustus|september|oktober|"
                  r"november|december) \d{4}|\d{1,2}[-/]\d{1,2}[-/]\d{4}|\d{4})", tekst, flags=re.I)
    return m.group(1) if m else "onbekend"


def _kies_overlap(regels_buf):
    zinnen = [z for b in regels_buf for z in re.split(r"(?<=[.!?])\s+", b) if z.strip()]
    res, totaal = [], 0
    for z in reversed(zinnen):
        w = len(z.split())
        if res and totaal + w > OVERLAP_WOORDEN:
            break
        res.append(z)
        totaal += w
    return [" ".join(reversed(res))] if res else []


def _doelgroep(sectiepad, tekst):
    bron = (sectiepad + " " + tekst[:250]).lower()
    groepen = []
    if re.search(r"\b(?:zuigeling|zuigelingen|pasgeboren)\b", bron):
        groepen.append("zuigelingen")
    if re.search(r"\b(?:kind|kinderen|peuter)\b", bron):
        groepen.append("kinderen")
    if re.search(r"(?<!niet )(?<!niet-)\bzwanger", bron):
        groepen.append("zwangeren")
    if re.search(r"\b(?:nierfunctie\w*|nierschade|egfr|creatinineklaring)\b", bron):
        groepen.append("nierfunctiestoornis")
    if re.search(r"\b(?:oudere|ouderen)\b", bron):
        groepen.append("ouderen")
    if re.search(r"\bvolwassen", bron):
        groepen.append("volwassenen")
    return ", ".join(groepen) or "-"


def knip(standaard, regels, bron, versie_tekst, soort="NHG-Standaard", url=None, extra_trefwoorden=(),
         max_woorden=MAX_WOORDEN, voeg_kleine_samen=False):
    """Knip per sectie met behoud van sectiecontext, tabellen (incl. tabelkoppen) en overlap binnen secties."""
    fragmenten, pad, buf = [], {}, []
    overlap, inleiding, sectie_heeft_frags = [], "", False

    def sectiepad():
        return " > ".join(pad[n] for n in sorted(pad))

    def voeg_toe(sec, regels_tekst):
        nonlocal sectie_heeft_frags
        body = "\n".join(regels_tekst).strip()
        if not body:
            return
        fragmenten.append({"sectie": sec, "tekst": f"[Sectie: {sec}]\n{body}"})
        sectie_heeft_frags = True

    def bewaar(is_sectie_einde=False):
        nonlocal overlap, inleiding, sectie_heeft_frags
        if not buf:
            if is_sectie_einde:
                overlap, inleiding, sectie_heeft_frags = [], "", False
            return
        buf_woorden = len(" ".join(buf).split())
        if buf_woorden < MIN_WOORDEN and sectie_heeft_frags and fragmenten:
            fragmenten[-1]["tekst"] += "\n" + "\n".join(buf)
        else:
            sec = sectiepad() or "Algemeen"
            delen = list(overlap) + list(buf)
            if overlap and inleiding and not delen[0].startswith(inleiding):
                delen = [inleiding] + delen
            voeg_toe(sec, delen)
        if is_sectie_einde:
            overlap, inleiding, sectie_heeft_frags = [], "", False
        else:
            overlap = _kies_overlap(buf)
        buf.clear()

    for soort_regel, inhoud in regels:
        if isinstance(soort_regel, int):
            bewaar(is_sectie_einde=True)
            pad = {n: t for n, t in pad.items() if n < soort_regel}
            pad[soort_regel] = inhoud[:120]
            continue

        if soort_regel == "tabel":
            kop_regel = " | ".join(c for c in (inhoud.get("kop") or []) if c)
            rij_regels = [" | ".join(c for c in r if c) for r in inhoud.get("rijen", []) if any(r)]
            alle_tabel = ([kop_regel] if kop_regel else []) + rij_regels
            if not alle_tabel:
                continue
            tabel_w = len(" ".join(alle_tabel).split())
            buf_w = len(" ".join(buf).split())
            sec = sectiepad() or "Algemeen"
            if buf and buf_w <= 40 and buf_w + tabel_w <= MAX_TABEL_WOORDEN:
                voeg_toe(sec, list(buf) + alle_tabel)
                buf.clear()
                overlap = []
            else:
                bewaar(is_sectie_einde=False)
                overlap = []
                prefix = [inleiding] if inleiding else []
                if tabel_w <= MAX_TABEL_WOORDEN:
                    voeg_toe(sec, prefix + alle_tabel)
                else:
                    kop_blok = prefix + ([kop_regel] if kop_regel else [])
                    kop_w = len(" ".join(kop_blok).split())
                    cur, cur_w = [], kop_w
                    for rr in rij_regels:
                        rw = len(rr.split())
                        if cur and cur_w + rw > MAX_TABEL_WOORDEN:
                            voeg_toe(sec, kop_blok + cur)
                            cur, cur_w = [], kop_w
                        cur.append(rr)
                        cur_w += rw
                    if cur:
                        voeg_toe(sec, kop_blok + cur)
            continue

        tekst = inhoud
        if len(" ".join(overlap + buf + [tekst]).split()) > max_woorden and buf:
            bewaar(is_sectie_einde=False)
        buf.append(tekst)
        if tekst.endswith(":") and len(tekst.split()) <= 25:
            inleiding = tekst
    bewaar(is_sectie_einde=True)

    if voeg_kleine_samen and len(fragmenten) > 1:
        samengevoegd = []
        huidige_prefix = None
        for f in fragmenten:
            prefix = " > ".join(f["sectie"].split(" > ")[:2])
            if (samengevoegd and prefix == huidige_prefix
                    and len((samengevoegd[-1]["tekst"] + "\n" + f["tekst"]).split()) <= max_woorden):
                samengevoegd[-1]["tekst"] += "\n" + f["tekst"]
                samengevoegd[-1]["sectie"] = prefix
            else:
                samengevoegd.append(dict(f))
                huidige_prefix = prefix
        fragmenten = samengevoegd

    slug = re.sub(r"[^a-z0-9]+", "-", standaard.lower()).strip("-")
    tref = [t for t in extra_trefwoorden if t]
    bron_tekst = bron if "(" in bron else f"{bron} (opgeslagen van richtlijnen.nhg.org)"
    frags = []
    for i, f in enumerate(fragmenten, 1):
        item = {"id": f"{slug}-{i:03d}", "soort": soort, "standaard": standaard, "onderwerp": f["sectie"],
                "doelgroep": _doelgroep(f["sectie"], f["tekst"]), "versie": versie_tekst,
                "bron": bron_tekst, "trefwoorden": list(tref), "tekst": f["tekst"]}
        if url:
            item["url"] = url
        frags.append(item)
    return frags


HOOFDKOPPEN = ("kernboodschappen", "inleiding", "achtergronden", "medicamenteuze behandeling",
               "niet-medicamenteuze behandeling", "controles", "consultatie en verwijzing",
               "verwijzing", "voorlichting", "samenvatting", "belangrijkste wijzigingen", "werkwijze")
META_KOPPEN = ("knr nummer", "versie", "gepubliceerd:", "laatste aanpassing:", "nhg-werkgroep:",
               "auteur(s):", "gedeeltelijke herziening")


def hoofdtekst(tekst):
    """Kap af vóór 'Detail nr. 1' of 'Referenties/Literatuur' zodat de zoekindex alleen klinische hoofdtekst bevat."""
    m_det = re.search(r"(?m)^Detail nr\. 1\b", tekst)
    m_ref = re.search(r"(?m)^(?:Referenties|Literatuur|Literatuurlijst)\s*$", tekst)
    eind = min([p for p in (m_det.start() if m_det else None, m_ref.start() if m_ref else None) if p is not None],
               default=len(tekst))
    return tekst[:eind].strip()


def _splits_lange_alinea(alinea, max_woorden=MAX_WOORDEN):
    if len(alinea.split()) <= MAX_TABEL_WOORDEN:
        return [alinea]
    m_tab = re.match(r"^(Tabel\s+[A-Za-z0-9.]+(?:\s*:[^.!?\n]{1,90})?)", alinea)
    titel = m_tab.group(1).strip() if m_tab else ""
    stukken_raw = re.split(r"(?<=[.!?])\s+|(?=[123]e keus:)", alinea)
    res, buf, w = [], [], 0
    for s in stukken_raw:
        s = s.strip()
        if not s:
            continue
        sw = len(s.split())
        if buf and w + sw > max_woorden:
            res.append(" ".join(buf))
            buf = [titel] if (titel and not s.startswith(titel)) else []
            w = len(titel.split()) if buf else 0
        buf.append(s)
        w += sw
    if buf:
        res.append(" ".join(buf))
    return res or [alinea]


def _parse_blokken(tekst, skip_meta=False, max_woorden=MAX_WOORDEN):
    regels = []
    in_kop_meta = skip_meta
    skip_next = False
    in_tabel = False
    for alinea in re.split(r"\n\s*\n", tekst):
        a = re.sub(r"\s+", " ", alinea).strip()
        if not a:
            continue
        al = a.lower()
        if in_kop_meta:
            if skip_next:
                skip_next = False
                continue
            if al in ("nhg-standaard", "nhg-behandelrichtlijn") or any(al.startswith(k) for k in META_KOPPEN):
                if al in ("knr nummer", "versie"):
                    skip_next = True
                continue
            if len(a.split()) <= 2 and re.fullmatch(r"[A-Z]?\d+(?:\.\d+)?", a):
                continue
            if re.match(r"^(?:[A-Z][A-Za-zÀ-ÿ'’\-]+ [A-Z]{1,3},\s*){2,}", a):
                continue
            if al.startswith(("richtlijnen ", "kernboodschappen", "inleiding", "samenvatting", "achtergronden")) or len(a.split()) > 3:
                in_kop_meta = False
            else:
                continue
        heeft_newline = "\n" in alinea.strip()
        if re.match(r"^Tabel\s+[A-Za-z]?\d+", a):
            in_tabel = True
        elif in_tabel:
            echte_kop = (not heeft_newline and len(a.split()) <= 10 and not a.endswith((".", ":", ";"))
                         and (al in HOOFDKOPPEN or al.startswith("richtlijnen ") or al == "kernboodschappen"))
            doorlopend_proza = (not heeft_newline and len(a.split()) >= 18 and a.endswith("."))
            if echte_kop or doorlopend_proza:
                in_tabel = False
        if in_tabel:
            inhoud = (" | ".join(re.sub(r"\s+", " ", r).strip() for r in alinea.splitlines() if r.strip())
                      if heeft_newline else a)
            for deel in _splits_lange_alinea(inhoud, max_woorden=max_woorden):
                regels.append((None, deel))
            continue
        is_kop = (not heeft_newline and len(a.split()) <= 10 and not a.endswith((".", ":", ";"))
                  and a[:1].isupper() and not a.startswith("Tabel "))
        if is_kop:
            niv = 2 if (al in HOOFDKOPPEN or al.startswith("richtlijnen ")) else 3
            regels.append((niv, a))
        else:
            for deel in _splits_lange_alinea(a, max_woorden=max_woorden):
                regels.append((None, deel))
    return regels


def regels_uit_tekst(tekst, max_woorden=MAX_WOORDEN):
    """Zet genormaliseerde NHG-printtekst om naar (niveau, kop)/(None, alinea)-regels."""
    m_kern = re.search(r"(?m)^Kernboodschappen\s*$", tekst)
    if m_kern and m_kern.start() > 500:
        voor = _parse_blokken(tekst[:m_kern.start()], skip_meta=True, max_woorden=max_woorden)
        na = _parse_blokken(tekst[m_kern.start():], skip_meta=False, max_woorden=max_woorden)
        return ([(1, "Samenvattingskaart")] + voor if voor else []) + [(1, "Hoofdtekst")] + na
    return _parse_blokken(tekst, skip_meta=True, max_woorden=max_woorden)


def importeer_json_bundel(json_pad, met_multidisciplinair=False):
    pad = Path(json_pad)
    d = json.loads(pad.read_text(encoding="utf-8"))
    richtlijnen = d.get("richtlijnen", [])
    if not richtlijnen:
        raise ValueError(f"geen 'richtlijnen' gevonden in {pad}")

    alle = []
    for r in richtlijnen:
        titel = r["title"]
        standaard = f"{r['type']} {titel}" if not titel.startswith(r["type"]) else titel
        datum = r.get("laatste_aanpassing") or r.get("gepubliceerd") or "onbekend"
        v = f"{r['versie']} ({datum})" if r.get("versie") else datum
        tekst = hoofdtekst(r.get("text", ""))
        regels = regels_uit_tekst(tekst, max_woorden=JSON_MAX_WOORDEN)
        tref = [titel.lower()] + ([r["knr"].lower()] if r.get("knr") else [])
        frags = knip(standaard, regels, f"{pad.name} (richtlijnen.nhg.org)", v,
                     soort="NHG-Standaard", url=r.get("url"), extra_trefwoorden=tref,
                     max_woorden=JSON_MAX_WOORDEN, voeg_kleine_samen=True)
        alle += frags

    UIT.write_text(json.dumps({
        "_toelichting": f"Volledige NHG-Standaarden en NHG-Behandelrichtlijnen uit {pad.name} "
                        f"({len(richtlijnen)} richtlijnen). Alleen voor lokaal gebruik; niet delen (auteursrecht NHG).",
        "fragmenten": alle,
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    woorden = sum(len(f["tekst"].split()) for f in alle)
    print(f"✓ {len(richtlijnen)} NHG-richtlijnen → {len(alle)} fragmenten ({woorden:,} woorden) → {UIT.relative_to(ROOT)}")

    toegestaan = {"LESA", "LTA", "NHG-Standpunt"} | ({"Multidisciplinaire richtlijn"} if met_multidisciplinair else set())
    aanv_frags, aanv_n = [], 0
    for a in d.get("aanvullende_documenten", []):
        if a.get("status") != "actief" or a.get("type") not in toegestaan:
            continue
        ruw = (a.get("tekst") or "").strip()
        if not ruw:
            continue
        aanv_n += 1
        standaard = f"{a['type']}: {a['title']}"
        tekst = hoofdtekst(ruw)
        regels = regels_uit_tekst(tekst, max_woorden=JSON_MAX_WOORDEN)
        frags = knip(standaard, regels, f"{pad.name} (richtlijnen.nhg.org)", a.get("laatst_gewijzigd") or "onbekend",
                     soort="NHG-aanvullend", url=a.get("url"), extra_trefwoorden=[a["title"].lower()],
                     max_woorden=JSON_MAX_WOORDEN, voeg_kleine_samen=True)
        aanv_frags += frags
    if aanv_frags:
        UIT_AANVULLEND.write_text(json.dumps({
            "_toelichting": f"Actieve LESA, LTA en NHG-Standpunten uit {pad.name} ({aanv_n} documenten). "
                            "Alleen lokaal gebruik (auteursrecht NHG).",
            "fragmenten": aanv_frags,
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        aanv_w = sum(len(f["tekst"].split()) for f in aanv_frags)
        print(f"✓ {aanv_n} aanvullende NHG-documenten → {len(aanv_frags)} fragmenten ({aanv_w:,} woorden) → {UIT_AANVULLEND.relative_to(ROOT)}")


def schoon_fk(tekst, doc_type):
    """Strip FK-UI-blokken, kostenlijsten, referenties en 'Zie ook'-lijsten uit een FK-tekst."""
    t = (tekst or "").replace("\u200b", "")
    if doc_type == "geneesmiddelgroep":
        m = re.search(r"(?m)^Geneesmiddelgroep\s*$", t)
        if m:
            t = t[m.end():]
    eind = len(t)
    for pat in (
        r"(?m)^Geneesmiddelen\s*\n+[^\n]+\n+Toon kosten\b",
        r"(?m)^Kosten\s*$",
        r"(?m)^Bronnen\s*$",
        r"(?m)^Zie ook\s*$",
        r"(?m)^Vergelijken\s*$",
        r"\?\?\?naar\.zoeken\?\?\?",
    ):
        m = re.search(pat, t)
        if m and m.start() < eind:
            eind = m.start()
    t = t[:eind]
    t = re.sub(r"(?m)^(?:Indicatie|Geneesmiddelgroep|Kosten laden…)\s*$", "", t)
    return t.strip()


def _preparaat_zoeknaam(titel):
    s = re.sub(r"\u200b", "", titel or "").strip()
    s = re.split(r"\s*\(|\s+(?:oraal|parenteraal|cutaan|rectaal|oculair|nasaal|auriculair|inhalatie|vaginaal|oromucosaal)\b",
                 s, maxsplit=1)[0].strip()
    return s


def importeer_fk_index(fk_pad):
    pad = Path(fk_pad)
    d = json.loads(pad.read_text(encoding="utf-8"))
    fk = d.get("farmacotherapeutisch_kompas")
    if not fk or ("documenten" not in fk and "items" not in fk):
        raise ValueError(f"geen 'farmacotherapeutisch_kompas.documenten' of 'items' gevonden in {pad}")

    versie_fk = d.get("gemaakt_op") or d.get("opgehaald_op") or "onbekend"
    docs = fk.get("documenten", [])
    if docs:
        fk_frags, fk_n = [], 0
        for doc in docs:
            dt = doc.get("type")
            if dt not in ("indicatie", "geneesmiddelgroep"):
                continue
            s = schoon_fk(doc.get("tekst", ""), dt)
            if "geen groepsinformatie beschikbaar" in s.lower() or len(s.split()) < 30:
                continue
            fk_n += 1
            titel = (doc.get("titel") or "").strip()
            regels = regels_uit_tekst(s, max_woorden=JSON_MAX_WOORDEN)
            frags = knip(f"FK ({dt}): {titel}", regels,
                         f"{pad.name} (farmacotherapeutischkompas.nl)", versie_fk,
                         soort="Farmacotherapeutisch Kompas", url=doc.get("url"),
                         extra_trefwoorden=[titel.lower()],
                         max_woorden=JSON_MAX_WOORDEN, voeg_kleine_samen=True)
            fk_frags += frags
        UIT_FK_TEKST.write_text(json.dumps({
            "_toelichting": f"Farmacotherapeutisch Kompas uit {pad.name} ({fk_n} documenten). Alleen voor lokaal gebruik.",
            "fragmenten": fk_frags,
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        fk_w = sum(len(f["tekst"].split()) for f in fk_frags)
        print(f"✓ FK-teksten: {fk_n} documenten → {len(fk_frags)} fragmenten ({fk_w:,} woorden) → {UIT_FK_TEKST.relative_to(ROOT)}")

    items, gezien_urls = [], set()
    for bron_item in (docs or fk.get("items", [])):
        u = bron_item.get("url")
        if u and u in gezien_urls:
            continue
        if u:
            gezien_urls.add(u)
        items.append({
            "type": bron_item.get("type", ""),
            "titel": (bron_item.get("titel") or "").replace("\u200b", "").strip(),
            "url": u,
        })
    for p in fk.get("geneesmiddel_index", []):
        u = p.get("url")
        if u and u in gezien_urls:
            continue
        if u:
            gezien_urls.add(u)
        titel = (p.get("titel") or "").replace("\u200b", "").strip()
        items.append({
            "type": "preparaat",
            "titel": titel,
            "zoeknaam": _preparaat_zoeknaam(titel),
            "url": u,
        })

    koppelingen = d.get("koppelingen_met_nhg") or fk.get("mogelijke_koppelingen_met_nhg") or []
    uit = {
        "_toelichting": "Indexlaag Farmacotherapeutisch Kompas (titels, preparaten, URLs en NHG-koppelingen).",
        "bron": fk.get("bron_url") or "https://www.farmacotherapeutischkompas.nl",
        "opgehaald_op": versie_fk,
        "items": items,
        "koppelingen": koppelingen,
    }
    UIT_FK.write_text(json.dumps(uit, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"✓ FK-index: {len(uit['items'])} items, {len(uit['koppelingen'])} NHG-koppelingen → {UIT_FK.relative_to(ROOT)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--map", default=str(MAP))
    ap.add_argument("--json", help="Importeer een NHG-JSON-bundel (bv. nhg-richtlijnen-*.json)")
    ap.add_argument("--fk", help="Importeer een Farmacotherapeutisch Kompas index-JSON")
    ap.add_argument("--met-multidisciplinair", action="store_true",
                    help="Neem ook grote multidisciplinaire richtlijnen mee in nhg_aanvullend.json")
    a = ap.parse_args()
    if a.json or a.fk:
        if a.json:
            importeer_json_bundel(a.json, met_multidisciplinair=a.met_multidisciplinair)
        if a.fk:
            importeer_fk_index(a.fk)
        return
    map_ = Path(a.map)
    bestanden = sorted(p for p in map_.glob("*") if p.suffix.lower() in (".html", ".htm", ".pdf"))
    if not bestanden:
        sys.exit(f"Geen HTML- of PDF-bestanden gevonden in {map_}. Zie de uitleg bovenin dit script.")
    alle = []
    for pad in bestanden:
        titel, regels = lees_pdf(pad) if pad.suffix.lower() == ".pdf" else lees_html(pad)
        if any(isinstance(t, str) and ("anubis" in t.lower() or "not a bot" in t.lower()) for _, t in regels[:20]):
            print(f"  ✗ {pad.name}: dit is de botcontrole-pagina, niet de standaard. Open de pagina eerst volledig.")
            continue
        naam = standaardnaam(titel, regels, pad)
        frags = knip(naam, regels, pad.name, versie(regels))
        woorden = sum(len(f["tekst"].split()) for f in frags)
        print(f"  ✓ {pad.name}: {naam} · versie {frags[0]['versie'] if frags else '?'} · {len(frags)} fragmenten · {woorden} woorden")
        alle += frags
    if not alle:
        sys.exit(f"Geen bruikbare NHG-fragmenten geïmporteerd; {UIT.relative_to(ROOT)} is niet overschreven.")
    UIT.write_text(json.dumps({"_toelichting": "Volledige NHG-tekst, door de gebruiker opgeslagen van richtlijnen.nhg.org. "
                               "Alleen voor lokaal gebruik; niet delen (auteursrecht NHG).", "fragmenten": alle},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n{len(alle)} fragmenten → {UIT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
