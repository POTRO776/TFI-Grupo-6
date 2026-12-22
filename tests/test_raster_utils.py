import json
import unittest

import numpy as np
from rasterio.transform import from_origin

from agent.security import validate_tool_execution
from services.raster_utils import (
    align_scl_to_grid,
    area_hectares_for_mask,
    make_selection_mask,
    pixel_area_hectares_by_row,
    valid_sentinel_pixels
)


class RasterSelectionTests(unittest.TestCase):
    def test_projected_cell_area_uses_transform_and_crs_units(self):
        areas = pixel_area_hectares_by_row(
            from_origin(0, 40, 10, 10),
            "EPSG:32720",
            3
        )

        np.testing.assert_allclose(areas, np.full(3, 0.01))

    def test_geographic_cell_area_varies_by_latitude(self):
        areas = pixel_area_hectares_by_row(
            from_origin(0, 60, 0.001, 0.001),
            "EPSG:4326",
            100
        )
        equator_area = pixel_area_hectares_by_row(
            from_origin(0, 0.001, 0.001, 0.001),
            "EPSG:4326",
            1
        )[0]

        self.assertGreater(areas[-1], areas[0])
        self.assertAlmostEqual(equator_area, 1.2309, places=4)
        self.assertTrue(np.all(areas > 0))

    def test_mask_area_weights_each_selected_cell_by_its_row(self):
        mask = np.array([
            [True, False, True],
            [False, True, False]
        ])
        row_areas_ha = np.array([0.01, 0.02])

        self.assertAlmostEqual(area_hectares_for_mask(mask, row_areas_ha), 0.04)

    def test_polygon_mask_includes_pixel_centers_only(self):
        geometry = {
            "type": "Polygon",
            "coordinates": [[
                [0.0, 0.5],
                [0.5, 0.5],
                [0.5, 1.0],
                [0.0, 1.0],
                [0.0, 0.5]
            ]]
        }

        selected = make_selection_mask(
            geometry,
            "EPSG:4326",
            from_origin(0.0, 1.0, 0.1, 0.1),
            (10, 10)
        )

        self.assertEqual(int(selected.sum()), 25)
        self.assertTrue(selected[0, 0])
        self.assertFalse(selected[9, 9])

    def test_polygon_without_pixels_is_rejected(self):
        geometry = {
            "type": "Polygon",
            "coordinates": [[
                [2.0, 2.0],
                [3.0, 2.0],
                [3.0, 3.0],
                [2.0, 3.0],
                [2.0, 2.0]
            ]]
        }

        with self.assertRaisesRegex(ValueError, "no contiene centros de píxel"):
            make_selection_mask(
                geometry,
                "EPSG:4326",
                from_origin(0.0, 1.0, 0.1, 0.1),
                (10, 10)
            )

    def test_scl_is_aligned_to_ten_meter_grid_with_nearest_neighbor(self):
        source = np.array([[4, 8], [5, 9]], dtype=np.uint8)

        aligned = align_scl_to_grid(
            source,
            (4, 4),
            from_origin(0, 40, 20, 20),
            "EPSG:32620",
            from_origin(0, 40, 10, 10),
            "EPSG:32620"
        )

        np.testing.assert_array_equal(
            aligned,
            np.array([
                [4, 4, 8, 8],
                [4, 4, 8, 8],
                [5, 5, 9, 9],
                [5, 5, 9, 9]
            ], dtype=np.uint8)
        )

    def test_sentinel_mask_excludes_clouds_nodata_and_pixels_outside_selection(self):
        scl = np.array([[4, 5, 6, 7, 0, 1, 2, 3, 8, 9, 10, 11]], dtype=np.uint8)
        red = np.ma.array(np.ones(scl.shape, dtype=np.float32), mask=False)
        nir = np.ones(scl.shape, dtype=np.float32)
        selection = np.ones(scl.shape, dtype=bool)

        valid = valid_sentinel_pixels(red, nir, scl, selection)

        np.testing.assert_array_equal(
            valid,
            np.array([[True, True, True, True, False, False, False, False, False, False, False, False]])
        )

        red.mask[0, 2] = True
        nir[0, 3] = 0
        selection[0, 1] = False
        valid = valid_sentinel_pixels(red, nir, scl, selection)

        np.testing.assert_array_equal(
            valid,
            np.array([[True, False, False, False, False, False, False, False, False, False, False, False]])
        )

    def test_bbox_quota_is_still_checked_when_geojson_is_present(self):
        geometry = {
            "type": "Polygon",
            "coordinates": [[
                [-62.8, -30.7],
                [-62.5, -30.7],
                [-62.5, -30.5],
                [-62.8, -30.5],
                [-62.8, -30.7]
            ]]
        }
        tool_input = (
            "2021 | [-62.8, -30.7, -62.5, -30.5] | auto | "
            + json.dumps(geometry)
        )

        allowed, result = validate_tool_execution(
            "clasificador_ia_worldcover",
            tool_input,
            max_area_ha=100.0
        )

        self.assertFalse(allowed)
        self.assertEqual(
            json.loads(result)["tipo_bloqueo"],
            "Cuota de Memoria del Sandbox Excedida (OWASP LLM04)"
        )


if __name__ == "__main__":
    unittest.main()
