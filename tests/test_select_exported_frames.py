import csv
import tempfile
import unittest
from pathlib import Path

from scripts import select_exported_frames as selector


FIELDS = ["sample_order", "image_id", "actual_frame_index", "status", *selector.PATH_FIELDS]


class SelectExportedFramesTests(unittest.TestCase):
    def make_export(self, root: Path) -> Path:
        source = root / "export"
        rows = []
        for frame in (12, 34):
            image_id = f"session_{frame:06d}"
            row = {
                "sample_order": str(len(rows) + 1), "image_id": image_id,
                "actual_frame_index": str(frame), "status": "completed",
            }
            for field in selector.PATH_FIELDS:
                directory = field.removesuffix("_path")
                suffix = ".jpg" if directory in {"left", "right"} else ".png"
                relative = Path(directory) / f"{image_id}{suffix}"
                (source / relative).parent.mkdir(parents=True, exist_ok=True)
                (source / relative).write_bytes(f"{field}-{frame}".encode())
                row[field] = str(relative)
            rows.append(row)
        with (source / "manifest.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        return source

    def test_selects_all_modalities_in_requested_order(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = self.make_export(root)
            fields, rows = selector.read_manifest(source / "manifest.csv")
            selected = selector.select_rows(rows, ["34", "12"], "auto")
            output = root / "selected"
            selector.copy_selection(source, output, selected, fields)
            self.assertEqual(
                [row["actual_frame_index"] for row in selector.read_manifest(output / "manifest.csv")[1]],
                ["34", "12"],
            )
            for row in selected:
                for field in selector.PATH_FIELDS:
                    self.assertEqual((output / row[field]).read_bytes(), (source / row[field]).read_bytes())

    def test_missing_selection_fails_before_copy(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = self.make_export(root)
            rows = selector.read_manifest(source / "manifest.csv")[1]
            with self.assertRaises(selector.SelectionError):
                selector.select_rows(rows, ["999"], "frame")

    def test_inclusive_range_selects_only_exported_frames(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = self.make_export(Path(temporary))
            rows = selector.read_manifest(source / "manifest.csv")[1]
            selected = selector.select_rows(rows, ["000010-000030"], "auto")
            self.assertEqual([row["actual_frame_index"] for row in selected], ["12"])

    def test_overlapping_ranges_do_not_duplicate_rows(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = self.make_export(Path(temporary))
            rows = selector.read_manifest(source / "manifest.csv")[1]
            selected = selector.select_rows(rows, ["10-40", "30-50"], "frame")
            self.assertEqual([row["actual_frame_index"] for row in selected], ["12", "34"])

    def test_reverse_or_empty_range_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = self.make_export(Path(temporary))
            rows = selector.read_manifest(source / "manifest.csv")[1]
            for value in ("40-10", "100-200"):
                with self.subTest(value=value), self.assertRaises(selector.SelectionError):
                    selector.select_rows(rows, [value], "frame")

    def test_existing_destination_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = self.make_export(root)
            fields, rows = selector.read_manifest(source / "manifest.csv")
            output = root / "selected"
            output.mkdir()
            with self.assertRaises(selector.SelectionError):
                selector.copy_selection(source, output, [rows[0]], fields)


if __name__ == "__main__":
    unittest.main()
