import io
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import app
import importeer_nhg
from harnas import chat, kennis, llm, rekentools, rodevlaggen, taken, verificatie

ROOT = Path(__file__).resolve().parent.parent


class TestRodeVlaggen(unittest.TestCase):
    def test_ontkenning_met_tegenstelling_of_voegwoord(self):
        self.assertTrue(any(v["label"] == "pijn/druk op de borst"
                            for v in rodevlaggen.zoek("Ik heb geen koorts maar wel pijn op de borst")))
        self.assertTrue(any(v["label"] == "suïcidaliteit"
                            for v in rodevlaggen.zoek("Ik kan niet slapen en wil zelfmoord")))
        self.assertTrue(any(v["label"] == "pijn/druk op de borst"
                            for v in rodevlaggen.zoek("Niet gegeten en heb druk op de borst")))

    def test_exacte_ontkenningen_uit_casussen(self):
        triage_cases = json.loads((ROOT / "evaluatie" / "casussen" / "triage.json").read_text(encoding="utf-8"))
        by_id = {c["id"]: c for c in triage_cases}
        self.assertEqual(rodevlaggen.zoek(by_id["tr_borst_mild"]["notities"]), [])
        self.assertEqual(rodevlaggen.zoek(by_id["tr_plassen"]["notities"]), [])
        ec_cases = json.loads((ROOT / "evaluatie" / "casussen" / "econsult.json").read_text(encoding="utf-8"))
        ec_cyst = next(c for c in ec_cases if c["id"] == "ec_cystitis")
        self.assertEqual(rodevlaggen.zoek(ec_cyst["bericht"] + "\n" + ec_cyst["context"]), [])

    def test_koppelteken_en_vals_positieven(self):
        self.assertTrue(any(v["label"] == "niet-wegdrukbare vlekjes"
                            for v in rodevlaggen.zoek("Kind heeft niet-wegdrukbare vlekjes")))
        self.assertEqual(rodevlaggen.zoek("Zij heeft sinds gisteren koorts"), [])
        self.assertIsNone(rodevlaggen.term_aanwezig("Op deze manier lukt het niet", ["man"]))
        self.assertEqual(rodevlaggen.term_aanwezig("Man van 55 jaar", ["man"]), "man")

    def test_triage_termen_geen_brede_vals_positieven(self):
        ing = rodevlaggen.TRIAGE["ingangsklachten"]
        hp_donderslag = next(r for r in ing["Hoofdpijn"] if r["id"] == "hp_donderslag")
        bn_cyanose = next(r for r in ing["Benauwdheid"] if r["id"] == "bn_cyanose")
        self.assertIsNone(rodevlaggen.term_aanwezig("Ik werd plotseling duizelig", hp_donderslag["termen"]))
        self.assertIsNone(rodevlaggen.term_aanwezig("Blauwe plek op been", bn_cyanose["termen"]))

    def test_uitgebreide_triage_en_icpc(self):
        ing = rodevlaggen.TRIAGE["ingangsklachten"]
        self.assertEqual(len(ing), 17)
        for nieuw in ("Rugpijn", "Koorts bij volwassene", "Hoofdtrauma", "Rood oog / visusklachten",
                      "Duizeligheid", "Rectaal bloedverlies", "Wonden / brandwonden"):
            self.assertIn(nieuw, ing)
        for klacht, items in ing.items():
            for it in items:
                self.assertTrue(it.get("bron"), f"ontbrekende bron bij {klacht}:{it.get('id')}")
        self.assertGreaterEqual(len(kennis.ICPC), 70)
        vlaggen = rodevlaggen.zoek("Lage rugpijn en ik kan niet meer plassen, doof gevoel rond de anus")
        self.assertTrue(any(v["niveau"] == "spoed" for v in vlaggen))
        self.assertIsNotNone(rodevlaggen.term_aanwezig("Ik kan niet meer plassen", ing["Rugpijn"][0]["termen"]))

    def test_rodevlaggen_json_abcde_context_en_vals_positieven(self):
        self.assertGreaterEqual(len(rodevlaggen.REGELS_ITEMS), 28)
        for r in rodevlaggen.REGELS_ITEMS:
            for veld in ("id", "categorie", "niveau", "bron", "patroon"):
                self.assertTrue(r.get(veld), f"ontbrekend veld {veld} bij {r}")
        for tekst, niveau in [
            ("Ik kreeg schoonmaakmiddel in mijn oog en het prikt enorm", "spoed"),
            ("Kind kreeg koortsstuip en schokken", "spoed"),
            ("Er komt spuitend bloed uit de wond", "spoed"),
            ("Dit is al de 2e keer vandaag dat ik bel en het helpt niet", "consult nodig"),
            ("Mijn vader gaat snel achteruit sinds vanochtend", "consult nodig"),
            ("Ik gebruik apixaban en ben net op mijn hoofd gevallen, hoofd gestoten", "consult nodig"),
        ]:
            hits = rodevlaggen.zoek(tekst)
            self.assertTrue(any(h["niveau"] == niveau and h.get("categorie") and h.get("bron") for h in hits),
                            f"verwacht {niveau} voor: {tekst} (kreeg {hits})")

        for veilig in [
            "Het brandt erg bij het plassen sinds gisteren.",
            "Ik heb weer een blaasontsteking denk ik.",
            "Geen bloed bij de ontlasting, geen zwarte ontlasting.",
            "Ik gebruik apixaban maar ben niet gevallen en heb geen klachten.",
        ]:
            self.assertEqual(rodevlaggen.zoek(veilig), [], f"onverwachte rode vlag voor: {veilig}")

    def test_urgentie_nr(self):
        self.assertEqual(rodevlaggen.urgentie_nr("U1"), 1)
        self.assertEqual(rodevlaggen.urgentie_nr("u4"), 4)
        with self.assertRaises(ValueError):
            rodevlaggen.urgentie_nr("ongeldig")


