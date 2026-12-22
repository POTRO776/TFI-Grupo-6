import tempfile
import unittest
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin

from services.urbanization_analysis import (
    analyze_urbanization_raster,
    compare_urbanization_masks,
    compare_urbanization_sources,
    urbanization_results_csv,
)


class UrbanizationAnalysisTests(unittest.TestCase):
    def test_analysis_separates_built_up_and_non_built_up_and_groups_diagonal_pixels(self):
        data = np.array([
            [7, 9, 7, 9],
            [9, 7, 9, 9],
            [9, 9, 9, 7],
        ], dtype=np.uint8)
        valid = np.ones(data.shape, dtype=bool)
        row_areas = np.array([1.0, 2.0, 3.0])

        result = analyze_urbanization_raster(
            data,
            valid,
            built_up_code=7,
            row_areas_ha=row_areas,
            raster_transform=from_origin(-63.0, -30.0, 0.001, 0.001),
            raster_crs="EPSG:4326",
            grid_size=2,
        )

        self.assertEqual(result["construida_ha"], 7.0)
        self.assertEqual(result["no_construida_ha"], 17.0)
        self.assertAlmostEqual(result["porcentaje_construido"], 29.17)
        self.assertEqual(result["manchas_conectadas"], 2)
        self.assertEqual(result["mancha_mayor_ha"], 4.0)
        self.assertEqual(result["manchas"][0]["pixeles"], 3)
        self.assertEqual(len(result["cuadricula"]["sectores"]), 4)
        self.assertIn("relativa", result["nota_cuadricula"])

    def test_comparison_maps_new_and_lost_urban_cells_on_shared_area(self):
        transform = from_origin(500000, 6000100, 10, 10)
        profile = {
            "driver": "GTiff",
            "height": 2,
            "width": 3,
            "count": 1,
            "dtype": "uint8",
            "crs": "EPSG:32720",
            "transform": transform,
            "nodata": 255,
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            earlier_path = Path(temp_dir) / "earlier.tif"
            later_path = Path(temp_dir) / "later.tif"
            output_path = Path(temp_dir) / "changes.tif"
            with rasterio.open(earlier_path, "w", **profile) as earlier:
                earlier.write(np.array([[0, 0, 1], [255, 1, 1]], dtype=np.uint8), 1)
            with rasterio.open(later_path, "w", **profile) as later:
                later.write(np.array([[1, 0, 1], [255, 0, 1]], dtype=np.uint8), 1)

            result = compare_urbanization_masks(
                str(earlier_path),
                str(later_path),
                "2017",
                "2023",
                str(output_path),
            )
            with rasterio.open(output_path) as changes:
                change_data = changes.read(1)
            self.assertTrue(Path(result["overlay_generado"]).exists())

        self.assertEqual(result["nueva_urbanizacion_ha"], 0.01)
        self.assertEqual(result["urbanizacion_perdida_ha"], 0.01)
        self.assertEqual(result["crecimiento_neto_ha"], 0.0)
        self.assertEqual(result["superficie_comun_ha"], 0.05)
        self.assertEqual(int(np.count_nonzero(change_data == 1)), 1)
        self.assertEqual(int(np.count_nonzero(change_data == 2)), 1)
        self.assertEqual(int(np.count_nonzero(change_data == 255)), 1)

    def test_source_comparison_reports_agreement_and_disagreement_on_common_area(self):
        profile = {
            "driver": "GTiff",
            "height": 2,
            "width": 3,
            "count": 1,
            "dtype": "uint8",
            "crs": "EPSG:32720",
            "transform": from_origin(500000, 6000100, 10, 10),
            "nodata": 255,
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            esa_path = Path(temp_dir) / "esa.tif"
            esri_path = Path(temp_dir) / "esri.tif"
            output_path = Path(temp_dir) / "comparison.tif"
            with rasterio.open(esa_path, "w", **profile) as esa:
                esa.write(np.array([[0, 1, 1], [0, 255, 1]], dtype=np.uint8), 1)
            with rasterio.open(esri_path, "w", **profile) as esri:
                esri.write(np.array([[0, 0, 1], [1, 1, 255]], dtype=np.uint8), 1)

            result = compare_urbanization_sources(
                str(esa_path),
                str(esri_path),
                str(output_path),
            )
            with rasterio.open(output_path) as comparison:
                categories = comparison.read(1)

            self.assertTrue(Path(result["overlay_generado"]).exists())
            self.assertEqual(result["superficie_comun_ha"], 0.04)
            self.assertEqual(result["ambas_no_construido_ha"], 0.01)
            self.assertEqual(result["ambas_construido_ha"], 0.01)
            self.assertEqual(result["solo_esa_ha"], 0.01)
            self.assertEqual(result["solo_esri_ha"], 0.01)
            self.assertEqual(result["solo_esa_pct"], 25.0)
            self.assertEqual(result["solo_esri_pct"], 25.0)
            self.assertEqual(int(np.count_nonzero(categories == 255)), 2)

    def test_source_comparison_aligns_different_pixel_sizes(self):
        esa_profile = {
            "driver": "GTiff",
            "height": 2,
            "width": 2,
            "count": 1,
            "dtype": "uint8",
            "crs": "EPSG:32720",
            "transform": from_origin(500000, 6000020, 10, 10),
            "nodata": 255,
        }
        esri_profile = {
            **esa_profile,
            "height": 1,
            "width": 1,
            "transform": from_origin(500000, 6000020, 20, 20),
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            esa_path = Path(temp_dir) / "esa.tif"
            esri_path = Path(temp_dir) / "esri.tif"
            output_path = Path(temp_dir) / "comparison.tif"
            with rasterio.open(esa_path, "w", **esa_profile) as esa:
                esa.write(np.ones((2, 2), dtype=np.uint8), 1)
            with rasterio.open(esri_path, "w", **esri_profile) as esri:
                esri.write(np.ones((1, 1), dtype=np.uint8), 1)

            result = compare_urbanization_sources(
                str(esa_path),
                str(esri_path),
                str(output_path),
            )

        self.assertEqual(result["celdas_comunes"], 4)
        self.assertEqual(result["ambas_construido_ha"], 0.04)
        self.assertEqual(result["solo_esa_ha"], 0.0)
        self.assertEqual(result["solo_esri_ha"], 0.0)

    def test_csv_export_includes_summary_grid_and_temporal_change(self):
        results = {
            "2023": {
                "coleccion_stac": "io-lulc-annual-v02",
                "analisis_urbanizacion": {
                    "superficie_analizada_ha": 10.0,
                    "construida_ha": 3.0,
                    "porcentaje_construido": 30.0,
                    "celdas_construidas": 3,
                    "no_construida_ha": 7.0,
                    "porcentaje_no_construido": 70.0,
                    "manchas_conectadas": 0,
                    "mancha_mayor_ha": 0.0,
                    "manchas": [],
                    "cuadricula": {"sectores": []},
                },
            }
        }
        temporal_change = {
            "año_inicial": "2017",
            "año_final": "2023",
            "superficie_comun_ha": 10.0,
            "construida_inicial_ha": 2.0,
            "construida_final_ha": 3.0,
            "crecimiento_neto_ha": 1.0,
            "nueva_urbanizacion_ha": 1.5,
            "urbanizacion_perdida_ha": 0.5,
            "nueva_urbanizacion_pct": 15.0,
            "urbanizacion_perdida_pct": 5.0,
        }

        content = urbanization_results_csv(results, temporal_change)

        self.assertIn("construida,3.0,30.0,3", content)
        self.assertIn("crecimiento_neto_ha,1.0", content)


if __name__ == "__main__":
    unittest.main()
