#!/usr/bin/env python3
"""Export rectified SVO2 images to constant-frame-rate H.264 MP4."""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


class ExportError(RuntimeError):
    pass


def frame_range(total, fps, start, end):
    if total <= 0 or not math.isfinite(fps) or fps <= 0:
        raise ExportError("SVOのフレーム数またはFPSが不正です")
    if not math.isfinite(start) or start < 0:
        raise ExportError("開始秒は0以上の有限値にしてください")
    if end is not None and (not math.isfinite(end) or end <= start):
        raise ExportError("終了秒は開始秒より大きい有限値にしてください")
    first = math.ceil(start * fps)
    stop = total if end is None else min(total, math.ceil(end * fps))
    if first >= stop:
        raise ExportError("指定範囲にフレームがありません")
    return first, stop


def open_svo(path):
    try:
        import pyzed.sl as sl
    except ImportError as exc:
        raise ExportError("ZED SDKとPython API (pyzed) をインストールしてください") from exc
    camera = sl.Camera()
    init = sl.InitParameters()
    init.set_from_svo_file(str(path))
    init.svo_real_time_mode = False
    init.depth_mode = sl.DEPTH_MODE.NONE
    status = camera.open(init)
    if status != sl.ERROR_CODE.SUCCESS:
        camera.close()
        raise ExportError(f"SVO2を開けません: {status}")
    return sl, camera


def metadata(path, sl, camera):
    config = camera.get_camera_information().camera_configuration
    fps = float(config.fps)
    count = int(camera.get_svo_number_of_frames())
    frame_range(count, fps, 0, None)
    return dict(path=str(path), size_bytes=path.stat().st_size,
                mtime_ns=path.stat().st_mtime_ns, frame_count=count, fps=fps,
                width=int(config.resolution.width), height=int(config.resolution.height),
                duration_seconds=count / fps, sdk_version=str(sl.Camera.get_sdk_version()))


def write_json(path, data):
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def output_names(view):
    return ["left", "right"] if view == "separate" else [view.replace("-", "_")]


def prepare_output(source, output, overwrite):
    # Never write inside the source session, including through symlinks.
    if output == source.parent or source.parent in output.parents or output in source.parents:
        raise ExportError("出力先に入力セッションまたはその親ディレクトリは指定できません")
    if output.exists():
        if not overwrite:
            raise ExportError(f"出力先は既に存在します。別の --name または --overwrite を指定してください: {output}")
        manifest = output / "export.json"
        try:
            previous = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ExportError("このツールが作成した出力ディレクトリのみ上書きできます") from exc
        if previous.get("tool") != "svo_to_video":
            raise ExportError("このツールが作成した出力ディレクトリのみ上書きできます")
        allowed = {"export.json", "export.json.tmp", "frames.csv", "frames.partial.csv"}
        for name in ("left", "right", "side_by_side"):
            allowed.update({f"{name}.mp4", f"{name}.partial.mp4"})
        children = list(output.iterdir())
        if any(p.name not in allowed or p.is_symlink() or not p.is_file() for p in children):
            raise ExportError("出力先に未知のファイル、ディレクトリ、またはシンボリックリンクがあります")
        for child in children:
            child.unlink()
    else:
        output.mkdir(parents=True)


class Encoder:
    def __init__(self, executable, path, width, height, fps, crf, preset):
        self.log = tempfile.TemporaryFile()
        command = [executable, "-hide_banner", "-loglevel", "error", "-nostdin", "-n",
                   "-f", "rawvideo", "-pix_fmt", "bgra", "-s:v", f"{width}x{height}",
                   "-r", str(fps), "-i", "pipe:0", "-an", "-c:v", "libx264",
                   "-crf", str(crf), "-preset", preset, "-pix_fmt", "yuv420p",
                   "-movflags", "+faststart", str(path)]
        try:
            self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                            stderr=self.log)
        except BaseException:
            self.log.close()
            raise

    def error(self):
        self.log.seek(0)
        return self.log.read().decode("utf-8", errors="replace")[-4000:]

    def write(self, pixels):
        try:
            self.process.stdin.write(pixels.tobytes(order="C"))
        except BrokenPipeError as exc:
            self.process.wait()
            raise ExportError(f"FFmpegへの書き込みに失敗しました: {self.error()}") from exc

    def finish(self):
        try:
            self.process.stdin.close()
        except BrokenPipeError:
            pass
        if self.process.wait() != 0:
            raise ExportError(f"FFmpegが失敗しました: {self.error()}")

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        if self.process.stdin and not self.process.stdin.closed:
            try:
                self.process.stdin.close()
            except BrokenPipeError:
                pass
        self.log.close()


def check_ffmpeg():
    executable = shutil.which("ffmpeg")
    if not executable:
        raise ExportError("ffmpegが見つかりません。H.264 (libx264) 対応のFFmpegをインストールしてください")
    result = subprocess.run([executable, "-hide_banner", "-encoders"], capture_output=True, text=True)
    if result.returncode or "libx264" not in result.stdout:
        raise ExportError("FFmpegのlibx264エンコーダーを利用できません")
    return executable