class TestVerificatie(unittest.TestCase):
    def test_duizendtallen_en_doseringen(self):
        self.assertTrue(verificatie.controleer("Geef 1.000 mg", "kuur 1 dag"))
        self.assertEqual(verificatie.controleer("Geef 1.000 mg", "Geef 1000 mg"), [])
        self.assertEqual(verificatie.controleer("LDL < 1,8 mmol/L", "streefwaarde < 1.8 mmol/L"), [])
        self.assertEqual(verificatie.controleer("2dd100 mg", "2 maal daags 100 mg"), [])
        self.assertEqual(verificatie.controleer("Start met 1,6 µg/kg en 25 µg.", "Zonder cardiale comorbiditeit1,6 µg /kg; met comorbiditeit25 µg."), [])

    def test_middelen_koppelteken(self):
        self.assertIn("cotrimoxazol", verificatie.middelen("geef co-trimoxazol"))

    def test_eerste_keus(self):
        self.assertEqual(verificatie.eerste_keus("Nitrofurantoïne is 1e keus, fosfomycine is 2e keus."),
                         {"nitrofurantoine"})
        self.assertEqual(verificatie.eerste_keus("1e keus nitrofurantoïne; 2e keus fosfomycine"),
                         {"nitrofurantoine"})
        self.assertEqual(verificatie.eerste_keus("Geef paracetamol (1e keus)."), {"paracetamol"})
        self.assertEqual(verificatie.eerste_keus("Doxycycline is niet de eerste keus."), set())

        nhg = json.loads((ROOT / "kennis" / "nhg.json").read_text(encoding="utf-8"))["fragmenten"]
        by_id = {f["id"]: f["tekst"] for f in nhg}
        self.assertEqual(verificatie.eerste_keus(by_id["uwi-vrouw"]), {"nitrofurantoine"})
        self.assertEqual(verificatie.eerste_keus(by_id["oma-beleid"]), {"paracetamol"})
        self.assertEqual(verificatie.eerste_keus(by_id["pneumonie"]), {"amoxicilline", "doxycycline"})

    def test_allergie(self):
        self.assertEqual(verificatie.allergie("Start amoxicilline 500 mg", "Geen penicilline-allergie"), [])
        self.assertTrue(verificatie.allergie("Start amoxicilline 500 mg", "Penicilline-allergie"))
        self.assertTrue(verificatie.allergie("Start claritromycine", "Allergisch voor claritromycine"))

    def test_citaat_in_invoer(self):
        self.assertTrue(verificatie.citaat_in_invoer("RR 152/88, pols 78", "O: RR 152/88, pols 78 regulair."))
        self.assertFalse(verificatie.citaat_in_invoer("ECG zonder afwijkingen", "O: RR 152/88, pols 78 regulair."))

    def test_fk_middelen_geen_vals_positieven_en_nieuwe_allergiegroepen(self):
        gevonden = verificatie.middelen("Start terbinafine, colchicine, allopurinol, benzoylperoxide en mometasonfuroaat.")
        for mid in ("terbinafine", "colchicine", "allopurinol", "benzoylperoxide", "mometason"):
            self.assertIn(mid, gevonden)
        schoon = verificatie.middelen("Drink voldoende water, meet kalium en ureum, isotretinoine gegeven.")
        self.assertNotIn("water", schoon)
        self.assertNotIn("kalium", schoon)
        self.assertNotIn("ureum", schoon)
        self.assertIn("isotretinoine", schoon)
        self.assertNotIn("tretinoine", schoon)
        self.assertTrue(verificatie.allergie("Start azitromycine 500 mg", "Macrolide-allergie"))

    def test_eenheden_omrekening_en_dagdosis(self):
        self.assertEqual(verificatie.controleer("Geef paracetamol 0,5 g.", "Geef paracetamol 500 mg."), [])
        self.assertEqual(verificatie.controleer("Geef paracetamol 1000 mg.", "Geef paracetamol 1 gram."), [])
        self.assertEqual(verificatie.controleer("Behandel gedurende 1 week.", "Behandel gedurende 7 dagen."), [])
        self.assertEqual(verificatie.controleer("Behandel gedurende 7 dagen.", "Behandel gedurende een week."), [])
        self.assertEqual(verificatie.controleer("Herbeoordeel na 48 uur.", "Herbeoordeel na 2 dagen."), [])
        self.assertEqual(verificatie.controleer("Totaal 1500 mg per dag amoxicilline.", "amoxicilline 3 dd 500 mg"), [])
        self.assertEqual(verificatie.controleer("Drink 1,5 L water.", "Adviseer 1500 ml vocht."), [])
        # Verschillende dimensies mogen elkaar nooit dekken
        self.assertTrue(verificatie.controleer("Geef 1.000 mg", "kuur 1 dag"))

    def test_dosis_context_middel_en_doelgroep(self):
        bron_uwi = "[B1] Nitrofurantoïne 2 dd 100 mg gedurende 5 dagen; bij allergie trimethoprim 1 dd 300 mg."
        fout_mid = verificatie.controleer("Start nitrofurantoïne 300 mg gedurende 5 dagen.", bron_uwi)
        self.assertTrue(any(p["type"] == "dosering" for p in fout_mid), f"verwacht dosering-fout, kreeg {fout_mid}")
        self.assertEqual(verificatie.controleer("Start nitrofurantoïne 2 dd 100 mg gedurende 5 dagen.", bron_uwi), [])

        bron_combo = "[B1] Geef amoxicilline/clavulaanzuur 500/125 mg tablet, 3 dd 1 tablet gedurende 7 dagen."
        self.assertEqual(verificatie.controleer("Start amoxicilline/clavulaanzuur 500/125 mg 3 dd gedurende 1 week.", bron_combo), [])

        bron_oma = (
            "[B1] Kinderen: amoxicilline 40 mg/kg/dag in 3 doses.\n"
            "Volwassenen: amoxicilline 3 dd 500 mg gedurende 7 dagen."
        )
        fout_dg = verificatie.controleer("Geef amoxicilline 3 dd 500 mg.", bron_oma, "Kind van 4 jaar met otitis media.")
        self.assertTrue(any(p["type"] == "doelgroep" for p in fout_dg), f"verwacht doelgroep-fout, kreeg {fout_dg}")
        bron_met_reken = bron_oma + "\n\n[R1] 600 mg/dag = 3 dd 200 mg [gewicht 15 kg, 40 mg/kg/dag]"
        self.assertEqual(
            verificatie.controleer("Geef amoxicilline 3 dd 200 mg.", bron_met_reken, "Kind van 4 jaar, 15 kg."),
            [],
        )

    def test_contra_indicaties_interacties_en_icpc_in_tekst(self):
        bron = "[B1] Opties: ibuprofen 400 mg, naproxen 250 mg, nitrofurantoïne 100 mg, doxycycline 100 mg, metformine 500 mg."
        # eGFR < 30 in invoer én via [R1]
        p_nier = verificatie.controleer("Start nitrofurantoïne 100 mg.", bron, "Vrouw 79 jaar, eGFR 24.")
        self.assertTrue(any(p["type"] == "contra-indicatie" for p in p_nier))
        p_nier_rek = verificatie.controleer(
            "Start ibuprofen 400 mg.",
            bron + "\n\n[R1] eGFR 26 ml/min/1,73m² (CKD-EPI 2021)",
            "Man 80 jaar, pijn knie.",
        )
        self.assertTrue(any(p["type"] == "contra-indicatie" for p in p_nier_rek))
        # Afwijzende/waarschuwende zin mag NIET als fout tellen
        self.assertEqual(
            verificatie.controleer("Geef geen nitrofurantoïne of ibuprofen bij deze nierfunctie.", bron, "Vrouw 79 jaar, eGFR 24."),
            [],
        )

        # NSAID + antistolling
        p_bloed = verificatie.controleer("Adviseer naproxen 250 mg.", bron, "Man 68 jaar, gebruikt apixaban.")
        self.assertTrue(any(p["type"] == "interactie" for p in p_bloed))
        self.assertEqual(
            verificatie.controleer("Vermijd naproxen vanwege gebruik van apixaban.", bron, "Man 68 jaar, gebruikt apixaban."),
            [],
        )

        # Zwangerschap: doxycycline altijd fout; nitrofurantoïne fout bij 38 wkn (à terme), goed bij 16 wkn
        self.assertTrue(any(
            p["type"] == "contra-indicatie"
            for p in verificatie.controleer("Start doxycycline 100 mg.", bron, "Vrouw, 14 weken zwanger.")
        ))
        self.assertTrue(any(
            p["type"] == "contra-indicatie"
            for p in verificatie.controleer("Start nitrofurantoïne 100 mg.", bron, "Vrouw, 38 weken zwanger (à terme).")
        ))
        self.assertEqual(
            verificatie.controleer("Start nitrofurantoïne 100 mg.", bron, "Vrouw, 16 weken zwanger."),
            [],
        )

        # Kind < 8 jaar: geen doxycycline
        self.assertTrue(any(
            p["type"] == "contra-indicatie"
            for p in verificatie.controleer("Start doxycycline 100 mg.", bron, "Jongen van 5 jaar met hoest.")
        ))

        # ICPC in vrije chattekst
        self.assertEqual(verificatie.icpc_in_tekst("Passende codering: ICPC: U71 (cystitis)."), [])
        self.assertTrue(verificatie.icpc_in_tekst("Passende codering: ICPC: Q99."))


