import tempfile
import unittest
from pathlib import Path

from services.urbanization_report import build_urbanization_report_html


class UrbanizationReportTests(unittest.TestCase):
    def test_report_contains_analysis_maps_and_escapes_external_values(self):
        result = {
            "modelo": "Esri <script>alert(1)</script>",
            "año_referencia": "2023",
            "coleccion_stac": "io-lulc-annual-v02",
            "crs_raster": "EPSG:32720",
            "area_celda_min_m2": 100.0,
            "area_celda_max_m2": 100.0,
            "analisis_urbanizacion": {
                "superficie_analizada_ha": 5.0,
                "construida_ha": 1.0,
                "porcentaje_construido": 20.0,
                "no_construida_ha": 4.0,
                "porcentaje_no_construido": 80.0,
                "celdas_construidas": 100,
                "manchas_conectadas": 3,
                "mancha_mayor_ha": 0.7,
            },
        }
        osm_features = {
            "building_count": 10,
            "road_count": 2,
            "road_length_km": 1.5,
            "road_types": {"Calle residencial": 2},
            "road_length_by_type": {"Calle residencial": 1.5},
            "surface_types": {"Superficie no especificada": 2},
            "road_length_by_surface": {"Superficie no especificada": 1.5},
            "osm_timestamp": "2026-11-16T00:00:00Z",
            "attribution": "© OpenStreetMap contributors (ODbL)",
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            map_path = Path(temp_dir) / "urban.png"
            map_path.write_bytes(b"\x89PNG\r\n\x1a\n")
            report = build_urbanization_report_html(
                result,
                [-64.5, -31.2, -64.4, -31.1],
                geometry={"type": "Polygon"},
                osm_features=osm_features,
                map_overlays={"Clasificación urbana": str(map_path)},
            )

        self.assertIn("Informe de análisis urbano", report)
        self.assertIn("Calle residencial", report)
        self.assertIn("1.5", report)
        self.assertIn("data:image/png;base64,", report)
        self.assertNotIn("<script>alert(1)</script>", report)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", report)


if __name__ == "__main__":
    unittest.main()
