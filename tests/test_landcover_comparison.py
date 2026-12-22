import unittest

from services.landcover_comparison import compare_landcover_classes, summarize_urbanization


class LandCoverComparisonTests(unittest.TestCase):
    def test_comparison_groups_split_esa_classes_and_reports_deltas(self):
        esa_result = {
            "coberturas": {
                "10": {"codigo": 10, "hectareas": 131.4, "porcentaje": 47.26, "pixeles": 17899},
                "20": {"codigo": 20, "hectareas": 130.8, "porcentaje": 47.04, "pixeles": 17813},
                "30": {"codigo": 30, "hectareas": 12.2, "porcentaje": 4.39, "pixeles": 1662},
                "50": {"codigo": 50, "hectareas": 3.5, "porcentaje": 1.26, "pixeles": 479},
            }
        }
        esri_result = {
            "coberturas": {
                "2": {"codigo": 2, "hectareas": 24.4, "porcentaje": 8.79, "pixeles": 2442},
                "11": {"codigo": 11, "hectareas": 223.2, "porcentaje": 80.3, "pixeles": 22320},
                "7": {"codigo": 7, "hectareas": 30.4, "porcentaje": 10.92, "pixeles": 3035},
            }
        }

        comparison = compare_landcover_classes(esa_result, esri_result)
        by_category = {row["categoria"]: row for row in comparison}

        self.assertAlmostEqual(by_category["Árboles"]["diferencia_hectareas"], 107.0)
        self.assertAlmostEqual(by_category["Árboles"]["diferencia_porcentual"], 38.47)
        self.assertAlmostEqual(
            by_category["Pastizal y matorral / Rangeland"]["esa_hectareas"],
            143.0
        )
        self.assertAlmostEqual(
            by_category["Pastizal y matorral / Rangeland"]["diferencia_hectareas"],
            -80.2
        )
        self.assertNotIn("Agua", by_category)

    def test_wetlands_note_warns_that_classes_are_not_equivalent(self):
        esa_result = {
            "coberturas": {
                "90": {"codigo": 90, "hectareas": 5.0, "porcentaje": 2.0, "pixeles": 10}
            }
        }
        esri_result = {
            "coberturas": {
                "4": {"codigo": 4, "hectareas": 20.0, "porcentaje": 8.0, "pixeles": 40}
            }
        }

        comparison = compare_landcover_classes(esa_result, esri_result)

        self.assertEqual(len(comparison), 1)
        self.assertIn("No son categorías equivalentes", comparison[0]["nota"])

    def test_urbanization_summary_uses_each_collection_built_up_code(self):
        esa_result = {
            "coleccion_stac": "esa-worldcover",
            "coberturas": {
                "50": {"codigo": 50, "hectareas": 3.5, "porcentaje": 1.26, "pixeles": 479}
            }
        }
        esri_result = {
            "coleccion_stac": "io-lulc-annual-v02",
            "coberturas": {
                "7": {"codigo": 7, "hectareas": 30.4, "porcentaje": 10.92, "pixeles": 3035}
            }
        }

        self.assertEqual(
            summarize_urbanization(esa_result),
            {"hectareas": 3.5, "porcentaje": 1.26, "pixeles": 479}
        )
        self.assertEqual(
            summarize_urbanization(esri_result),
            {"hectareas": 30.4, "porcentaje": 10.92, "pixeles": 3035}
        )

    def test_urbanization_summary_rejects_unknown_collection(self):
        with self.assertRaisesRegex(ValueError, "No hay una clase urbana conocida"):
            summarize_urbanization({"coleccion_stac": "other", "coberturas": {}})

    def test_urbanization_summary_returns_zero_when_built_up_class_is_absent(self):
        result = {
            "coleccion_stac": "esa-worldcover",
            "coberturas": {
                "10": {"codigo": 10, "hectareas": 10.0, "porcentaje": 100.0, "pixeles": 100}
            }
        }

        self.assertEqual(
            summarize_urbanization(result),
            {"hectareas": 0, "porcentaje": 0, "pixeles": 0}
        )


if __name__ == "__main__":
    unittest.main()