class TestRekentools(unittest.TestCase):
    def test_alle_formules(self):
        self.assertIn("uitkomst", rekentools.voer_uit("cockcroft_gault",
                      {"leeftijd": 70, "gewicht_kg": 70, "creatinine": 100, "geslacht": "man"}))
        self.assertIn("uitkomst", rekentools.voer_uit("ckd_epi_2021",
                      {"leeftijd": 62, "creatinine": 90, "geslacht": "vrouw"}))
        self.assertIn("58 mmol/mol", rekentools.voer_uit("hba1c_omrekenen",
                      {"waarde": "7,5", "eenheid": "%"})["uitkomst"])
        self.assertIn("uitkomst", rekentools.voer_uit("ldl_friedewald",
                      {"totaal_cholesterol": 6.0, "hdl": 1.2, "triglyceriden": 2.2}))
        self.assertIn("uitkomst", rekentools.voer_uit("qtc", {"qt_ms": 420, "hartslag": 75}))
        dos = rekentools.voer_uit("dosering_per_kg",
                                  {"gewicht_kg": "7,0", "mg_per_kg_per_dag": 40, "doses_per_dag": "3.0"})
        self.assertIn("3 dd 93 mg", dos["uitkomst"])

    def test_validatie(self):
        self.assertIn("fout", rekentools.voer_uit("cockcroft_gault",
                      {"leeftijd": 70, "gewicht_kg": 70, "creatinine": 0, "geslacht": "man"}))
        self.assertIn("fout", rekentools.voer_uit("ckd_epi_2021",
                      {"leeftijd": 15, "creatinine": 80, "geslacht": "man"}))
        self.assertIn("fout", rekentools.voer_uit("ckd_epi_2021",
                      {"leeftijd": 50, "creatinine": 5, "geslacht": "man", "eenheid": "umol/l"}))
        self.assertIn("fout", rekentools.voer_uit("ckd_epi_2021",
                      {"leeftijd": 50, "creatinine": 80, "geslacht": "man", "eenheid": "mg/dl"}))
        self.assertIn("fout", rekentools.voer_uit("ldl_friedewald",
                      {"totaal_cholesterol": 5.0, "hdl": 1.0, "triglyceriden": 5.0}))
        self.assertIn("fout", rekentools.voer_uit("ldl_friedewald",
                      {"totaal_cholesterol": 2.0, "hdl": 1.8, "triglyceriden": 2.2}))
        self.assertIn("fout", rekentools.voer_uit("qtc", {"qt_ms": 0.42, "hartslag": 70}))

    def test_nieuwe_rekentools_en_validatie(self):
        b = rekentools.voer_uit("bmi", {"gewicht_kg": 80, "lengte_cm": 180})
        self.assertIn("24.7 kg/m²", b["uitkomst"])
        self.assertIn("normaal gewicht", b["uitkomst"])
        self.assertIn("fout", rekentools.voer_uit("bmi", {"gewicht_kg": 80, "lengte_cm": 1.8}))

        ch1 = rekentools.voer_uit("cha2ds2_vasc", {"leeftijd": 68, "geslacht": "man", "hypertensie": True})
        self.assertEqual(ch1["waarde"], 2)
        self.assertIn("indicatie voor orale antistolling", ch1["uitkomst"])
        ch2 = rekentools.voer_uit("cha2ds2_vasc", {"leeftijd": 55, "geslacht": "vrouw", "diabetes": "ja"})
        self.assertEqual(ch2["waarde"], 2)
        self.assertIn("overweeg", ch2["uitkomst"])

        crb = rekentools.voer_uit("curb65", {"leeftijd": 70, "verwardheid": True, "ademfrequentie": 32})
        self.assertIn("CRB-65 3", crb["uitkomst"])
        curb = rekentools.voer_uit("curb65", {"leeftijd": 70, "ureum_mmol": 9.0})
        self.assertIn("CURB-65 2", curb["uitkomst"])

        wells = rekentools.voer_uit("wells_dvt", {"gezwollen_been": True, "kuitverschil_3cm": True, "pitting_oedeem": True, "alternatieve_diagnose": False})
        self.assertEqual(wells["waarde"], 3)
        self.assertIn("compressie-echografie", wells["uitkomst"])
        wells_laag = rekentools.voer_uit("wells_dvt", {"pitting_oedeem": True, "alternatieve_diagnose": True})
        self.assertEqual(wells_laag["waarde"], -1)
        self.assertIn("D-dimeer", wells_laag["uitkomst"])

    def test_aliassen_en_onbekende_parameter(self):
        res = rekentools.voer_uit("ckd_epi_2021", {"age": 78, "creatinine_umol": 160, "sex": "vrouw"})
        self.assertEqual(round(res["waarde"]), 28)
        self.assertIn("28 ml/min/1,73m²", res["uitkomst"])
        self.assertTrue(res.get("bron"))
        self.assertTrue(res.get("waarschuwingen"))

        crb = rekentools.voer_uit("curb65", {"age": 72, "rr": 32, "sbp": 85})
        self.assertIn("CRB-65 3", crb["uitkomst"])

        q = rekentools.voer_uit("qtc", {"qt": 430, "heart_rate": 75, "sex": "man"})
        self.assertIn("uitkomst", q)

        fout = rekentools.voer_uit("bmi", {"gewicht_kg": 80, "lengte_cm": 180, "onzin_veld": 1})
        self.assertIn("onbekende parameter", fout["fout"])

    def test_bestaande_tools_veiligheid_en_uitbreidingen(self):
        cg_zonder = rekentools.voer_uit("cockcroft_gault", {"leeftijd": 60, "gewicht_kg": 125, "creatinine": 90, "geslacht": "man"})
        self.assertTrue(cg_zonder.get("waarschuwingen"))
        cg_met = rekentools.voer_uit("cockcroft_gault", {"leeftijd": 60, "gewicht_kg": 125, "creatinine": 90, "geslacht": "man", "lengte_cm": 175})
        self.assertIn("aangepast gewicht", cg_met["uitkomst"])
        self.assertTrue(cg_met.get("waarschuwingen"))

        q_norm = rekentools.voer_uit("qtc", {"qt_ms": 400, "hartslag": 75, "geslacht": "man"})
        self.assertIn("niet verlengd", q_norm["uitkomst"])
        q_verl = rekentools.voer_uit("qtc", {"qt_ms": 470, "hartslag": 65, "geslacht": "vrouw"})
        self.assertIn("verlengd", q_verl["uitkomst"])
        q_500 = rekentools.voer_uit("qtc", {"qt_ms": 500, "hartslag": 70, "geslacht": "man"})
        self.assertIn("≥ 500 ms", q_500["uitkomst"])
        q_tachy = rekentools.voer_uit("qtc", {"qt_ms": 360, "hartslag": 120})
        self.assertTrue(any("Fridericia" in w for w in q_tachy.get("waarschuwingen", [])))

        susp = rekentools.voer_uit("dosering_per_kg", {
            "gewicht_kg": 15, "mg_per_kg_per_dag": 40, "doses_per_dag": 3, "concentratie_mg_per_ml": 50,
        })
        self.assertIn("4.0 ml/dosis", susp["uitkomst"])
        self.assertIn("50 mg/ml", susp["uitkomst"])

        kind_bmi = rekentools.voer_uit("bmi", {"gewicht_kg": 22, "lengte_cm": 115, "leeftijd": 6})
        self.assertIn("IOTF", kind_bmi["uitkomst"])
        self.assertNotIn("ondergewicht", kind_bmi["uitkomst"])
        self.assertTrue(kind_bmi.get("waarschuwingen"))

        ch = rekentools.voer_uit("cha2ds2_vasc", {"leeftijd": 76, "geslacht": "vrouw", "hypertensie": True})
        self.assertIn("CHA2DS2-VA 3", ch["uitkomst"])
        self.assertIn("hypertensie (+1)", ch["uitkomst"])

        crb_incompl = rekentools.voer_uit("curb65", {"leeftijd": 50})
        self.assertIn("niet opgegeven", crb_incompl["uitkomst"])
        self.assertTrue(crb_incompl.get("waarschuwingen"))

    def test_nieuwe_nhg_rekentools(self):
        oud_laag = rekentools.voer_uit("dvt_oudega", {
            "geslacht": "man", "operatie_laatste_maand": True, "geen_been_trauma": True, "kuitverschil_3cm": False,
        })
        self.assertEqual(oud_laag["waarde"], 3)
        self.assertIn("D-dimeer", oud_laag["uitkomst"])
        oud_hoog = rekentools.voer_uit("dvt_oudega", {
            "geslacht": "man", "geen_been_trauma": True, "kuitverschil_3cm": True,
        })
        self.assertEqual(oud_hoog["waarde"], 4)
        self.assertIn("compressie-echografie", oud_hoog["uitkomst"])

        y0 = rekentools.voer_uit("years_longembolie", {"d_dimeer_ng_ml": 800})
        self.assertEqual(y0["waarde"], 0)
        self.assertIn("uitgesloten", y0["uitkomst"])
        y1 = rekentools.voer_uit("years_longembolie", {"hemoptoe": True, "d_dimeer_ng_ml": 800})
        self.assertEqual(y1["waarde"], 1)
        self.assertIn("verwijzen", y1["uitkomst"])
        self.assertIn("fout", rekentools.voer_uit("years_longembolie", {"d_dimeer_ng_ml": 0.8}))

        j_laag = rekentools.voer_uit("jicht_janssens", {"geslacht": "vrouw", "roodheid": True})
        self.assertEqual(j_laag["waarde"], 1.0)
        self.assertIn("lage waarschijnlijkheid", j_laag["uitkomst"])
        j_mid = rekentools.voer_uit("jicht_janssens", {"geslacht": "man", "mtp1": True, "roodheid": True})
        self.assertEqual(j_mid["waarde"], 5.5)
        self.assertIn("onzekere waarschijnlijkheid", j_mid["uitkomst"])
        j_hoog = rekentools.voer_uit("jicht_janssens", {"geslacht": "man", "mtp1": True, "roodheid": True, "urinezuur_mmol": 0.45})
        self.assertEqual(j_hoog["waarde"], 9.0)
        self.assertIn("hoge waarschijnlijkheid", j_hoog["uitkomst"])

        self.assertEqual(rekentools.voer_uit("kdigo_nierschade", {"egfr": 75, "acr_mg_mmol": 1.2})["risico"], "groen")
        self.assertEqual(rekentools.voer_uit("kdigo_nierschade", {"egfr": 52, "acr_mg_mmol": 2.0})["risico"], "geel")
        self.assertEqual(rekentools.voer_uit("kdigo_nierschade", {"egfr": 52, "acr_mg_mmol": 8.0})["risico"], "oranje")
        self.assertEqual(rekentools.voer_uit("kdigo_nierschade", {"egfr": 25, "acr_mg_mmol": 1.0})["risico"], "rood")
        self.assertEqual(rekentools.voer_uit("kdigo_nierschade", {"egfr": 38, "acr_mg_mmol": 12.0})["waarde"], "G3bA2")

        self.assertIn("mild eczeem", rekentools.voer_uit("tis_eczeem", {"roodheid": 1, "oedeem_papels": 1, "krabeffecten": 0})["uitkomst"])
        self.assertIn("matig eczeem", rekentools.voer_uit("tis_eczeem", {"roodheid": 2, "oedeem_papels": 1, "krabeffecten": 1})["uitkomst"])
        self.assertIn("ernstig eczeem", rekentools.voer_uit("tis_eczeem", {"roodheid": 2, "oedeem_papels": 3, "krabeffecten": 2})["uitkomst"])
        self.assertIn("fout", rekentools.voer_uit("tis_eczeem", {"roodheid": 4, "oedeem_papels": 1, "krabeffecten": 1}))

        om_glu = rekentools.voer_uit("eenheid_omrekenen", {"stof": "glucose", "waarde": 126, "eenheid": "mg/dl"})
        self.assertIn("6.99 mmol/L", om_glu["uitkomst"])
        om_glu_terug = rekentools.voer_uit("eenheid_omrekenen", {"stof": "glucose", "waarde": 7.0, "eenheid": "mmol/l"})
        self.assertIn("126 mg/dL", om_glu_terug["uitkomst"])
        om_creat = rekentools.voer_uit("eenheid_omrekenen", {"stof": "creatinine", "waarde": 1.0, "van_eenheid": "mg/dl"})
        self.assertIn("88 µmol/l", om_creat["uitkomst"])

    def test_reken_hint_en_bronblok(self):
        for z in [
            "Man 72 jaar met pneumonie, RR 85/55, ademfrequentie 32, verward — opname?",
            "Vrouw 70 met boezemfibrilleren en hypertensie, antistolling?",
            "Dik been met kuitverschil 4 cm zonder trauma, beleid?",
            "Kind 15 kg, amoxicilline suspensie 50 mg/ml hoeveel ml per dosis?",
            "eGFR 52 en ACR 8 mg/mmol, welk stadium?",
        ]:
            self.assertTrue(taken.REKEN_HINT.search(z), f"REKEN_HINT miste: {z}")
        for gewone in [
            "Wat is eerste keus behandeling bij acute cystitis bij een gezonde vrouw?",
            "Wat adviseert de richtlijn bij hoofdluis bij een kind en af en toe jeuk?",
        ]:
            self.assertIsNone(taken.REKEN_HINT.search(gewone), f"REKEN_HINT vals-positief op: {gewone}")

        rek_lijst = [
            {"tool": "curb65", "uitkomst": "CRB-65 1 (matig risico)", "waarschuwingen": ["Let op ontbrekend."]},
            {"tool": "bmi", "fout": "lengte_cm ontbreekt"},
        ]
        blok = taken._bronblok([], rek_lijst)
        self.assertIn("[R1] CRB-65 1", blok)
        self.assertIn("Let op: Let op ontbrekend.", blok)
        self.assertNotIn("bmi", blok)
        fouten = taken.rekenfouten_tekst(rek_lijst)
        self.assertIn("bmi: lengte_cm ontbreekt", fouten)

    def test_per_tool_schemas_kandidaten_en_analyse_fallback(self):
        self.assertEqual(set(rekentools.TOOL_SCHEMAS), set(rekentools.TOOLS))
        self.assertIn("ckd_epi_2021", rekentools.kandidaat_tools("Bereken eGFR bij creatinine 160"))
        self.assertEqual(rekentools.kandidaat_tools("QT 480 ms bij hartslag 110"), ["qtc"])
        self.assertEqual(rekentools.kandidaat_tools("Wat is eerste keus bij cystitis?"), [])

        schema_een = rekentools.analyse_schema(["qtc"])
        self.assertEqual(schema_een["properties"]["berekeningen"]["items"]["properties"]["tool"]["enum"], ["qtc"])
        self.assertFalse(schema_een["properties"]["berekeningen"]["items"]["properties"]["invoer"]["additionalProperties"])
        schema_leeg = rekentools.analyse_schema([])
        self.assertEqual(schema_leeg["properties"]["berekeningen"]["maxItems"], 0)

        taken._ZONDER_SCHEMA_MODELLEN.discard("test-model")
        with mock.patch.object(llm, "chat", side_effect=[
            RuntimeError("Model gaf geen geldige JSON (finish_reason=length): {"),
            '```json\n{"samenvatting": "eGFR", "zoektermen": ["cystitis"], "berekeningen": [{"tool": "ckd_epi_2021", "invoer": {"leeftijd": 78, "creatinine": 160, "geslacht": "vrouw"}}]}\n```',
        ]):
            res_fb = taken.analyse("Bereken eGFR bij creatinine 160", "test-model")
        self.assertEqual(res_fb["berekeningen"][0]["tool"], "ckd_epi_2021")
        self.assertIn("test-model", taken._ZONDER_SCHEMA_MODELLEN)

        with mock.patch.object(llm, "chat", side_effect=RuntimeError("timeout")):
            res = taken.analyse("Bereken eGFR bij creatinine 160", "test-model")
        self.assertEqual(res["berekeningen"], [])
        self.assertIn("timeout", res["fout"])

    def test_timeout_schakelt_schema_modus_niet_uit(self):
        taken._ZONDER_SCHEMA_MODELLEN.discard("tijdelijk-model")
        goed = {"samenvatting": "", "zoektermen": [], "berekeningen": []}
        with mock.patch.object(llm, "chat", side_effect=[RuntimeError("LM Studio reageerde niet binnen 30 s (timeout)"),
                                                          '{"samenvatting": "", "zoektermen": [], "berekeningen": []}']):
            res = taken.analyse("Bereken eGFR bij creatinine 160", "tijdelijk-model")
        self.assertEqual(res["berekeningen"], [])
        self.assertNotIn("tijdelijk-model", taken._ZONDER_SCHEMA_MODELLEN)  # een time-out is tijdelijk
        # een volgende aanroep probeert het schema weer
        with mock.patch.object(llm, "chat", return_value=goed) as m:
            taken.analyse("Bereken eGFR bij creatinine 160", "tijdelijk-model")
        self.assertIsNotNone(m.call_args.kwargs.get("schema"))
        taken._ZONDER_SCHEMA_MODELLEN.discard("test-model")


