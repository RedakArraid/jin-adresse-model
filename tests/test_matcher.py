from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
sys.path.insert(0, str(APP))

from matcher import AddressMatcher


class MatcherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.matcher = AddressMatcher(APP / "model_config.json", "/tmp/does-not-exist-ban.sqlite")

    def score(self, a, b):
        return self.matcher.score(a, b, use_ban=False)

    def test_activity_zone_matches_when_one_address_adds_building_and_units(self):
        simple = "Z.A. LANZELAI 64310 ASCAIN"
        detailed = "ZA Lanzelai - BAT A - N°3 et 4 64310 ASCAIN"
        for left, right in ((simple, detailed), (detailed, simple)):
            with self.subTest(left=left):
                result = self.score(left, right)
                self.assertEqual(result["decision"], "MEME_ADRESSE")
                self.assertEqual(result["decision_reason"], "ZONE_ACTIVITE_COMPATIBLE")
                self.assertGreaterEqual(result["confidence_score"], 95)
                self.assertEqual(result["field_evidence"]["activity_zone"]["status"], "EXACT")
                self.assertEqual(result["field_evidence"]["zone_building"]["status"], "UNKNOWN")
                self.assertEqual(result["field_evidence"]["zone_units"]["status"], "UNKNOWN")
        canonical = self.score(simple, detailed)["canonical_B"]
        self.assertEqual(canonical["number"], "")
        self.assertEqual(canonical["zone_building"], "a")
        self.assertEqual(canonical["zone_units"], "3, 4")

    def test_activity_zone_keeps_explicit_building_units_and_locality_conflicts(self):
        reference = "ZA Lanzelai - BAT A - N°3 et 4 64310 ASCAIN"
        for other, reason in (
            ("ZA Lanzelai - BAT B - N°3 et 4 64310 ASCAIN", "CONFLIT_BATIMENT"),
            ("ZA Lanzelai - BAT A - N°7 64310 ASCAIN", "CONFLIT_NUMEROS_LOCAUX"),
            ("ZA Lizardia 64310 ASCAIN", "CONFLIT_ZONE_ACTIVITE"),
            ("ZA Lanzelai 64200 BIARRITZ", "CONFLIT_CODE_POSTAL"),
        ):
            with self.subTest(other=other):
                result = self.score(reference, other)
                self.assertEqual(result["decision"], "DIFFERENTE")
                self.assertEqual(result["decision_reason"], reason)

    def test_activity_zone_uses_ban_locality_without_a_number_lookup(self):
        matcher = AddressMatcher(APP / "model_config.json")
        geocoder = Mock()
        geocoder.available.return_value = True
        geocoder.resolve_locality.return_value = Mock(
            status="EXACT", similarity=1.0, city_norm="ascain", city_code="64065",
        )
        matcher.ban = matcher.resolver.geocoder = geocoder
        result = matcher.score(
            "Zone d'activités Lanzelai 64310 Ascain",
            "ZA Lanzelai BAT A n°4 et 3 64310 Ascain",
        )
        self.assertEqual(result["decision"], "MEME_ADRESSE")
        self.assertEqual(result["canonical_B"]["zone_units"], "3, 4")
        self.assertEqual(geocoder.resolve_locality.call_count, 2)
        geocoder.lookup.assert_not_called()

    def test_zone_abbreviations_and_complements_match_equally_for_za_zac_and_zi(self):
        for short, long, zone_type in (
            ("Z.A.", "Zone d'activités", "za"),
            ("Z.A.C.", "Zone d'aménagement concerté", "zac"),
            ("Z.I.", "Zone industrielle", "zi"),
        ):
            base = f"{short} Lanzelai 64310 Ascain"
            detailed = f"{long} Lanzelai - Bâtiment A - n°4 et 3 64310 Ascain"
            for left, right in ((base, detailed), (detailed, base)):
                with self.subTest(zone_type=zone_type, left=left):
                    result = self.score(left, right)
                    self.assertEqual(result["decision"], "MEME_ADRESSE")
                    self.assertEqual(result["canonical_A"]["zone_type"], zone_type)
                    self.assertEqual(result["canonical_B"]["zone_type"], zone_type)
                    self.assertEqual(result["field_evidence"]["zone_type"]["status"], "EXACT")
                    self.assertEqual(result["confidence_score"], 99.0)
            conflict = self.score(detailed, detailed.replace("Bâtiment A", "Bâtiment B"))
            self.assertEqual(conflict["decision"], "DIFFERENTE")
            self.assertEqual(conflict["decision_reason"], "CONFLIT_BATIMENT")

    def test_different_explicit_zone_types_do_not_match_over_a_shared_name(self):
        result = self.score("Z.A.C. Lanzelai 64310 Ascain", "Z.I. Lanzelai 64310 Ascain")
        self.assertEqual(result["decision"], "DIFFERENTE")
        self.assertEqual(result["decision_reason"], "CONFLIT_TYPE_ZONE")

    def test_saint_canadet(self):
        r = self.score(
            "370 RTE DE ST CANADET 13100 AIX EN PROVENCE",
            "370 ROUTE DE SAINT-CANADET 13100 AIX-EN-PROVENCE",
        )
        self.assertEqual(r["decision"], "MEME_ADRESSE")
        self.assertGreaterEqual(r["score_final"], 95)

    def test_bv_is_boulevard(self):
        r = self.score(
            "187 bv de pontoise 75015 paris",
            "187 boulevard de pontoise 75015 paris",
        )
        self.assertEqual(r["decision"], "MEME_ADRESSE")
        self.assertGreaterEqual(r["score_final"], 99.0)
        self.assertEqual(r["decision_reason"], "STRUCTURE_IDENTIQUE")
        self.assertEqual(r["parsed_A"]["type_voie"], "boulevard")
        self.assertEqual(r["parsed_A"]["nom_voie"], "de pontoise")

    def test_bvd_is_boulevard(self):
        r = self.score(
            "187 bvd de pontoise 75015 paris",
            "187 boulevard de pontoise 75015 paris",
        )
        self.assertEqual(r["decision"], "MEME_ADRESSE")
        self.assertGreaterEqual(r["score_final"], 99.0)

    def test_exact_structural_rule_does_not_override_suffix_conflict(self):
        r = self.score(
            "187 bis bv de pontoise 75015 paris",
            "187 boulevard de pontoise 75015 paris",
        )
        self.assertEqual(r["decision"], "DIFFERENTE")
        self.assertEqual(r["decision_reason"], "CONFLIT_SUFFIXE_NUMERO")

    def test_explicit_street_type_conflict_rue_vs_boulevard(self):
        r = self.score(
            "187 rue de pontoise 75015 paris",
            "187 boulevard de pontoise 75015 paris",
        )
        self.assertEqual(r["decision"], "DIFFERENTE")
        self.assertEqual(r["decision_reason"], "CONFLIT_TYPE_VOIE")
        self.assertLessEqual(r["score_final"], 8.0)

    def test_explicit_street_type_conflict_route_vs_avenue(self):
        r = self.score(
            "42 route de grenoble 69003 lyon",
            "42 avenue de grenoble 69003 lyon",
        )
        self.assertEqual(r["decision"], "DIFFERENTE")
        self.assertEqual(r["decision_reason"], "CONFLIT_TYPE_VOIE")

    def test_near_street_typo_requires_review(self):
        r = self.score(
            "12 avenue jean jaures 75019 paris",
            "12 avenue jean jauresx 75019 paris",
        )
        self.assertEqual(r["decision"], "A_CONTROLER")
        self.assertEqual(r["decision_reason"], "NOM_VOIE_PROCHE_NON_IDENTIQUE")
        self.assertLessEqual(r["score_final"], 89.0)

    def test_bld_is_boulevard(self):
        r = self.score(
            "187 bld de pontoise 75015 paris",
            "187 boulevard de pontoise 75015 paris",
        )
        self.assertEqual(r["decision"], "MEME_ADRESSE")
        self.assertGreaterEqual(r["score_final"], 99.0)
        self.assertEqual(r["parsed_A"]["type_voie"], "boulevard")

    def test_city_name_inside_street_no_false_positive(self):
        r = self.score("10 rue de Paris 75001 Paris", "10 rue de Lyon 75001 Paris")
        self.assertEqual(r["parsed_A"]["nom_voie"], "de paris")
        self.assertEqual(r["decision"], "DIFFERENTE")
        self.assertLessEqual(r["score_final"], 15)

    def test_large_house_number_conflict(self):
        r = self.score("1 rue A 75001 Paris", "999 rue A 75001 Paris")
        self.assertEqual(r["decision"], "DIFFERENTE")
        self.assertEqual(r["decision_reason"], "CONFLIT_NUMERO")
        self.assertLessEqual(r["score_final"], 4)

    def test_adjacent_house_number_conflict(self):
        r = self.score("25 boulevard Voltaire 75011 Paris", "26 boulevard Voltaire 75011 Paris")
        self.assertEqual(r["decision"], "DIFFERENTE")
        self.assertEqual(r["decision_reason"], "CONFLIT_NUMERO")

    def test_house_number_range_endpoint_and_optional_particles_match(self):
        r = self.score(
            "15-17 RUE DE LA CENSE BIZET 51130 BLANCS COTEAUX",
            "15 RUE CENSE BIZET 51130 BLANCS COTEAUX",
        )
        self.assertEqual(r["decision"], "MEME_ADRESSE")
        self.assertEqual(r["decision_reason"], "STRUCTURE_IDENTIQUE")
        self.assertEqual(r["field_evidence"]["number"]["status"], "NORMALIZED_EXACT")
        self.assertEqual(r["field_evidence"]["street_name"]["status"], "NORMALIZED_EXACT")

    def test_house_number_range_other_endpoint_matches(self):
        r = self.score(
            "17 RUE CENSE BIZET 51130 BLANCS COTEAUX",
            "15-17 RUE DE LA CENSE BIZET 51130 BLANCS COTEAUX",
        )
        self.assertEqual(r["decision"], "MEME_ADRESSE")

    def test_internal_street_particle_is_not_silently_removed(self):
        r = self.score(
            "15 RUE JEAN LE BON 51130 BLANCS COTEAUX",
            "15 RUE JEAN BON 51130 BLANCS COTEAUX",
        )
        self.assertNotEqual(r["decision_reason"], "STRUCTURE_IDENTIQUE")

    def test_house_number_inside_range_requires_review(self):
        r = self.score(
            "15-17 RUE DE LA CENSE BIZET 51130 BLANCS COTEAUX",
            "16 RUE CENSE BIZET 51130 BLANCS COTEAUX",
        )
        self.assertEqual(r["decision"], "A_CONTROLER")
        self.assertEqual(r["decision_reason"], "NUMERO_DANS_PLAGE_A_CONTROLER")

    def test_house_number_outside_range_is_different(self):
        r = self.score(
            "15-17 RUE DE LA CENSE BIZET 51130 BLANCS COTEAUX",
            "18 RUE CENSE BIZET 51130 BLANCS COTEAUX",
        )
        self.assertEqual(r["decision"], "DIFFERENTE")
        self.assertEqual(r["decision_reason"], "CONFLIT_NUMERO")

    def test_suffix_missing_conflict(self):
        r = self.score("14 rue Victor Hugo 92110 Clichy", "14 bis rue Victor Hugo 92110 Clichy")
        self.assertEqual(r["decision"], "DIFFERENTE")
        self.assertEqual(r["decision_reason"], "CONFLIT_SUFFIXE_NUMERO")

    def test_suffix_value_conflict(self):
        r = self.score("14 bis rue Victor Hugo 92110 Clichy", "14 ter rue Victor Hugo 92110 Clichy")
        self.assertEqual(r["decision"], "DIFFERENTE")

    def test_postcode_conflict(self):
        r = self.score("25 boulevard Voltaire 75011 Paris", "25 boulevard Voltaire 69003 Lyon")
        self.assertEqual(r["decision"], "DIFFERENTE")
        self.assertEqual(r["decision_reason"], "CONFLIT_CODE_POSTAL")

    def test_city_conflict_same_postcode(self):
        r = self.score("10 rue Victor Hugo 75001 Paris", "10 rue Victor Hugo 75001 Lyon")
        self.assertEqual(r["decision"], "DIFFERENTE")
        self.assertEqual(r["decision_reason"], "CONFLIT_COMMUNE")

    def test_different_street_same_core(self):
        r = self.score("5 rue de Brest 29000 Quimper", "5 rue de Lorient 29000 Quimper")
        self.assertEqual(r["decision"], "DIFFERENTE")
        self.assertEqual(r["decision_reason"], "CONFLIT_NOM_VOIE")

    def test_near_homonym_is_not_automatic_match(self):
        r = self.score("12 avenue Victor Hugo 75015 Paris", "12 avenue Victor Huguet 75015 Paris")
        self.assertNotEqual(r["decision"], "MEME_ADRESSE")

    def test_unknown_city_same_address(self):
        r = self.score("12 R DE LA GARE 47200 MARMANDE", "12 rue de la Gare 47200 Marmande")
        self.assertEqual(r["parsed_A"]["ville_norm"], "marmande")
        self.assertEqual(r["decision"], "MEME_ADRESSE")

    def test_unknown_city_different_street(self):
        r = self.score("12 rue de la Gare 47200 Marmande", "12 rue Pasteur 47200 Marmande")
        self.assertEqual(r["decision"], "DIFFERENTE")

    def test_missing_postcode_does_not_force_city_conflict(self):
        r = self.score("12 rue Victor Hugo Paris", "12 rue Victor Hugo 75015 Paris")
        self.assertIn(r["decision"], {"MEME_ADRESSE", "A_CONTROLER"})

    def test_raw_model_score_is_exposed_for_audit(self):
        r = self.score("1 rue A 75001 Paris", "999 rue A 75001 Paris")
        self.assertIn("raw_model_score", r)
        self.assertGreaterEqual(r["raw_model_score"], r["score_final"])


if __name__ == "__main__":
    unittest.main()