def export(args, source, sl, camera, info, executable):
    import numpy as np

    first, stop = frame_range(info["frame_count"], info["fps"], args.start_sec, args.end_sec)
    width, height = info["width"], info["height"]
    if width <= 0 or height <= 0 or width % 2 or height % 2:
        raise ExportError("H.264/yuv420p出力には偶数の幅・高さが必要です")
    output = (args.output_dir or source.parent.with_name(source.parent.name + "_exports") / args.name).resolve()
    names = output_names(args.view)
    prepare_output(source, output, args.overwrite)
    record = dict(tool="svo_to_video", status="running", source=info,
                  settings=dict(view=args.view, start_sec=args.start_sec, end_sec=args.end_sec,
                                first_frame=first, stop_frame_exclusive=stop, crf=args.crf,
                                preset=args.preset, fps_mode="constant", rectified=True),
                  videos=[dict(file=f"{name}.mp4", width=width * (2 if args.view == "side-by-side" else 1),
                               height=height, fps=info["fps"]) for name in names],
                  expected_frames=stop-first, written_frames=0)
    encoders = []
    completed = 0
    started = time.monotonic()
    last_report = started
    try:
        write_json(output / "export.json", record)
        for name in names:
            encoders.append(Encoder(executable, output / f"{name}.partial.mp4",
                                    width * (2 if args.view == "side-by-side" else 1), height,
                                    info["fps"], args.crf, args.preset))
        views = ["left", "right"] if args.view in ("separate", "side-by-side") else [args.view]
        mats = {view: sl.Mat() for view in views}
        runtime = sl.RuntimeParameters()
        camera.set_svo_position(first)
        with (output / "frames.partial.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["output_frame_index", "svo_frame_index", "timestamp_ns"])
            for expected in range(first, stop):
                status = camera.grab(runtime)
                if status != sl.ERROR_CODE.SUCCESS:
                    raise ExportError(f"フレーム {expected} の読み出しに失敗しました: {status}")
                actual = int(camera.get_svo_position())
                if actual != expected:
                    raise ExportError(f"フレーム番号が不一致です: expected={expected}, actual={actual}")
                pixels = []
                for view in views:
                    status = camera.retrieve_image(mats[view], getattr(sl.VIEW, view.upper()), sl.MEM.CPU)
                    if status != sl.ERROR_CODE.SUCCESS:
                        raise ExportError(f"フレーム {actual} の {view} 画像取得に失敗しました: {status}")
                    data = mats[view].get_data()
                    if data.shape != (height, width, 4) or data.dtype != np.uint8:
                        raise ExportError("SDK画像のサイズまたはピクセル形式が不正です")
                    pixels.append(data)
                if args.view == "side-by-side":
                    pixels = [np.concatenate(pixels, axis=1)]
                for encoder, data in zip(encoders, pixels):
                    encoder.write(data)
                timestamp = int(camera.get_timestamp(sl.TIME_REFERENCE.IMAGE).get_nanoseconds())
                writer.writerow([completed, actual, timestamp])
                completed += 1
                now = time.monotonic()
                if now - last_report >= args.progress_seconds or completed == stop-first:
                    elapsed = now - started
                    remaining = elapsed / completed * (stop-first-completed)
                    print(f"{completed}/{stop-first} ({completed/(stop-first):.1%}) "
                          f"elapsed={elapsed:.1f}s remaining≈{remaining:.1f}s", flush=True)
                    last_report = now
            handle.flush()
        for encoder in encoders:
            encoder.finish()
        for name in names:
            (output / f"{name}.partial.mp4").replace(output / f"{name}.mp4")
        (output / "frames.partial.csv").replace(output / "frames.csv")
        record.update(status="complete", written_frames=completed, elapsed_seconds=time.monotonic()-started)
        write_json(output / "export.json", record)
    except BaseException as exc:
        record.update(status="interrupted" if isinstance(exc, KeyboardInterrupt) else "failed",
                      written_frames=completed, error=str(exc), elapsed_seconds=time.monotonic()-started)
        write_json(output / "export.json", record)
        raise
    finally:
        for encoder in encoders:
            encoder.close()
    print(f"出力完了: {output}")


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    inspect = sub.add_parser("inspect", help="SVO2の情報を表示（動画は生成しません）")
    inspect.add_argument("input", type=Path)
    command = sub.add_parser("export", help="MP4動画へ変換")
    command.add_argument("input", type=Path)
    command.add_argument("--view", choices=["left", "right", "side-by-side", "separate"], default="left")
    command.add_argument("--start-sec", type=float, default=0)
    command.add_argument("--end-sec", type=float)
    command.add_argument("--name", default="video_v1", help="既定出力先の実行名")
    command.add_argument("--output-dir", type=Path, help="出力先を明示指定（入力セッション内は不可）")
    command.add_argument("--overwrite", action="store_true")
    command.add_argument("--crf", type=int, choices=range(0, 52), default=18, metavar="0..51")
    command.add_argument("--preset", choices=["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"], default="medium")
    command.add_argument("--progress-seconds", type=float, default=5)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    camera = None
    try:
        source = args.input.resolve()
        if not source.is_file() or source.suffix.lower() != ".svo2":
            raise ExportError(f"SVO2ファイルが見つかりません: {source}")
        executable = None
        if args.command == "export":
            if not args.name or args.name in (".", "..") or Path(args.name).name != args.name:
                raise ExportError("--nameには単一のディレクトリ名を指定してください")
            if not math.isfinite(args.progress_seconds) or args.progress_seconds < 0:
                raise ExportError("進捗表示間隔は0以上の有限値にしてください")
            executable = check_ffmpeg()
        sl, camera = open_svo(source)
        info = metadata(source, sl, camera)
        if args.command == "inspect":
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            export(args, source, sl, camera, info, executable)
        return 0
    except KeyboardInterrupt:
        print("変換を中断しました。再実行時は別の --name または --overwrite を指定してください", file=sys.stderr)
        return 130
    except (ExportError, OSError, ImportError) as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 1
    finally:
        if camera is not None:
            camera.close()


if __name__ == "__main__":
    sys.exit(main())