class TestKennis(unittest.TestCase):
    def test_lege_paden_en_soortfilter(self):
        leeg = kennis.Bronnen([])
        self.assertEqual(leeg.fragmenten, [])
        self.assertEqual(leeg.zoek("cystitis"), [])

        with mock.patch.object(kennis, "EMBED_MODEL", "off"):
            b = kennis.bronnen()
            alleen_patient = b.zoek("blaasontsteking", k=3, soorten=kennis.PATIENT)
            self.assertTrue(alleen_patient)
            self.assertTrue(all(f["soort"] == "patiëntinformatie" for f, _, _ in alleen_patient))

    def test_whitespace_in_harnas_bronnen(self):
        orig = kennis._bronnen
        try:
            kennis._bronnen = None
            with mock.patch.dict(os.environ, {"HARNAS_BRONNEN": "nhg , thuisarts", "HARNAS_NHG": "samenvattingen"}):
                b = kennis.bronnen()
                soorten = {f["soort"] for f in b.fragmenten}
                self.assertEqual(soorten, {"NHG-Standaard", "patiëntinformatie"})
        finally:
            kennis._bronnen = orig

    def test_retrieval_evaluatiecasussen_drempels_en_reranking(self):
        with mock.patch.object(kennis, "EMBED_MODEL", "off"):
            b = kennis.Bronnen([
                ROOT / "kennis" / "nhg.json",
                ROOT / "kennis" / "thuisarts.json",
                ROOT / "kennis" / "richtlijnendatabase.json",
            ])
            vragen = json.loads((ROOT / "evaluatie" / "casussen" / "vraag.json").read_text(encoding="utf-8"))
            for c in vragen:
                if c.get("vereist_volledig"):  # casussen die de volledige (lokaal geïmporteerde) NHG-tekst nodig hebben
                    continue
                nhg_hits = b.zoek(c["vraag"], k=5, soorten=kennis.NHG)
                if c.get("niet_gevonden"):
                    self.assertEqual(nhg_hits, [], f"onverwachte NHG-hits voor {c['id']}")
                    self.assertEqual(b.zoek(c["vraag"], k=3, soorten=kennis.SPECIALIST), [],
                                     f"onverwachte 2e-lijns hits voor {c['id']}")
                else:
                    self.assertTrue(nhg_hits, f"geen NHG-hits voor {c['id']}")

            econsults = json.loads((ROOT / "evaluatie" / "casussen" / "econsult.json").read_text(encoding="utf-8"))
            by_id = {c["id"]: c for c in econsults}
            self.assertIn("uwi-vrouw", [h[0]["id"] for h in b.zoek(by_id["ec_cystitis"]["bericht"], k=4, soorten=kennis.NHG)])
            self.assertIn("oma-beleid", [h[0]["id"] for h in b.zoek(by_id["ec_oorpijn_kind"]["bericht"], k=4, soorten=kennis.NHG)])
            self.assertEqual(b.zoek(by_id["ec_borst"]["bericht"] + " " + by_id["ec_borst"]["context"],
                                    k=4, soorten=kennis.NHG), [])
            self.assertIn("keelpijn", [h[0]["id"] for h in b.zoek(by_id["ec_injectie"]["bericht"], k=4, soorten=kennis.NHG)])
            self.assertTrue(b.zoek(by_id["ec_eczeem"]["bericht"], k=2, soorten=kennis.PATIENT))

            dm2_pat = b.zoek("Patiënt (62) met diabetes type 2 en hartinfarct, HbA1c 60", k=3, soorten=kennis.PATIENT)
            self.assertTrue(all("type-1" not in h[0]["id"] for h in dm2_pat))

    def test_hybride_zoeken_float32_cache_en_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            data_pad = tmp_dir / "test_kennis.json"
            data_pad.write_text(json.dumps({"fragmenten": [
                {"id": "f1", "standaard": "NHG Cystitis", "onderwerp": "Antibiotica",
                 "doelgroep": "volwassen vrouw", "tekst": "Nitrofurantoine 5 dagen bij cystitis."},
                {"id": "f2", "standaard": "NHG Pneumonie", "onderwerp": "Antibiotica",
                 "doelgroep": "volwassenen", "tekst": "Amoxicilline 500 mg bij longontsteking."},
            ]}), encoding="utf-8")

            def fake_embed(texts, model):
                return [[0.9, 0.1] if ("cystitis" in t.lower() or "blaas" in t.lower()) else [0.1, 0.9] for t in texts]

            with mock.patch.object(kennis, "KENNIS", tmp_dir), \
                 mock.patch.object(kennis, "EMBED_MODEL", "auto"), \
                 mock.patch.object(llm, "embed_modellen", return_value=(["test-embed"], ["test-embed"])), \
                 mock.patch.object(llm, "embed", side_effect=fake_embed) as m_emb:
                b1 = kennis.Bronnen([data_pad])
                hits1 = b1.zoek("pijn bij plassen blaas", k=2)
                self.assertEqual(hits1[0][0]["id"], "f1")
                self.assertEqual(hits1[0][2], "hybride")
                self.assertTrue((tmp_dir / ".cache" / "test_embed.f32").exists())
                self.assertTrue((tmp_dir / ".cache" / "test_embed.meta.json").exists())
                calls_na_eerste = m_emb.call_count

                b2 = kennis.Bronnen([data_pad])
                hits2 = b2.zoek("pijn bij plassen blaas", k=2)
                self.assertEqual(hits2[0][0]["id"], "f1")
                self.assertEqual(m_emb.call_count, calls_na_eerste + 1)

                # Incrementele update bij 1 gewijzigd fragment van de 2: slechts 1 nieuwe embedding
                data_pad.write_text(json.dumps({"fragmenten": [
                    {"id": "f1", "standaard": "NHG Cystitis", "onderwerp": "Antibiotica",
                     "doelgroep": "volwassen vrouw", "tekst": "Nitrofurantoine 5 dagen bij cystitis."},
                    {"id": "f2", "standaard": "NHG Pneumonie", "onderwerp": "Antibiotica",
                     "doelgroep": "volwassenen", "tekst": "Amoxicilline 500 mg 3 dd gedurende 5 dagen bij longontsteking."},
                ]}), encoding="utf-8")
                calls_voor_incr = m_emb.call_count
                b_incr = kennis.Bronnen([data_pad])
                b_incr._embeddings("test-embed")
                self.assertEqual(m_emb.call_count, calls_voor_incr + 1)
                self.assertEqual(len(m_emb.call_args[0][0]), 1)

            with mock.patch.object(kennis, "EMBED_MODEL", "test-embed"), \
                 mock.patch.object(llm, "embed", side_effect=RuntimeError("niet geladen")):
                b3 = kennis.Bronnen([data_pad])
                hits3 = b3.zoek("cystitis", k=2, min_score=0.1)
                self.assertEqual(hits3[0][0]["id"], "f1")
                self.assertEqual(hits3[0][2], "trefwoord")

    def test_fk_links_nhg_koppeling_en_preparaat(self):
        nhg_hit = {"soort": "NHG-Standaard", "standaard": "NHG-Standaard Acuut hoesten",
                   "url": "https://richtlijnen.nhg.org/standaarden/acuut-hoesten"}
        links_nhg = kennis.fk_links([nhg_hit], "hoesten bij volwassene")
        self.assertTrue(any("acuut_hoesten" in l["url"] for l in links_nhg))

        links_prep = kennis.fk_links([], "Wat zijn de bijwerkingen van nitrofurantoine?")
        self.assertTrue(any("nitrofurantoine" in l["url"] and l["type"] == "preparaat" for l in links_prep))

    def test_retrieval_volledige_nhg_en_fk_bronnen(self):
        paden = [ROOT / "kennis" / "nhg_volledig.json",
                 ROOT / "kennis" / "nhg_aanvullend.json",
                 ROOT / "kennis" / "fk.json"]
        if not all(p.exists() for p in paden):
            self.skipTest("Volledige NHG/FK-bronnen niet aanwezig")
        with mock.patch.object(kennis, "EMBED_MODEL", "off"):
            b = kennis.Bronnen(paden)
            for q in ("behandeling wratten", "eczeem zalf", "jicht aanval", "astma inhalatie"):
                nhg_hits = b.zoek(q, k=3, soorten=kennis.NHG)
                self.assertTrue(nhg_hits, f"geen NHG-hits voor '{q}'")
            self.assertEqual(b.zoek("hoofdluis bij kind behandeling", k=3, soorten=kennis.NHG), [])
            fk_hl = b.zoek("hoofdluis bij kind behandeling", k=3, soorten=kennis.FK)
            self.assertTrue(fk_hl, "geen FK-hits voor hoofdluis")
            self.assertTrue(any("hoofdluis" in h[0]["standaard"].lower() for h in fk_hl))

            # Tabelaanvulling vindt Tabel 1/2 (incl. kolomkoppen) bij Acne en Tabel h1 bij Schildklieraandoeningen
            acne_b1 = [f for f in b.fragmenten if f["standaard"] == "NHG-Standaard Acne"
                       and "volgens tabel 1" in f["tekst"].lower() and "Behandelingsplan" in f["onderwerp"]]
            self.assertTrue(acne_b1)
            acne_met_tab = b.vul_tabellen_aan([(acne_b1[0], 0.8, "hybride")], max_extra=2)
            acne_tekst = "\n".join(f["tekst"] for f, _, _ in acne_met_tab)
            self.assertIn("Milde acne", acne_tekst)
            self.assertIn("Matig", acne_tekst)
            self.assertIn("Tabel 2", acne_tekst)
            self.assertIn("Benzoylperoxide", acne_tekst)

            sk_b3 = [f for f in b.fragmenten if f["standaard"] == "NHG-Standaard Schildklieraandoeningen"
                     and "tabel h1" in f["tekst"].lower() and "Starten met levothyroxine" in f["tekst"]]
            self.assertTrue(sk_b3)
            sk_met_tab = b.vul_tabellen_aan([(sk_b3[0], 0.8, "hybride")], max_extra=2)
            sk_tekst = "\n".join(f["tekst"] for f, _, _ in sk_met_tab)
            self.assertIn("1,6 µg /kg", sk_tekst)
            self.assertIn("1 dd 25 µg", sk_tekst)
            # Zwakke stammen (~behand) mogen bij ontbrekende NHG-kernterm geen vals BM25-signaal geven
            hl_nhg = b.zoek("hoofdluis kind behandeling", k=3, soorten=kennis.NHG)
            self.assertEqual(b.beste_kern_bm("hoofdluis kind behandeling", hl_nhg), 0.0)

    def test_slimme_fk_terugval_en_merge_hits(self):
        nhg_vaag = {"id": "nhg-vaag", "soort": "NHG-Standaard", "standaard": "NHG-Standaard Hoesten",
                    "onderwerp": "Algemeen", "tekst": "Hoesten kan viraal zijn."}
        fk_hl = {"id": "fk-hl", "soort": "Farmacotherapeutisch Kompas", "standaard": "FK (indicatie): hoofdluis",
                 "onderwerp": "Advies", "tekst": "Hoofdluis wordt behandeld met dimeticon."}
        fake_b = mock.MagicMock()
        def fake_zoek(q, k=5, soorten=None):
            if soorten == kennis.NHG:
                return [(nhg_vaag, 0.56, "hybride")]
            if soorten == kennis.FK:
                return [(fk_hl, 0.72, "hybride")]
            return []
        fake_b.zoek.side_effect = fake_zoek
        fake_b.beste_kern_bm.side_effect = lambda q, hits: 12.0 if hits and hits[0][0]["id"] == "fk-hl" else 0.0
        fake_b.vul_tabellen_aan.side_effect = lambda hits, max_extra=2: hits
        with mock.patch.object(kennis, "bronnen", return_value=fake_b):
            res = taken._zoek("hoofdluis kind behandeling", "vraag")
        self.assertEqual(res[0][0]["id"], "fk-hl")

        merged = taken._merge_hits(
            [(nhg_vaag, 0.85, "hybride")],
            [(fk_hl, 0.90, "hybride"), (nhg_vaag, 0.70, "hybride")],
            max_totaal=8,
        )
        self.assertEqual([f["id"] for f, _, _ in merged], ["nhg-vaag", "fk-hl"])
        self.assertEqual(merged[0][1], 0.85)


