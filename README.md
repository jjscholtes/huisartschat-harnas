# HuisartsChat

Lokaal Python-harnas rond een taalmodel in [LM Studio](https://lmstudio.ai/) (standaard `medgemma-2-26b-a4b-it`), gebouwd met alleen de Python-standaardbibliotheek.

Het model antwoordt niet uit eigen geheugen maar werkt via een vaste pijplijn: alarmsignalen checken, Nederlandse bronnen opzoeken, berekeningen uitvoeren met aparte functies, samenvatten met bronverwijzingen (`[B1]`, `[R1]`) en achteraf controleren op getallen, eenheden, doseringen, allergieën en contra-indicaties.

![Architectuur HuisartsChat](docs/architectuur.svg)

Voor een niet-technische uitleg: zie [`docs/infographic.html`](docs/infographic.html).

## Stappen per bericht

De regie ligt bij Python-code en niet bij het taalmodel. Veiligheidsstappen draaien altijd; zwaardere stappen worden overgeslagen als ze niet nodig zijn:

1. **Vervolgvraag koppelen** *(altijd)* — bij een korte vraag (< 10 woorden, zoals *"en bij zwangerschap?"*) gaat de vorige vraag mee in de zoekcontext.
2. **Rode vlaggen checken** *(altijd, zonder LLM)* — `rodevlaggen.py` controleert direct op 28 spoed- en contextregels en herkent klachtspecifieke signalen uit `triage.json`.
3. **Bronnen zoeken** *(overgeslagen bij een pure verwijsbrief)* — `kennis.py` zoekt hybride (BM25 + embeddings) op vaste bronrangorde en vult genoemde tabellen aan.
4. **Analyse en rekentools** *(alleen bij cijfers/scores of als stap 3 niets opleverde)* — extraheert parameters en laat `rekentools.py` buiten het model rekenen; bij gewone richtlijnvragen wordt deze extra modelaanroep overgeslagen.
5. **Achtergrondcontext toevoegen** *(alleen wanneer van toepassing)* — geeft bij een briefverzoek de HASP-structuur mee, bij SOEP/ICPC de ICPC-tabel, en bij patiëntcasussen tot 3 nog niet uitgevraagde alarmsignalen.
6. **Antwoord streamen** *(altijd)* — het taalmodel vat uitsluitend de aangeleverde bronnen, rekenuitkomsten en gespreksnotities samen.
7. **Eindcontrole** *(altijd, zonder LLM)* — `verificatie.py` controleert getallen, eenheden, doseringen, allergieën, contra-indicaties en ICPC-codes; bij een afwijking verschijnt een waarschuwing met herstelknop.

## Wat zit erin

- `static/chat.html` — chatscherm voor richtlijnvragen, geanonimiseerde e-consulten, concept-verwijsbrieven en SOEP-regels, met een knop voor een B1-patiëntbericht en een herstelknop bij controlemeldingen.
- `harnas/chat.py` — herkent op de achtergrond wanneer iemand om een verwijsbrief (HASP-structuur, alleen uit gespreksnotities) of SOEP/ICPC vraagt, en geeft bij patiëntcasussen nog niet uitgevraagde rode vlaggen mee.
- `harnas/rekentools.py` — 16 losse rekenfuncties buiten het taalmodel: kinderdosering (`mg/kg` en `ml` suspensie), CKD-EPI 2021, Cockcroft-Gault (met obesitascorrectie), KDIGO, eerstelijns DVT (Oudega), YEARS, Wells DVT, CHA2DS2-VASc/VA, CRB-65/CURB-65, QTc, Friedewald-LDL, jicht (Janssens), TIS-eczeem, BMI, HbA1c en lab-eenheden.
- `harnas/rodevlaggen.py` — regelgebaseerde check op basis van 28 spoed- en contextregels (`kennis/rodevlaggen.json`) en 17 ingangsklachten (`kennis/triage.json`), inclusief ontkenningsherkenning.
- `harnas/verificatie.py` — controleert elk antwoord tegen de gebruikte bronnen en invoer: getallen met eenheidsomrekening (`0,5 g` = `500 mg`, `1 week` = `7 dagen`, `3 dd 500 mg` = `1500 mg/dag`), dosis-per-middel en doelgroep (kind vs. volwassene), eerste keus, allergiegroepen, harde contra-indicaties (`eGFR < 30`, NSAID + antistolling, zwangerschap, doxycycline < 8 jaar) en ICPC-codes.

## Bronnen en embeddings

Volledige NHG-Standaarden, LESA/LTA's, Farmacotherapeutisch Kompas (FK), Thuisarts.nl en specialistische richtlijnen zitten wegens auteursrecht niet in deze repo. In `kennis/nhg.json` staan 16 korte voorbeeldsamenvattingen zodat de code en tests direct werken.

Eigen bronnen lokaal toevoegen:
- Zet HTML-, PDF- of JSON-bestanden in `bronnen/nhg/` en draai `python3 importeer_nhg.py`. Het script splitst de tekst op per sectie (met behoud van sectiekoppen en tabellen) naar `kennis/nhg_volledig.json`, `kennis/nhg_aanvullend.json`, `kennis/fk.json` en `kennis/fk_index.json`.
- Met `python3 haal_bronnen.py` kun je desgewenst lokaal Thuisarts-pagina's en 2e-lijnsrichtlijnen ophalen naar `kennis/thuisarts.json` en `kennis/richtlijnendatabase.json`.

Zoeken (`harnas/kennis.py`):
- Elke zoekvraag combineert BM25 (trefwoorden + Nederlandse synoniemen) met een lokaal embedding-model in LM Studio, bij voorkeur `BAAI/bge-m3` (`text-embedding-baai-bge-m3-568m`). Beide rankings worden samengevoegd met Reciprocal Rank Fusion, aangevuld met tabellen waarnaar in de tekst wordt verwezen.
- Rangorde bij beleid: NHG-Standaard > LESA/LTA > Farmacotherapeutisch Kompas > 2e-lijnsrichtlijn. Thuisarts wordt alleen gebruikt voor patiëntuitleg.
- De embeddings worden lokaal gecached in `kennis/.cache/` als `float32`-bestand met een hash per fragment. Bij wijzigingen worden alleen nieuwe of aangepaste fragmenten opnieuw berekend. Zonder geladen embedding-model (of met `HARNAS_EMBED_MODEL=off`) gebruikt de app alleen BM25.

## Starten

1. Start LM Studio op `http://127.0.0.1:1234` met een taalmodel (standaard `medgemma-2-26b-a4b-it`) en eventueel `BAAI/bge-m3` als embedding-model.
2. Start de server:

```bash
python3 app.py
```

Open `http://127.0.0.1:8765`. Met `python3 app.py --lan` is de pagina ook bereikbaar binnen je eigen lokale netwerk.

Handige omgevingsvariabelen:
- `HARNAS_MODEL` — taalmodel in LM Studio (standaard `medgemma-2-26b-a4b-it`)
- `HARNAS_EMBED_MODEL` — `auto` (standaard, kiest o.a. `bge-m3`) of `off` (alleen BM25)
- `HARNAS_DENKEN` — `none` (uit, standaard) of leeg (aan)
- `HARNAS_NHG` — `auto`, `samenvattingen`, `volledig` of `beide`

## Tests

```bash
python3 -m unittest discover -s tests -v
python3 evaluatie/run.py
```

## Disclaimer

Experimenteel prototype, geen medisch hulpmiddel en geen vervanging voor NHG-TriageWijzer/NTS of eigen klinisch oordeel. De server draait lokaal en logt geen patiënttekst; gebruik toch alleen fictieve of volledig geanonimiseerde casussen.
