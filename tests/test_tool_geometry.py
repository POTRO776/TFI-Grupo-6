import json
import unittest
from unittest.mock import patch

from tools.drainage import analyze_drainage_network
from tools.land_cover import classify_land_cover_ai
from tools.single_date_classifier import classify_single_date


class ToolGeometryTests(unittest.TestCase):
    bbox = [-62.8, -30.7, -62.5, -30.5]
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

    def test_land_cover_tool_passes_active_geometry(self):
        tool_input = f"2021 | {json.dumps(self.bbox)} | auto | {json.dumps(self.geometry)}"

        with patch("tools.land_cover.classify_with_esa_worldcover", return_value={"status": "success"}) as classify:
            classify_land_cover_ai(tool_input)

        self.assertEqual(classify.call_args.kwargs["bbox"], self.bbox)
        self.assertEqual(classify.call_args.kwargs["selection_geometry"], self.geometry)

    def test_single_date_tool_passes_active_geometry(self):
        tool_input = f"TEST_SCENE | {json.dumps(self.bbox)} | {json.dumps(self.geometry)}"

        with patch("tools.single_date_classifier.fetch_and_classify_real_scene", return_value={"status": "success"}) as classify:
            classify_single_date(tool_input)

        self.assertEqual(classify.call_args.kwargs["item_id"], "TEST_SCENE")
        self.assertEqual(classify.call_args.kwargs["bbox"], self.bbox)
        self.assertEqual(classify.call_args.kwargs["selection_geometry"], self.geometry)

    def test_drainage_tool_passes_active_geometry(self):
        tool_input = f"{json.dumps(self.bbox)} | {json.dumps(self.geometry)}"

        with patch("tools.drainage.analyze_drainage_and_slope", return_value={"status": "success"}) as analyze:
            analyze_drainage_network(tool_input)

        self.assertEqual(analyze.call_args.kwargs["bbox"], self.bbox)
        self.assertEqual(analyze.call_args.kwargs["selection_geometry"], self.geometry)


if __name__ == "__main__":
    unittest.main()
