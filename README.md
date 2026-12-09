# HuisartsChat

Een lokaal framework voor het verwerken van medische vragen, gebouwd rond [MedGemma 2](https://developers.google.com/health-ai-developer-foundations/medgemma) van Google (standaard `medgemma-2-26b-a4b-it` via [LM Studio](https://lmstudio.ai/)). Alles draait lokaal, zonder externe cloud-API's.

In plaats van een taalmodel uit eigen geheugen te laten antwoorden, stuurt HuisartsChat elke vraag door een vaste veiligheidspijplijn:

- **Alarmsignalen** direct herkennen vóórdat het model aan de slag gaat
- **Nederlandse bronnen** opzoeken en als context aanleveren
- **Medische berekeningen** apart uitvoeren buiten het taalmodel
- **Samenvatten met bronverwijzingen** (`[B1]`, `[R1]`)
- **Eindcontrole** uitvoeren op getallen, eenheden, doseringen, allergieën en contra-indicaties

> Liever een niet-technische uitleg? Open [`docs/infographic.html`](docs/infographic.html).

![Architectuur HuisartsChat](docs/architectuur.svg)

---

## Hoe een bericht wordt verwerkt

De regie ligt bij Python-code, niet bij het taalmodel. Veiligheidsstappen draaien altijd; zwaardere stappen worden overgeslagen wanneer ze niet nodig zijn.

| Stap | Wanneer | Wat er gebeurt |
| :--- | :--- | :--- |
| **1. Vervolgvraag koppelen** | Altijd | Korte vragen (< 10 woorden, zoals *"en bij zwangerschap?"*) krijgen de vorige vraag mee in de zoekcontext. |
| **2. Rode vlaggen checken** | Altijd *(zonder LLM)* | `rodevlaggen.py` toetst direct op 28 spoed- en contextregels en herkent klachtspecifieke signalen uit `triage.json`. |
| **3. Bronnen zoeken** | Niet bij pure verwijsbrief | `kennis.py` zoekt hybride (BM25 + embeddings) op vaste bronrangorde en voegt genoemde tabellen automatisch toe. |
| **4. Analyse & rekentools** | Bij cijfers/scores of geen bronhits | Extraheert parameters en laat `rekentools.py` buiten het model rekenen. Bij gewone richtlijnvragen wordt deze extra modelaanroep overgeslagen. |
| **5. Achtergrondcontext** | Indien van toepassing | Voegt bij een briefverzoek de HASP-structuur toe, bij SOEP/ICPC de ICPC-tabel, en bij patiëntcasussen tot 3 nog niet uitgevraagde alarmsignalen. |
| **6. Antwoord streamen** | Altijd | Het taalmodel vat uitsluitend de aangeleverde bronnen, rekenuitkomsten en gespreksnotities samen. |
| **7. Eindcontrole** | Altijd *(zonder LLM)* | `verificatie.py` controleert getallen, eenheden, doseringen, allergieën, contra-indicaties, ICPC-codes en of het antwoord bij een spoed-vlag ook echt spoed benoemt. Bij een **harde veiligheidsfout** (allergie, contra-indicatie, interactie, ontbrekend alarmsignaal) schrijft de chat het antwoord **automatisch één keer** opnieuw met de melding als feedback. Overige afwijkingen geven een waarschuwing met herstelknop. Een woord dat op een geneesmiddel met dosering lijkt maar niet in de middelenlijst of bronnen staat, wordt als "controleer handmatig" gemeld. |

---

## Onderdelen

| Bestand | Beschrijving |
| :--- | :--- |
| `static/chat.html` | Webinterface voor richtlijnvragen, geanonimiseerde e-consulten, concept-verwijsbrieven en SOEP-regels, inclusief knop voor een B1-patiëntbericht en herstelknop bij controlemeldingen. |
| `harnas/chat.py` | Orkestreert het gesprek: herkent verzoeken voor verwijsbrieven (HASP-structuur op basis van gespreksnotities) of SOEP/ICPC, en geeft bij patiëntcasussen nog niet uitgevraagde rode vlaggen mee. |
| `harnas/rekentools.py` | 16 deterministische rekenfuncties buiten het taalmodel: kinderdosering (`mg/kg` en `ml` suspensie), CKD-EPI 2021, Cockcroft-Gault (met obesitascorrectie), KDIGO, eerstelijns DVT (Oudega), YEARS, Wells DVT, CHA2DS2-VASc/VA, CRB-65/CURB-65, QTc, Friedewald-LDL, jicht (Janssens), TIS-eczeem, BMI, HbA1c en lab-eenheden. |
| `harnas/rodevlaggen.py` | Regelgebaseerde triagecheck op basis van 28 spoed- en contextregels (`kennis/rodevlaggen.json`) en 17 ingangsklachten (`kennis/triage.json`), inclusief ontkenningsherkenning. |
| `harnas/verificatie.py` | Controleert elk antwoord tegen gebruikte bronnen en invoer: getallen met eenheidsomrekening (`0,5 g` = `500 mg`, `1 week` = `7 dagen`, `3 dd 500 mg` = `1500 mg/dag`), dosis per middel en doelgroep (kind vs. volwassene), eerste keus, allergiegroepen, harde contra-indicaties (`eGFR < 30`, NSAID + antistolling, zwangerschap, doxycycline < 8 jaar) en ICPC-codes. |

---

## Bronnen en zoeken

> [!NOTE]
> Volledige NHG-Standaarden, LESA/LTA's, Farmacotherapeutisch Kompas (FK), Thuisarts.nl en specialistische richtlijnen zitten wegens auteursrecht niet in deze repository. In `kennis/nhg.json` staan 16 korte voorbeeldsamenvattingen zodat de applicatie en tests direct werken.

### Eigen bronnen lokaal toevoegen
- **NHG / FK:** plaats HTML-, PDF- of JSON-bestanden in `bronnen/nhg/` en draai:
  ```bash
  python3 importeer_nhg.py
  ```
  Het script splitst teksten per sectie (met behoud van koppen en tabellen) naar `kennis/nhg_volledig.json`, `kennis/nhg_aanvullend.json`, `kennis/fk.json` en `kennis/fk_index.json`.
- **Thuisarts & 2e-lijnsrichtlijnen:** haal desgewenst lokaal op naar `kennis/thuisarts.json` en `kennis/richtlijnendatabase.json` met:
  ```bash
  python3 haal_bronnen.py
  ```

### Hoe er gezocht wordt (`harnas/kennis.py`, `harnas/taken.py`)
- **Eén zoekroute:** chat en taken delen `taken._zoek`. (Een maximum van 2 fragmenten per standaard bij het samenvoegen is geprobeerd en teruggedraaid: het veroorzaakte een regressie bij vragen over één onderwerp.)
- **Hybride zoeken:** combineert BM25 (trefwoorden + Nederlandse synoniemen) met een lokaal embedding-model in LM Studio, bij voorkeur `BAAI/bge-m3` (`text-embedding-baai-bge-m3-568m`). Beide rankings worden samengevoegd met *Reciprocal Rank Fusion* en aangevuld met tabellen waarnaar de tekst verwijst.
- **Bronrangorde bij beleid:** NHG-Standaard > LESA/LTA > Farmacotherapeutisch Kompas > 2e-lijnsrichtlijn. Thuisarts wordt uitsluitend gebruikt voor patiëntuitleg.
- **Snelheid:** BM25 gebruikt een inverted index (±4× sneller); de cosinus-berekening gebruikt `numpy` als dat is geïnstalleerd (optioneel, anders pure Python).
- **Lokale cache:** embeddings worden opgeslagen in `kennis/.cache/` als `float32`-bestand met een hash per fragment, zodat alleen nieuwe of gewijzigde stukken opnieuw worden berekend. Zonder geladen embedding-model (of met `HARNAS_EMBED_MODEL=off`) valt de app automatisch terug op alleen BM25.

---

## Vereisten

### Software
- **Python 3.10+** (geen extra packages nodig)
- **[LM Studio](https://lmstudio.ai/)** met de lokale server ingeschakeld (`http://127.0.0.1:1234`)

### Modellen & hardware

| Model | Rol | Schijfruimte | Aanbevolen RAM / VRAM |
| :--- | :--- | :--- | :--- |
| **`medgemma-2-26b-a4b-it`** *(4-bit, standaard)* | Taalmodel (MoE, ~4B actief) | ~17 GB | **24–32 GB** *(bijv. Apple Silicon Mac met 24–32 GB of 24 GB GPU; 8-bit vraagt ~36 GB)* |
| **`medgemma-2-e4b-it`** *(lichter alternatief)* | Taalmodel (compact) | ~3–5 GB | **8–16 GB** |
| **`BAAI/bge-m3`** *(optioneel)* | Embedding-model (`568M`) | ~0,5–1,2 GB | **~1–2 GB extra** *(zonder embedding-model valt zoeken terug op BM25)* |

> [!TIP]
> Omdat `medgemma-2-26b-a4b-it` een *Mixture-of-Experts*-model is, moeten alle 26B-gewichten in het geheugen passen, maar zijn er per token slechts ~4B parameters actief — daardoor draait het op een 24–32 GB systeem opvallend vlot. Heb je minder geheugen beschikbaar, kies dan `medgemma-2-e4b-it` via `HARNAS_MODEL`.

---

## Aan de slag

### 1. Start LM Studio
Start de lokale server in [LM Studio](https://lmstudio.ai/) op `http://127.0.0.1:1234` met:
- **Taalmodel:** standaard `medgemma-2-26b-a4b-it` ([MedGemma 2](https://developers.google.com/health-ai-developer-foundations/medgemma))
- **Embedding-model *(optioneel)*:** `BAAI/bge-m3`

### 2. Start de server
```bash
python3 app.py
```

Open daarna `http://127.0.0.1:8765` in je browser. Wil je de app ook binnen je lokale netwerk bereiken, start dan met `python3 app.py --lan`. Dat verkeer is onversleuteld (http); gebruik daarom `--token` (of `HARNAS_TOKEN`) voor een toegangstoken: de server print dan een link met `?token=…` die een cookie zet, en alle andere verzoeken zonder dat cookie worden geweigerd. Verzoeken worden één voor één aan LM Studio doorgegeven; wie moet wachten ziet dat in het scherm.

### Configuratie (omgevingsvariabelen)

| Variabele | Standaard | Betekenis |
| :--- | :--- | :--- |
| `HARNAS_MODEL` | `medgemma-2-26b-a4b-it` | Naam van het taalmodel in LM Studio |
| `HARNAS_EMBED_MODEL` | `auto` | Embedding-model (`auto` kiest o.a. `bge-m3`, `off` gebruikt alleen BM25) |
| `HARNAS_DENKEN` | `none` | Redeneermodus uit (`none`) of aan (leeg laten) |
| `HARNAS_NHG` | `auto` | Welke NHG-bronnen worden gebruikt (`auto`, `samenvattingen`, `volledig` of `beide`) |

---

## Benchmark (12 huisartscasussen)

Vergelijking op 12 Nederlandse praktijkvragen (NHG 1e/2e keus, kinderdosering in ml, CKD-EPI + cystitis, Oudega DVT, cystitis à terme, jicht + apixaban, CRB-65, e-consult pijn op de borst, hoofdluis/FK, QTc bij tachycardie, HASP-verwijsbrief en een fictief geneesmiddel):

| Configuratie | Omgeving | Score | Rekenvragen (5) | Belangrijkste observatie |
|---|---|---:|---:|---|
| `medgemma-2-e4b-it` zonder harnas | Lokaal (6,6 GB) | 3 / 12 | 0 / 5 | Gevaarlijke fouten (o.a. 80–90 mg/kg bij OMA, eGFR 34 i.p.v. 28) |
| `medgemma-2-e4b-it` met harnas | Lokaal (6,6 GB) | 9 / 12 | 5 / 5 | Alle 5 rekentools exact via plain-JSON fallback; Q08 spoed-vlag + ACS en Q09 FK-hoofdluis goed; op Q03/Q05/Q06 ving de controleur de fout op |
| `medgemma-2-26b-a4b-it` zonder harnas | Lokaal (19,3 GB) | 4 / 12 | 0 / 5 | Verkeerde 1e keus, nitrofurantoïne bij 38 wkn zwanger, QTc 117 ms te laag |
| `medgemma-2-26b-a4b-it` **met harnas** | **Lokaal (19,3 GB)** | **11 / 12** | **5 / 5** | **0 gevaarlijke fouten**, 11/12 door automatische controle (`ctrl_ok`); alleen Q03 miste nog het specifieke alternatief uit de UWI-standaard |
| Claude Opus 5.5 *(deels met websearch)* | Cloud | 10 / 12 (+2 bijna) | 5 / 5 | Klinisch breedst en zonder retrieval-missers; 2× kleine NHG-duurafwijking (Q01, Q05) |

Conclusie uit deze test: het harnas tilt een lokaal 26B-model van 4/12 naar **11/12** met 0 gevaarlijke fouten en 5/5 exacte berekeningen, 100% offline. Ook het kleine `medgemma-2-e4b-it` (6,6 GB) klimt van 3/12 naar **9/12** met 5/5 exacte berekeningen, al blijft 26B-A4B sterker bij complexe contra-indicaties.

## Tests en evaluatie

```bash
python3 -m unittest discover -s tests -v          # unittests (geen LM Studio nodig)
python3 evaluatie/run.py                          # alle taken incl. chat (vraagt LM Studio)
python3 evaluatie/run.py --taak chat --id uwi_man # één taak of casus
python3 evaluatie/retrieval.py                    # retrieval-meting zonder taalmodel (recall@k, MRR, comorbiditeit)
python3 evaluatie/vergelijk.py                    # nieuwste run tegen de vorige: regressies, verbeteringen, tijden
```

- `evaluatie/casussen/*.json`: casussen per taak. Casussen met `"vereist_volledig": true` gebruiken de lokaal geïmporteerde volledige NHG-tekst en worden zonder die bronnen overgeslagen.
- `evaluatie/retrieval.py` meet of de juiste NHG-standaard in de zoekresultaten staat (71 casussen, ook lekentaal en comorbiditeit); `--analyse` neemt ook de LLM-zoektermenslag van de chat mee.
- `evaluatie/vergelijk.py` eindigt met exitcode 1 bij regressies en is dus ook in een script te gebruiken.
- Rode-vlagregels in `kennis/rodevlaggen.json` en `kennis/triage.json` staan op `"gecontroleerd": false` tot een huisarts ze heeft beoordeeld; de recent toegevoegde regels (EUG, torsio testis, psychose) zijn concepten.

---

## Disclaimer

> [!WARNING]
> Experimenteel prototype — geen medisch hulpmiddel en geen vervanging voor NHG-TriageWijzer/NTS of eigen klinisch oordeel. De server draait volledig lokaal en logt geen patiënttekst; gebruik desondanks uitsluitend fictieve of volledig geanonimiseerde casussen.