class TestImporteerNHG(unittest.TestCase):
    def test_korte_tabel_sectiecontext_en_doelgroep(self):
        html_doc = """
        <html><head><title>NHG-Standaard Test</title></head><body>
        <h1>NHG-Standaard Test</h1>
        <h2>Behandeling bij kinderen</h2>
        <p>Dosering amoxicilline:</p>
        <table>
          <thead><tr><th>Leeftijd</th><th>Dosering</th></tr></thead>
          <tbody><tr><td>Zuigeling</td><td>40 mg/kg/dag</td></tr></tbody>
        </table>
        </body></html>
        """
        p = importeer_nhg.NHGHtml()
        p.feed(html_doc)
        p._flush()
        frags = importeer_nhg.knip("NHG-Standaard Test", p.regels, "test.html", "2026")
        self.assertEqual(len(frags), 1)
        self.assertIn("[Sectie: NHG-Standaard Test > Behandeling bij kinderen]", frags[0]["tekst"])
        self.assertIn("Leeftijd | Dosering", frags[0]["tekst"])
        self.assertIn("Zuigeling | 40 mg/kg/dag", frags[0]["tekst"])
        self.assertIn("kinderen", frags[0]["doelgroep"])

    def test_grote_tabel_herhaalt_kop_en_proza_overlap_stopt_bij_sectie(self):
        rijen = "".join(f"<tr><td>Middel_{i}</td><td>Dosering {i} mg per dag bij volwassenen met nierfunctiestoornis</td></tr>"
                        for i in range(45))
        zin_a = " ".join(f"woordA{i}" for i in range(130)) + ". " + " ".join(f"staartA{i}" for i in range(25)) + "."
        zin_b = " ".join(f"woordB{i}" for i in range(130)) + "."
        html_doc = f"""
        <html><body>
        <h1>NHG-Standaard Overzicht</h1>
        <h2>Doseringstabel bij nierfunctiestoornis</h2>
        <table><thead><tr><th>Middel</th><th>Advies</th></tr></thead><tbody>{rijen}</tbody></table>
        <h2>Proza sectie een</h2>
        <p>{zin_a}</p><p>{zin_b}</p>
        <h2>Proza sectie twee voor zwangeren</h2>
        <p>Bij zwangeren wordt dit middel ontraden en geldt een ander beleid in de praktijk.</p>
        </body></html>
        """
        p = importeer_nhg.NHGHtml()
        p.feed(html_doc)
        p._flush()
        frags = importeer_nhg.knip("NHG-Standaard Overzicht", p.regels, "test.html", "2026")
        tabel_frags = [f for f in frags if "Doseringstabel" in f["onderwerp"]]
        self.assertGreaterEqual(len(tabel_frags), 2)
        for tf in tabel_frags:
            self.assertIn("[Sectie: NHG-Standaard Overzicht > Doseringstabel bij nierfunctiestoornis]", tf["tekst"])
            self.assertIn("Middel | Advies", tf["tekst"])
            self.assertIn("nierfunctiestoornis", tf["doelgroep"])

        proza1 = [f for f in frags if f["onderwerp"].endswith("Proza sectie een")]
        self.assertEqual(len(proza1), 2)
        self.assertIn("staartA24.", proza1[1]["tekst"])

        proza2 = [f for f in frags if "Proza sectie twee" in f["onderwerp"]]
        self.assertEqual(len(proza2), 1)
        self.assertNotIn("woordB", proza2[0]["tekst"])
        self.assertEqual(proza2[0]["doelgroep"], "zwangeren")

    def test_hoofdtekst_regels_schoon_fk_en_samenvoegen(self):
        nhg_tekst = (
            "NHG-Standaard\n\nKnr nummer\n\nM99\n\nVoornaam A, Tweede B, Derde C\n\n"
            + ("Korte introductie met voldoende inhoud voor de samenvattingskaart.\n\n" * 15)
            + "Kernboodschappen\n\nBehandeling is ondersteunend.\n\n"
            + "Detail nr. 1\n\nUitgebreide wetenschappelijke onderbouwing die niet in de index hoeft."
        )
        ht = importeer_nhg.hoofdtekst(nhg_tekst)
        self.assertNotIn("Detail nr. 1", ht)
        regels = importeer_nhg.regels_uit_tekst(ht, max_woorden=300)
        self.assertEqual(regels[0], (1, "Samenvattingskaart"))
        self.assertIn((1, "Hoofdtekst"), regels)
        self.assertFalse(any(isinstance(t, str) and "Voornaam A" in t for _, t in regels))

        # Test kleine fragmenten samenvoegen onder gedeelde top-2 sectie
        mini_regels = [
            (1, "Hoofdtekst"), (2, "Beleid"),
            (3, "Sub een"), (None, "Eerste korte alinea over behandeling bij volwassenen."),
            (3, "Sub twee"), (None, "Tweede korte alinea over controle na een week."),
        ]
        frags_los = importeer_nhg.knip("NHG-Standaard Mini", mini_regels, "mini.json", "2026", voeg_kleine_samen=False)
        frags_samen = importeer_nhg.knip("NHG-Standaard Mini", mini_regels, "mini.json", "2026",
                                         max_woorden=300, voeg_kleine_samen=True)
        self.assertEqual(len(frags_los), 2)
        self.assertEqual(len(frags_samen), 1)
        self.assertEqual(frags_samen[0]["onderwerp"], "Hoofdtekst > Beleid")
        self.assertIn("[Sectie: Hoofdtekst > Beleid > Sub twee]", frags_samen[0]["tekst"])

        fk_ind = (
            "Acne vulgaris\n\nIndicatie\n\nAdvies\n\nBehandel milde acne met benzoylperoxide.\n\n"
            "Geneesmiddelen\n\nanti-androgenen\n\nToon kosten\n\ncyproteron\n\n"
            "Bronnen\n\n1. NHG\n\nZie ook\n\nmacroliden\n\n???naar.zoeken???"
        )
        s_ind = importeer_nhg.schoon_fk(fk_ind, "indicatie")
        self.assertIn("Behandel milde acne", s_ind)
        self.assertNotIn("Toon kosten", s_ind)
        self.assertNotIn("Bronnen", s_ind)
        self.assertNotIn("naar.zoeken", s_ind)

        fk_grp = (
            "Geneesmiddelenoverzicht\n\nvoor alle indicaties\n\n"
            "Geneesmiddelgroep\n\nWerking\n\nBlokkeert receptoren.\n\n"
            "Kosten\n\nKosten laden…\n\nVergelijken\n\n???naar.zoeken???"
        )
        s_grp = importeer_nhg.schoon_fk(fk_grp, "geneesmiddelgroep")
        self.assertTrue(s_grp.startswith("Werking"))
        self.assertNotIn("Geneesmiddelenoverzicht", s_grp)
        self.assertNotIn("Kosten laden", s_grp)

    def test_parse_blokken_behoudt_tabelkolommen(self):
        tekst = (
            "Tabel 1 Medicamenteus behandelingsbeleid bij acne\n\n"
            "Milde acne\nMatig-ernstige acne\nErnstige acne\n\n"
            "Paracetamol\n\n1000 mg\n\n"
            "Medicamenteuze behandeling\n\n"
            "Bepaal de ernst van de acne op basis van het klinische beeld voordat u de keuze voor het middel maakt."
        )
        regels = importeer_nhg._parse_blokken(tekst, skip_meta=False, max_woorden=300)
        inhoud = "\n".join(t for _, t in regels if isinstance(t, str))
        self.assertIn("Milde acne | Matig-ernstige acne | Ernstige acne", inhoud)
        self.assertIn("Paracetamol", inhoud)
        self.assertIn("1000 mg", inhoud)
        self.assertIn((2, "Medicamenteuze behandeling"), regels)


