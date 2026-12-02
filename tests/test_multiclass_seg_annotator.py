import csv
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from scripts import multiclass_seg_annotator


FIELDS = [
    "sample_order", "image_id", "session_id", "site_id", "increment_group",
    "actual_frame_index", "left_path", "right_path", "depth_path",
]


class MulticlassSegAnnotatorTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "dataset"
        (self.root / "metadata").mkdir(parents=True)
        (self.root / "metadata" / "dataset.yaml").write_text(
            "labels:\n  classes:\n    - nakaaze\n    - person\n    - obstacle\n",
            encoding="utf-8",
        )
        image_id = "20260806_120000_000001"
        directory = "site01_add001"
        for root_name in ("images", "right", "depth", "labels"):
            (self.root / root_name / directory).mkdir(parents=True)
        left = f"images/{directory}/{image_id}.jpg"
        right = f"right/{directory}/{image_id}.jpg"
        depth = f"depth/{directory}/{image_id}.png"
        Image.new("RGB", (32, 18), (40, 50, 60)).save(self.root / left)
        Image.new("RGB", (32, 18), (60, 50, 40)).save(self.root / right)
        Image.new("I;16", (32, 18), 1000).save(self.root / depth)
        with (self.root / "metadata" / "manifest.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerow({
                "sample_order": "1", "image_id": image_id,
                "session_id": "20260806_120000", "site_id": "site01",
                "increment_group": "add_0001", "actual_frame_index": "1",
                "left_path": left, "right_path": right, "depth_path": depth,
            })
        self.image_id = image_id
        self.application = multiclass_seg_annotator.MulticlassSegAnnotator(self.root)

    def tearDown(self):
        self.temporary.cleanup()

    @staticmethod
    def instances():
        return [
            {
                "id": "bund-1", "class_id": 0,
                "polygon": [[0.2, 0.2], [0.8, 0.2], [0.9, 1.0], [0.1, 1.0]],
                "edit": {
                    "tool": "bund_boundary", "mode": "line",
                    "left_points": [[0.2, 0.2], [0.1, 1.0]],
                    "right_points": [[0.8, 0.2], [0.9, 1.0]],
                    "far_end": {"mode": "image_boundary", "points": []},
                },
            },
            {
                "id": "person-1", "class_id": 1,
                "polygon": [[0.4, 0.2], [0.55, 0.2], [0.58, 0.8], [0.42, 0.8]],
                "edit": {"tool": "polygon", "points": [[0.4, 0.2], [0.55, 0.2], [0.58, 0.8], [0.42, 0.8]]},
            },
            {
                "id": "obstacle-1", "class_id": 2,
                "polygon": [[0.05, 0.6], [0.2, 0.6], [0.2, 0.85], [0.05, 0.85]],
                "edit": {"tool": "polygon", "points": [[0.05, 0.6], [0.2, 0.6], [0.2, 0.85], [0.05, 0.85]]},
            },
        ]

    def test_multiclass_round_trip(self):
        result = self.application.save_positive(
            self.image_id, {"instances": self.instances()}
        )
        self.assertEqual(result["status"], "positive")
        row = self.application.row_by_id[self.image_id]
        lines = self.application.label_path(row).read_text(encoding="utf-8").splitlines()
        self.assertEqual([line.split()[0] for line in lines], ["0", "1", "2"])
        annotation = self.application.annotation(self.image_id)
        self.assertEqual([item["class_id"] for item in annotation["instances"]], [0, 1, 2])
        self.assertEqual(annotation["instances"][0]["edit"]["tool"], "bund_boundary")
        sidecar = json.loads(self.application.sidecar_path(self.image_id).read_text(encoding="utf-8"))
        self.assertEqual(sidecar["version"], 2)

    def test_reads_existing_nakaaze_label_and_legacy_sidecar(self):
        row = self.application.row_by_id[self.image_id]
        self.application.label_path(row).write_text(
            "0 0.200000 0.200000 0.800000 0.200000 0.900000 1.000000 0.100000 1.000000\n",
            encoding="utf-8",
        )
        self.application.sidecar_path(self.image_id).parent.mkdir(parents=True)
        self.application.sidecar_path(self.image_id).write_text(json.dumps({
            "version": 1, "edit": {
                "mode": "line", "left_points": [[0.2, 0.2], [0.1, 1.0]],
                "right_points": [[0.8, 0.2], [0.9, 1.0]],
                "far_end": {"mode": "image_boundary", "points": []},
            },
        }), encoding="utf-8")
        application = multiclass_seg_annotator.MulticlassSegAnnotator(self.root)
        annotation = application.annotation(self.image_id)
        self.assertEqual(len(annotation["instances"]), 1)
        self.assertEqual(annotation["instances"][0]["edit"]["tool"], "bund_boundary")

    def test_empty_and_invalid_class(self):
        self.application.save_empty(self.image_id)
        self.assertEqual(self.application.annotation(self.image_id)["instances"], [])
        self.assertEqual(self.application.annotation(self.image_id)["status"], "empty")
        invalid = self.instances()
        invalid[0]["class_id"] = 3
        with self.assertRaises(multiclass_seg_annotator.AnnotatorError):
            self.application.save_positive(self.image_id, {"instances": invalid})

    def test_nakaaze_only_dataset_gets_successor_defaults(self):
        (self.root / "metadata" / "dataset.yaml").write_text(
            "labels:\n  classes:\n    - nakaaze\n", encoding="utf-8"
        )
        application = multiclass_seg_annotator.MulticlassSegAnnotator(self.root)
        self.assertEqual(application.classes, ["nakaaze", "person", "obstacle"])


if __name__ == "__main__":
    unittest.main()
