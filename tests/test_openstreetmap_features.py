import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

from shapely.geometry import LineString

from services.openstreetmap_features import (
    OpenStreetMapError,
    _line_length_km,
    _parse_osm_features,
    _validated_bbox,
    fetch_osm_features,
)


class _FakeResponse:
    def __init__(self, content):
        self.content = content

    def __enter__(self):
        return self

    def __exit__(self, *_exc_info):
        return False

    def read(self, size):
        return self.content[:size]


class OpenStreetMapBuildingTests(unittest.TestCase):
    def test_building_ways_are_clipped_to_the_selected_polygon(self):
        payload = {
            "osm3s": {"timestamp_osm_base": "2026-11-14T00:00:00Z"},
            "elements": [
                {
                    "type": "way",
                    "id": 12,
                    "tags": {"building": "house", "name": "Casa", "building:levels": "2"},
                    "geometry": [
                        {"lon": 0.1, "lat": 0.1},
                        {"lon": 0.6, "lat": 0.1},
                        {"lon": 0.6, "lat": 0.6},
                        {"lon": 0.1, "lat": 0.6},
                        {"lon": 0.1, "lat": 0.1},
                    ],
                },
                {
                    "type": "way",
                    "id": 13,
                    "tags": {"building": "yes"},
                    "geometry": [
                        {"lon": 2.0, "lat": 2.0},
                        {"lon": 2.1, "lat": 2.0},
                        {"lon": 2.1, "lat": 2.1},
                        {"lon": 2.0, "lat": 2.1},
                        {"lon": 2.0, "lat": 2.0},
                    ],
                },
                {"type": "way", "id": 14, "tags": {"highway": "residential"}, "geometry": []},
            ],
        }
        selection = {
            "type": "Polygon",
            "coordinates": [[[0, 0], [0.5, 0], [0.5, 0.5], [0, 0.5], [0, 0]]],
        }

        result = _parse_osm_features(payload, selection)

        self.assertEqual(result["building_count"], 1)
        self.assertEqual(result["building_types"], {"house": 1})
        self.assertEqual(result["osm_timestamp"], "2026-11-14T00:00:00Z")
        feature = result["buildings"]["features"][0]
        self.assertEqual(feature["properties"]["name"], "Casa")
        self.assertEqual(feature["geometry"]["type"], "Polygon")

    def test_bbox_validation_rejects_invalid_and_oversized_areas(self):
        with self.assertRaises(ValueError):
            _validated_bbox([0, 0, 0, 0])
        with self.assertRaises(ValueError):
            _validated_bbox([-1, -1, 1, 1])

    def test_overpass_remark_is_reported_as_an_error(self):
        with self.assertRaises(OpenStreetMapError):
            _parse_osm_features({"remark": "query timed out", "elements": []})

    def test_roads_use_explicit_highway_and_surface_tags(self):
        payload = {
            "elements": [
                {
                    "type": "way",
                    "id": 21,
                    "tags": {"highway": "motorway", "surface": "asphalt"},
                    "geometry": [{"lon": 0.1, "lat": 0.1}, {"lon": 0.9, "lat": 0.9}],
                },
                {
                    "type": "way",
                    "id": 22,
                    "tags": {"highway": "track"},
                    "geometry": [{"lon": 0.1, "lat": 0.2}, {"lon": 0.9, "lat": 0.2}],
                },
            ],
        }
        selection = {
            "type": "Polygon",
            "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]],
        }

        result = _parse_osm_features(payload, selection)

        self.assertEqual(result["road_count"], 2)
        self.assertEqual(result["road_types"], {"Autopista": 1, "Camino rural (track)": 1})
        roads_by_id = {
            feature["properties"]["osm_id"]: feature["properties"]
            for feature in result["roads"]["features"]
        }
        self.assertEqual(roads_by_id["21"]["road_type"], "Autopista")
        self.assertEqual(roads_by_id["21"]["surface_status"], "Pavimentada (etiqueta explícita)")
        self.assertGreater(roads_by_id["21"]["length_km"], 120.0)
        self.assertEqual(roads_by_id["22"]["road_type"], "Camino rural (track)")
        self.assertEqual(roads_by_id["22"]["surface_status"], "Superficie no especificada")
        self.assertAlmostEqual(
            result["road_length_by_surface"]["Superficie no especificada"],
            roads_by_id["22"]["length_km"],
            delta=0.001,
        )

    def test_geographic_line_length_uses_geodesic_distance(self):
        length_km = _line_length_km(LineString([(0, 0), (1, 0)]))

        self.assertAlmostEqual(length_km, 111.195, delta=0.01)

    def test_road_length_is_calculated_after_clipping_to_selected_polygon(self):
        result = _parse_osm_features(
            {
                "elements": [{
                    "type": "way",
                    "id": 31,
                    "tags": {"highway": "residential"},
                    "geometry": [
                        {"lon": -0.5, "lat": 0.5},
                        {"lon": 1.5, "lat": 0.5},
                    ],
                }],
            },
            {
                "type": "Polygon",
                "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]],
            },
        )

        self.assertAlmostEqual(result["road_length_km"], 111.195, delta=0.02)
        coordinates = result["roads"]["features"][0]["geometry"]["coordinates"]
        self.assertAlmostEqual(coordinates[0][0], 0.0)
        self.assertAlmostEqual(coordinates[-1][0], 1.0)

    def test_overpass_request_includes_both_feature_types_and_is_form_encoded(self):
        response = _FakeResponse(json.dumps({"elements": []}).encode("utf-8"))
        with patch("services.openstreetmap_features.urlopen", return_value=response) as urlopen_mock:
            result = fetch_osm_features([0, 0, 0.01, 0.01])

        request = urlopen_mock.call_args.args[0]
        query = parse_qs(request.data.decode("utf-8"))["data"][0]
        self.assertIn('way["building"]', query)
        self.assertIn('way["highway"]', query)
        self.assertEqual(result["building_count"], 0)
        self.assertEqual(result["road_count"], 0)


if __name__ == "__main__":
    unittest.main()