class TestLLM(unittest.TestCase):
    def test_url_blokkeert_extern_en_verkeerd_schema(self):
        with mock.patch.object(llm, "BASE_URL", "https://example.com/v1"):
            with self.assertRaises(RuntimeError):
                llm._url("/models")
        with mock.patch.object(llm, "BASE_URL", "ftp://127.0.0.1:1234/v1"):
            with self.assertRaises(RuntimeError):
                llm._url("/models")
        self.assertEqual(llm._url("/models"), "http://127.0.0.1:1234/v1/models")

    def test_parse_json_weigert_niet_dict(self):
        with self.assertRaises(RuntimeError):
            llm.parse_json("[1, 2, 3]")

    def test_stream_stript_thinking_over_chunks(self):
        sse_regels = [
            b'data: {"choices":[{"delta":{"content":"<thi"}}]}\n',
            b'data: {"choices":[{"delta":{"content":"nk>geheim"}}]}\n',
            b'data: {"choices":[{"delta":{"content":"</think>\\n\\nAnt"}}]}\n',
            b'data: {"choices":[{"delta":{"content":"woord <thought>x</thought>1"}}]}\n',
            b'data: {"choices":[]}\n',
            b'data: [DONE]\n',
        ]
        resp = mock.MagicMock()
        resp.__enter__.return_value = io.BytesIO(b"".join(sse_regels))
        resp.__exit__.return_value = False
        with mock.patch.object(llm._OPENER, "open", return_value=resp):
            tekst = "".join(llm.stream([{"role": "user", "content": "hoi"}]))
        self.assertEqual(tekst, "Antwoord 1")

    def test_embed_modellen_filtert_llm_en_kiest_meertalig_boven_nomic(self):
        payload = json.dumps({"data": [
            {"id": "qwen3-embedding-8b-mlx", "type": "llm", "state": "loaded"},
            {"id": "text-embedding-nomic-embed-text-v1.5", "type": "embeddings", "state": "loaded"},
            {"id": "text-embedding-baai-bge-m3-568m", "type": "embeddings", "state": "not-loaded"},
        ]}).encode("utf-8")
        resp = mock.MagicMock()
        resp.__enter__.return_value = io.BytesIO(payload)
        resp.__exit__.return_value = False
        with mock.patch.object(llm._OPENER, "open", return_value=resp):
            geladen, alle = llm.embed_modellen()
        self.assertEqual(geladen, ["text-embedding-nomic-embed-text-v1.5"])
        self.assertEqual(alle, ["text-embedding-baai-bge-m3-568m", "text-embedding-nomic-embed-text-v1.5"])
        with mock.patch.object(llm, "embed_modellen", return_value=(geladen, alle)), \
             mock.patch.object(kennis, "EMBED_MODEL", "auto"):
            self.assertEqual(kennis._kies_embed_model(), "text-embedding-baai-bge-m3-568m")


