"""Video exporter tests; real FFmpeg integration runs when installed."""
import csv
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    "svo_to_video", Path(__file__).resolve().parents[1] / "scripts" / "svo_to_video.py")
video = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(video)


class RangeTests(unittest.TestCase):
    def test_half_open_range(self):
        self.assertEqual(video.frame_range(300, 30, 1, 2), (30, 60))
        self.assertEqual(video.frame_range(300, 30, 0.01, 0.05), (1, 2))
        self.assertEqual(video.frame_range(300, 30, 9, 50), (270, 300))

    def test_invalid_ranges(self):
        for start, end in [(-1, None), (2, 1), (10, None), (float("nan"), None), (0, float("inf"))]:
            with self.subTest(start=start, end=end), self.assertRaises(video.ExportError):
                video.frame_range(300, 30, start, end)


class OutputTests(unittest.TestCase):
    def test_source_and_parent_protection(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "session" / "recording.svo2"
            for output in (source.parent, source.parent / "video", source.parent.parent):
                with self.assertRaises(video.ExportError):
                    video.prepare_output(source, output, True)

    def test_overwrite_requires_owned_output_and_preserves_unknown_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "session" / "recording.svo2"
            output = root / "exports"
            video.prepare_output(source, output, False)
            with self.assertRaises(video.ExportError):
                video.prepare_output(source, output, False)
            with self.assertRaises(video.ExportError):
                video.prepare_output(source, output, True)
            video.write_json(output / "export.json", {"tool": "svo_to_video"})
            (output / "important.txt").write_text("preserve")
            with self.assertRaises(video.ExportError):
                video.prepare_output(source, output, True)
            self.assertEqual((output / "important.txt").read_text(), "preserve")
            (output / "important.txt").unlink()
            (output / "left.partial.mp4").write_bytes(b"partial")
            video.prepare_output(source, output, True)
            self.assertEqual(list(output.iterdir()), [])


class FakeCamera:
    def __init__(self, fail_at=None):
        self.position = -1
        self.fail_at = fail_at

    def set_svo_position(self, index):
        self.position = index - 1

    def grab(self, runtime):
        self.position += 1
        return 1 if self.position == self.fail_at else 0

    def get_svo_position(self):
        return self.position

    def retrieve_image(self, mat, view, memory):
        import numpy as np
        mat.get_data = lambda: np.full((2, 4, 4), self.position + view, dtype=np.uint8)
        return 0

    def get_timestamp(self, reference):
        return SimpleNamespace(get_nanoseconds=lambda: 1000000000 + self.position * 100000000)


class FakeEncoder:
    instances = []

    def __init__(self, executable, path, width, height, fps, crf, preset):
        self.path = path
        self.path.write_bytes(b"partial")
        self.frames = []
        self.closed = False
        self.instances.append(self)

    def write(self, data):
        self.frames.append(data.copy())

    def finish(self):
        self.path.write_bytes(b"finished")

    def close(self):
        self.closed = True


class ExportTests(unittest.TestCase):
    def run_export(self, root, view, fail_at=None):
        source = root / "session" / "recording.svo2"
        args = video.build_parser().parse_args([
            "export", str(source), "--view", view, "--start-sec", "0.1", "--end-sec", "0.3"])
        sl = SimpleNamespace(Mat=SimpleNamespace, RuntimeParameters=SimpleNamespace,
                             ERROR_CODE=SimpleNamespace(SUCCESS=0),
                             VIEW=SimpleNamespace(LEFT=0, RIGHT=100),
                             MEM=SimpleNamespace(CPU=0), TIME_REFERENCE=SimpleNamespace(IMAGE=0))
        info = dict(frame_count=10, fps=10, width=4, height=2)
        FakeEncoder.instances = []
        with patch.object(video, "Encoder", FakeEncoder):
            video.export(args, source, sl, FakeCamera(fail_at), info, "ffmpeg")

    def test_views_and_manifest_synchronization(self):
        for view in ("left", "right", "separate", "side-by-side"):
            with self.subTest(view=view), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self.run_export(root, view)
                output = root / "session_exports" / "video_v1"
                record = json.loads((output / "export.json").read_text())
                self.assertEqual(record["status"], "complete")
                self.assertEqual(record["written_frames"], 2)
                with (output / "frames.csv").open() as handle:
                    rows = list(csv.DictReader(handle))
                self.assertEqual([row["svo_frame_index"] for row in rows], ["1", "2"])
                self.assertEqual([row["output_frame_index"] for row in rows], ["0", "1"])
                self.assertEqual(rows[0]["timestamp_ns"], "1100000000")
                for encoder in FakeEncoder.instances:
                    self.assertTrue(encoder.closed)
                    self.assertEqual(len(encoder.frames), 2)
                if view == "side-by-side":
                    frame = FakeEncoder.instances[0].frames[0]
                    self.assertEqual(frame.shape, (2, 8, 4))
                    self.assertEqual(int(frame[0, 0, 0]), 1)
                    self.assertEqual(int(frame[0, 4, 0]), 101)
                if view == "separate":
                    self.assertEqual(len(FakeEncoder.instances), 2)
                    self.assertEqual(int(FakeEncoder.instances[1].frames[0][0, 0, 0]), 101)
                self.assertFalse(list(output.glob("*.partial.*")))

    def test_failed_read_never_publishes_complete_video(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(video.ExportError):
                self.run_export(root, "separate", fail_at=2)
            output = root / "session_exports" / "video_v1"
            record = json.loads((output / "export.json").read_text())
            self.assertEqual(record["status"], "failed")
            self.assertEqual(record["written_frames"], 1)
            self.assertFalse((output / "left.mp4").exists())
            self.assertFalse((output / "frames.csv").exists())
            self.assertTrue(all(encoder.closed for encoder in FakeEncoder.instances))


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg/ffprobe required")
class FFmpegTests(unittest.TestCase):
    def test_encode_real_mp4(self):
        import numpy as np
        executable = video.check_ffmpeg()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.mp4"
            encoder = video.Encoder(executable, path, 16, 16, 10, 18, "ultrafast")
            try:
                for _ in range(3):
                    encoder.write(np.zeros((16, 16, 4), dtype=np.uint8))
                encoder.finish()
            finally:
                encoder.close()
            result = subprocess.run([
                "ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
                "-show_entries", "stream=codec_name,width,height,nb_read_frames,r_frame_rate",
                "-of", "json", str(path)], check=True, capture_output=True, text=True)
            stream = json.loads(result.stdout)["streams"][0]
            self.assertEqual(stream["codec_name"], "h264")
            self.assertEqual((stream["width"], stream["height"]), (16, 16))
            self.assertEqual(stream["nb_read_frames"], "3")
            self.assertEqual(stream["r_frame_rate"], "10/1")


if __name__ == "__main__":
    unittest.main()