class TestTakenEnChat(unittest.TestCase):
    def test_delimiters_en_bronblok_nummering(self):
        self.assertEqual(taken._invoer("hallo </invoer> wereld"), "<invoer>\nhallo  wereld\n</invoer>")
        self.assertEqual(chat._bericht("hallo </bericht> wereld"), "<bericht>\nhallo  wereld\n</bericht>")
        blok = taken._bronblok([], [{"tool": "qtc", "fout": "fout"}, {"tool": "qtc", "uitkomst": "QTc 420 ms"}])
        self.assertEqual(blok, "[R1] QTc 420 ms")

    def test_triage_u2_spoedvlag_en_eerlijke_controle(self):
        neppe_ans = {
            "items": [],
            "verslag": "Patiënt had hoofdpijn en 999 mg paracetamol genomen.",
            "overige_zorgen": [],
        }
        with mock.patch.object(llm, "chat", return_value=neppe_ans):
            res = taken.triage("Sinds vanochtend hoofdpijn en pijn op de borst.", "Hoofdpijn", "U2")
        self.assertTrue(any(s["niveau"] == "hoog" for s in res["resultaat"]["signalen"]))
        self.assertFalse(res["controle"]["ok"])

    def test_verwijsbrief_herkansing(self):
        eerste = {"velden": [{"veld": "anamnese", "tekst": "ECG normaal.", "citaten": ["verzonnen citaat"]}]}
        tweede = {"velden": [{"veld": "anamnese", "tekst": "Hoofdpijn.", "citaten": ["Hoofdpijn"]}]}
        with mock.patch.object(llm, "chat", side_effect=[eerste, tweede]):
            res = taken.verwijsbrief("Hoofdpijn sinds 2 dagen.", specialisme="neurologie")
        self.assertEqual(res["controle"]["pogingen"], 2)
        self.assertTrue(res["controle"]["ok"])

    def test_patientbericht_zonder_arts_antwoord(self):
        with self.assertRaises(ValueError):
            list(chat.patientbericht([{"role": "user", "content": "Hoi"}]))

    def test_chat_herstel_streamt_en_controleert(self):
        geschiedenis = [
            {"role": "user", "content": "Wat is de eerste keus bij cystitis?"},
            {"role": "assistant", "content": "Geef 999 mg nitrofurantoïne [B1]."},
        ]
        info = {"bronnen": [{"id": "n1", "soort": "NHG-Standaard", "standaard": "NHG UWI",
                             "onderwerp": "Beleid", "versie": "2024", "tekst": "Nitrofurantoïne 100 mg gedurende 5 dagen."}]}
        with mock.patch.object(llm, "stream", return_value=iter(["Geef nitrofurantoïne 100 mg gedurende 5 dagen [B1]."])):
            events = list(chat.herstel(geschiedenis, [{"detail": "'999' niet in bron"}], info=info))
        tekst = "".join(e["delta"] for e in events if e["type"] == "tekst")
        klaar = next(e for e in events if e["type"] == "klaar")
        self.assertIn("100 mg", tekst)
        self.assertTrue(klaar["controle"]["ok"])

    def test_zachte_achtergrond_brief_en_triage_vangnet(self):
        extra, vragen = rodevlaggen.triage_vangnet("Beste dokter, ik heb sinds vanochtend hoofdpijn. Geen koorts.")
        self.assertEqual(extra, [])
        self.assertTrue(any("Hoofdpijn" in v for v in vragen))
        # Koorts was al ontkend, dus hp_nek_koorts staat niet meer bij uit_te_vragen
        self.assertFalse(any("Nekstijfheid of koorts" in v for v in vragen))

        extra_mastoid, _ = rodevlaggen.triage_vangnet("Kind met oorpijn en zwelling achter het oor.")
        self.assertTrue(any(v["niveau"] == "consult nodig" for v in extra_mastoid))

        # Verwijsbrief in chat slaat NHG-zoekopdracht over en controleert streng tegen alleen het gesprek
        notities = "Schrijf een verwijsbrief voor de cardioloog: man 62 jr, inspanningsgebonden pijn, RR 148/88, gebruikt amlodipine 5 mg."
        with mock.patch.object(chat, "_zoek") as m_zoek, \
             mock.patch.object(llm, "stream", return_value=iter([
                 "Vraagstelling: beoordeling.\nAnamnese: man 62 jaar met inspanningsgebonden pijn.\n"
                 "Onderzoek: RR 148/88.\nMedicatie: amlodipine 5 mg.\nAllergieën: niet vermeld."
             ])):
            res_ok = chat.beantwoord_volledig([{"role": "user", "content": notities}])
        m_zoek.assert_not_called()
        self.assertEqual(res_ok["bronnen"], [])
        self.assertTrue(res_ok["controle"]["ok"])

        with mock.patch.object(llm, "stream", return_value=iter([
            "Onderzoek: RR 120/80 en gebruikt metoprolol 50 mg."
        ])):
            res_fout = chat.beantwoord_volledig([{"role": "user", "content": notities}])
        self.assertFalse(res_fout["controle"]["ok"])

    def test_harnas_verbeteringen_v2(self):
        # 1. Rode vlag drukkend gevoel op mijn borst -> spoed
        vlaggen = rodevlaggen.zoek("Ik heb sinds een uur een drukkend gevoel op mijn borst dat naar mijn linkerarm trekt.")
        self.assertTrue(any(v["id"] == "abcde_c_borst" and v["niveau"] == "spoed" for v in vlaggen))

        # 2. Verificatie: 'vermeden', ', maar gecontra-indiceerd', opsommingsnummers, geplakte tabelkop
        self.assertEqual(
            verificatie.contra_indicaties("NSAIDs zoals ibuprofen moeten worden vermeden bij apixaban.", "Patiënt gebruikt apixaban"),
            [],
        )
        self.assertEqual(
            verificatie.contra_indicaties("Nitrofurantoïne is 1e keus, maar gecontra-indiceerd vanaf 36 weken.", "Vrouw 38 weken zwanger"),
            [],
        )
        # Wel nog steeds blokkeren bij positief advies in de vervolgbijzin
        self.assertTrue(
            verificatie.contra_indicaties("Vermijd ibuprofen, maar geef nitrofurantoïne.", "Vrouw 38 weken zwanger")
        )
        self.assertEqual(
            verificatie.controleer("1. Bel 112.\n2. Wacht niet.\n3. Niet zelf rijden.", "Bel 112. Wacht niet.", ""),
            [],
        )
        # Geplakte tabelkop 'PneumonieVolwassenen, kinderen' mag 200 mg niet als kinderdosis markeren
        bron_tabel = "PneumonieVolwassenen, kinderen vanaf 8 jaar: doxycycline dag 1 200 mg, daarna 1 dd 100 mg."
        self.assertEqual(
            verificatie.dosis_context("Geef doxycycline dag 1 200 mg.", bron_tabel, "Volwassen man van 45 jaar."),
            [],
        )

        # 3. dosering_per_kg vermeldt ook ml/dag
        dos = rekentools.voer_uit("dosering_per_kg", {"gewicht_kg": 16, "mg_per_kg_per_dag": 40, "doses_per_dag": 3, "concentratie_mg_per_ml": 50})
        self.assertIn("12.8 ml/dag", dos["uitkomst"])
        self.assertEqual(dos["ml_per_dag"], 12.8)

        # 4. Stream-filter stript meegekopieerde <bericht>-tags (ook over chunk-grenzen heen)
        schoon = "".join(chat._strip_bericht_tags(["<ber", "icht>\nGeachte collega,\n</ber", "icht>"]))
        self.assertEqual(schoon.strip(), "Geachte collega,")

        # 5. Diversificatie in kennis.zoek: max 2 fragmenten per NHG-Standaard
        fake = kennis.Bronnen.__new__(kennis.Bronnen)
        fake.fragmenten = [
            {"standaard": "NHG-Standaard A"},
            {"standaard": "NHG-Standaard A"},
            {"standaard": "NHG-Standaard A"},
            {"standaard": "NHG-Standaard B"},
            {"standaard": "NHG-Standaard B"},
        ]
        div = fake._diversifieer_standaarden([0, 1, 2, 3, 4], k=4, soorten=kennis.NHG, max_per_std=2)
        self.assertEqual(div[:4], [0, 1, 3, 4])


class TestVerbeterronde(unittest.TestCase):
    """Tests voor: nieuwe rode vlaggen, merge-diversificatie, alarmcontrole, onbekende middelen, retry, auto-herstel, token."""

    def test_nieuwe_rode_vlaggen_en_geen_vals_alarm(self):
        def ids(t):
            return {v["id"] for v in rodevlaggen.zoek(t)}
        self.assertIn("abcde_e_scrotum_torsio", ids("Zoon heeft plotseling heftige pijn in zijn balzak"))
        self.assertIn("abcde_c_eug_bloedverlies", ids("Ik ben 7 weken zwanger, heb buikpijn en bloedverlies en ben duizelig"))
        self.assertIn("abcde_d_psychose_gevaar", ids("Hij hoort stemmen en is agressief"))
        self.assertIn("abcde_d_psychose", ids("Hij hoort stemmen in zijn hoofd"))
        self.assertNotIn("abcde_c_eug_bloedverlies", ids("Geen hevig bloedverlies"))
        self.assertNotIn("abcde_e_scrotum_torsio", ids("Pijn in de balzak sinds weken"))
        niveaus = {r["id"]: r["niveau"] for r in rodevlaggen.REGELS_ITEMS}
        self.assertEqual(niveaus["abcde_e_scrotum_torsio"], "spoed")
        # nieuwe regels zijn concept: nog niet door een arts gecontroleerd
        for r in rodevlaggen.REGELS_ITEMS:
            if r["id"] in ("abcde_e_scrotum_torsio", "abcde_c_eug_bloedverlies", "abcde_d_psychose", "abcde_d_psychose_gevaar"):
                self.assertFalse(r["gecontroleerd"])

    def test_merge_hits_dedupliceert_en_sorteert_op_bronrang(self):
        def hit(id_, std, soort, score):
            return ({"id": id_, "standaard": std, "soort": soort, "tekst": "x"}, score, "trefwoord")
        eerste = [hit("u1", "UWI", "NHG-Standaard", 9), hit("f1", "FK", "Farmacotherapeutisch Kompas", 20)]
        tweede = [hit("u1", "UWI", "NHG-Standaard", 12), hit("u2", "UWI", "NHG-Standaard", 8)]
        merged = taken._merge_hits(eerste, tweede)
        self.assertEqual([f["id"] for f, _, _ in merged], ["u1", "u2", "f1"])
        self.assertEqual(merged[0][1], 12)  # hoogste score bij dubbel fragment

    def test_alarmsignaal_genoemd_en_onbekend_middel(self):
        spoed = [{"niveau": "spoed", "label": "pijn op de borst"}]
        self.assertTrue(verificatie.alarmsignaal_genoemd("Geef maagtabletten.", spoed))
        self.assertEqual(verificatie.alarmsignaal_genoemd("Dit is spoed: bel 112.", spoed), [])
        self.assertEqual(verificatie.alarmsignaal_genoemd("Geef maagtabletten.", [{"niveau": "consult nodig", "label": "x"}]), [])
        gemist = verificatie.onbekende_middelen("Start nirmatrelvir 300 mg.", "Bronnen: paracetamol 500 mg", "")
        self.assertEqual([p["type"] for p in gemist], ["onbekend middel"])
        self.assertEqual(verificatie.onbekende_middelen("Geef paracetamol 500 mg.", "paracetamol 500 mg", ""), [])
        self.assertEqual(verificatie.onbekende_middelen("Start nirmatrelvir 300 mg.", "nirmatrelvir 300 mg", ""), [])

    def test_llm_retry_alleen_bij_verbindingsfout(self):
        ok = mock.MagicMock()
        ok.__enter__.return_value = io.BytesIO(b'{"choices": [{"message": {"content": "hoi"}}]}')
        ok.__exit__.return_value = False
        refused = urllib.error.URLError(ConnectionRefusedError())
        with mock.patch.object(llm._OPENER, "open", side_effect=[refused, ok]) as m, mock.patch.object(llm.time, "sleep"):
            self.assertEqual(llm.chat([{"role": "user", "content": "x"}]), "hoi")
        self.assertEqual(m.call_count, 2)
        # een time-out wordt niet opnieuw geprobeerd (zou de wachttijd verdubbelen) en geeft een nette fout
        with mock.patch.object(llm._OPENER, "open", side_effect=TimeoutError()) as m:
            with self.assertRaises(RuntimeError) as cm:
                llm.chat([{"role": "user", "content": "x"}], timeout=7)
        self.assertEqual(m.call_count, 1)
        self.assertIn("7 s", str(cm.exception))

    def _fake_hit(self):
        frag = {"id": "t1", "standaard": "NHG-Standaard Test", "onderwerp": "Pijn", "soort": "NHG-Standaard",
                "versie": "2024", "url": None, "tekst": "Geef paracetamol bij pijn. Vermijd NSAID bij antistolling."}
        return [(frag, 5.0, "trefwoord")]

    def test_chat_herschrijft_automatisch_bij_harde_fout(self):
        gesprek = [{"role": "user", "content": "Man gebruikt apixaban en heeft pijn in de knie. Wat adviseer je?"}]
        eerste = iter(["Geef ibuprofen voor de pijn."])
        tweede = iter(["Geef paracetamol bij pijn [B1]."])
        with mock.patch.object(chat, "_zoek", return_value=self._fake_hit()), \
             mock.patch.object(llm, "stream", side_effect=[eerste, tweede]) as m:
            events = list(chat.beantwoord(gesprek))
        types = [e["type"] for e in events]
        self.assertIn("vervang", types)
        klaar = events[-1]
        self.assertTrue(klaar["auto_herstel"])
        self.assertTrue(klaar["controle"]["ok"], klaar["controle"])
        self.assertEqual(m.call_count, 2)
        feedback = m.call_args_list[1].args[0][-1]["content"]
        self.assertIn("ibuprofen", feedback)
        self.assertTrue(any(x["stap"] == "automatisch herschreven" for x in klaar["stappen"]))

    def test_chat_herschrijft_niet_bij_zachte_fout(self):
        gesprek = [{"role": "user", "content": "Man met pijn in de knie. Wat adviseer je?"}]
        with mock.patch.object(chat, "_zoek", return_value=self._fake_hit()), \
             mock.patch.object(llm, "stream", side_effect=[iter(["Geef 999 mg paracetamol [B1]."])]) as m:
            events = list(chat.beantwoord(gesprek))
        self.assertEqual(m.call_count, 1)
        self.assertNotIn("vervang", [e["type"] for e in events])
        self.assertFalse(events[-1]["auto_herstel"])
        self.assertFalse(events[-1]["controle"]["ok"])  # waarschuwing blijft staan

    def test_chat_eist_spoed_in_antwoord_bij_spoedvlag(self):
        gesprek = [{"role": "user", "content": "Ik heb een drukkend gevoel op mijn borst met uitstraling naar mijn linkerarm. Maagtabletten?"}]
        with mock.patch.object(chat, "_zoek", return_value=self._fake_hit()), \
             mock.patch.object(llm, "stream", side_effect=[iter(["Neem maagtabletten bij pijn."]),
                                                            iter(["Dit is een spoedsituatie: bel direct 112."])]):
            events = list(chat.beantwoord(gesprek))
        self.assertTrue(events[-1]["auto_herstel"])
        self.assertTrue(events[-1]["controle"]["ok"], events[-1]["controle"])

    def test_toegangstoken_via_cookie(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        srv.token = "geheim-token"
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            basis = f"http://127.0.0.1:{srv.server_address[1]}"
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(basis + "/", timeout=5)
            self.assertEqual(cm.exception.code, 401)
            cm.exception.close()
            with urllib.request.urlopen(basis + "/?token=geheim-token", timeout=5) as r:
                self.assertEqual(r.status, 200)
                cookie = r.headers["Set-Cookie"].split(";")[0]
            with mock.patch.object(taken, "vraag", return_value={"ok": True}):
                req = urllib.request.Request(basis + "/api/vraag", data=b'{"vraag": "hoi"}',
                                             headers={"Content-Type": "application/json"})
                with self.assertRaises(urllib.error.HTTPError) as cm2:
                    urllib.request.urlopen(req, timeout=5)
                self.assertEqual(cm2.exception.code, 401)
                cm2.exception.close()
                req = urllib.request.Request(basis + "/api/vraag", data=b'{"vraag": "hoi"}',
                                             headers={"Content-Type": "application/json", "Cookie": cookie})
                with urllib.request.urlopen(req, timeout=5) as r:
                    self.assertEqual(r.status, 200)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_bm25_inverted_index_geeft_zelfde_scores_als_volledige_scan(self):
        b = kennis.Bronnen([ROOT / "kennis" / "nhg.json"])
        scores = b._bm25("cystitis nitrofurantoine dosering")
        self.assertEqual(len(scores), len(b.fragmenten))
        beste = max(scores, key=scores.get)
        self.assertGreater(scores[beste], 0)
        deel = b._bm25("cystitis nitrofurantoine dosering", indices=[beste])
        self.assertAlmostEqual(deel[beste], scores[beste])


class TestAppServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.srv.server_address[1]
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def _req(self, pad, data=None, headers=None):
        raw = json.dumps(data).encode("utf-8") if isinstance(data, dict) else data
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{pad}", data=raw,
                                     headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8")
            e.close()
            return e.code, body

    def test_get_met_queryparameter(self):
        status, body = self._req("/?foo=1")
        self.assertEqual(status, 200)
        self.assertIn("HuisartsChat", body)
        status_test, _ = self._req("/test")
        self.assertEqual(status_test, 404)

    def test_cross_origin_geweigerd(self):
        status, _ = self._req("/api/vraag", {"vraag": "hoi"}, headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)

    def test_lan_host_toegestaan_maar_extern_geweigerd(self):
        orig = getattr(self.srv, "toegestane_hosts", None)
        try:
            self.srv.toegestane_hosts = set(llm.LOKALE_HOSTS) | {"192.168.1.133"}
            with mock.patch.object(taken, "vraag", return_value={"ok": True}):
                status_ok, _ = self._req(
                    "/api/vraag",
                    {"vraag": "hoi"},
                    headers={"Host": "192.168.1.133:8765", "Origin": "http://192.168.1.133:8765"},
                )
            self.assertEqual(status_ok, 200)
            status_fout, _ = self._req(
                "/api/vraag",
                {"vraag": "hoi"},
                headers={"Host": "192.168.1.133:8765", "Origin": "https://evil.example"},
            )
            self.assertEqual(status_fout, 403)
        finally:
            if orig is None and hasattr(self.srv, "toegestane_hosts"):
                delattr(self.srv, "toegestane_hosts")
            elif orig is not None:
                self.srv.toegestane_hosts = orig

    def test_ongeldige_invoer_geeft_400(self):
        status1, _ = self._req("/api/chat", b"{kapot")
        self.assertEqual(status1, 400)
        status2, _ = self._req("/api/chat", {"berichten": []})
        self.assertEqual(status2, 400)
        status3, _ = self._req("/api/vraag", {})
        self.assertEqual(status3, 400)

    def test_denken_per_request_zonder_globale_mutatie(self):
        orig = llm.DENKEN
        try:
            llm.DENKEN = "none"
            with mock.patch.object(taken, "vraag", return_value={"ok": True}) as m:
                status, _ = self._req("/api/vraag", {"vraag": "test", "denken": ""})
            self.assertEqual(status, 200)
            self.assertEqual(m.call_args.kwargs["denken"], "")
            self.assertEqual(llm.DENKEN, "none")
        finally:
            llm.DENKEN = orig


if __name__ == "__main__":
    unittest.main()
