#!/usr/bin/env python3
"""Annotate ZED datasets with multi-class YOLO segmentation labels."""

from __future__ import annotations

import argparse
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterable

try:
    from scripts import dataset_annotator
    from scripts.dataset_annotator import AnnotatorError
except ModuleNotFoundError:  # Direct execution from scripts/.
    import dataset_annotator  # type: ignore[no-redef]
    from dataset_annotator import AnnotatorError  # type: ignore[no-redef]


DEFAULT_CLASSES = ["nakaaze", "person", "obstacle"]
MAX_INSTANCES = 256


def validate_instances(value: Any, class_count: int) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_INSTANCES:
        raise AnnotatorError(f"instancesは1～{MAX_INSTANCES}件にしてください")
    result = []
    identifiers: set[str] = set()
    for index, raw in enumerate(value):
        if not isinstance(raw, dict):
            raise AnnotatorError(f"instances[{index}]はオブジェクトにしてください")
        identifier = raw.get("id")
        if not isinstance(identifier, str) or not identifier.strip() or len(identifier) > 100:
            raise AnnotatorError(f"instances[{index}].idが不正です")
        if identifier in identifiers:
            raise AnnotatorError("instance idが重複しています")
        identifiers.add(identifier)
        class_id = raw.get("class_id")
        if not isinstance(class_id, int) or isinstance(class_id, bool):
            raise AnnotatorError(f"instances[{index}].class_idは整数にしてください")
        if not 0 <= class_id < class_count:
            raise AnnotatorError(f"instances[{index}].class_idがクラス範囲外です")
        polygon = dataset_annotator.validate_polygon(raw.get("polygon"))
        edit = raw.get("edit")
        if class_id == 0 and isinstance(edit, dict) and edit.get("tool") == "bund_boundary":
            bund_edit = dataset_annotator.validate_edit_state(edit)
            bund_edit["tool"] = "bund_boundary"
            edit = bund_edit
        else:
            edit = {"tool": "polygon", "points": polygon}
        result.append({
            "id": identifier,
            "class_id": class_id,
            "polygon": polygon,
            "edit": edit,
        })
    return result


class MulticlassSegAnnotator(dataset_annotator.DatasetAnnotator):
    """Dataset annotator supporting multiple classes and instances per image."""

    def _read_classes(self) -> list[str]:
        classes = super()._read_classes()
        # Old nakaaze-only datasets remain immediately usable by the successor UI.
        if classes == ["nakaaze"]:
            return list(DEFAULT_CLASSES)
        return classes

    def _status_from_disk(self, row: dict[str, str]) -> str:
        path = self.label_path(row)
        sidecar = self.sidecar_path(row["image_id"])
        if sidecar.is_file():
            try:
                value = json.loads(sidecar.read_text(encoding="utf-8"))
                if isinstance(value, dict) and value.get("version") == 2:
                    status = value.get("status")
                    if status in dataset_annotator.ANNOTATION_STATUSES:
                        return status
            except (OSError, json.JSONDecodeError):
                pass
        if not path.is_file():
            return "unannotated"
        try:
            return "positive" if path.read_text(encoding="utf-8").strip() else "empty"
        except OSError as exc:
            raise AnnotatorError(f"ラベルを読み込めません: {path.name}") from exc

    def _label_instances(self, row: dict[str, str]) -> list[dict[str, Any]]:
        path = self.label_path(row)
        if not path.is_file():
            return []
        try:
            lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
        except OSError as exc:
            raise AnnotatorError(f"ラベルを読み込めません: {path.name}") from exc
        result = []
        for index, line in enumerate(line for line in lines if line):
            parts = line.split()
            if len(parts) < 7 or len(parts) % 2 == 0:
                raise AnnotatorError(f"YOLO-segラベルの形式が不正です: {path.name}:{index + 1}")
            try:
                class_id = int(parts[0])
                values = [float(value) for value in parts[1:]]
            except ValueError as exc:
                raise AnnotatorError(f"YOLO-segラベルの値が不正です: {path.name}:{index + 1}") from exc
            if not 0 <= class_id < len(self.classes):
                raise AnnotatorError(f"クラスIDが範囲外です: {path.name}:{index + 1}")
            polygon = dataset_annotator.validate_polygon([
                [values[position], values[position + 1]]
                for position in range(0, len(values), 2)
            ])
            result.append({
                "id": f"label-{index + 1}",
                "class_id": class_id,
                "polygon": polygon,
                "edit": {"tool": "polygon", "points": polygon},
            })
        return result

    def annotation(self, image_id: str) -> dict[str, Any]:
        row = self._row(image_id)
        instances = self._label_instances(row)
        sidecar = self.sidecar_path(image_id)
        if sidecar.is_file():
            try:
                content = json.loads(sidecar.read_text(encoding="utf-8"))
                if isinstance(content, dict) and content.get("version") == 2:
                    stored = content.get("instances")
                    if isinstance(stored, list):
                        instances = validate_instances(stored, len(self.classes)) if stored else []
                elif isinstance(content, dict) and content.get("edit") and instances:
                    # Preserve editability of labels made by dataset_annotator.py.
                    instances[0]["edit"] = {
                        **content["edit"], "tool": "bund_boundary"
                    }
            except (OSError, json.JSONDecodeError, AnnotatorError):
                pass
        return {
            "image_id": image_id,
            "status": self.status_by_id[image_id],
            "classes": self.classes,
            "instances": instances,
        }

    def save_positive(self, image_id: str, body: Any) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise AnnotatorError("JSONオブジェクトを送信してください")
        instances = validate_instances(body.get("instances"), len(self.classes))
        row = self._row(image_id)
        lines = []
        for instance in instances:
            coordinates = " ".join(
                f"{coordinate:.6f}"
                for point in instance["polygon"] for coordinate in point
            )
            lines.append(f"{instance['class_id']} {coordinates}")
        sidecar = {
            "version": 2,
            "image_id": image_id,
            "status": "positive",
            "classes": self.classes,
            "instances": instances,
        }
        with self._write_lock:
            dataset_annotator._atomic_write(
                self.label_path(row), ("\n".join(lines) + "\n").encode("utf-8")
            )
            dataset_annotator._atomic_write(
                self.sidecar_path(image_id),
                (json.dumps(sidecar, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
            )
            self.status_by_id[image_id] = "positive"
        return {"ok": True, "status": "positive"}

    def save_empty(self, image_id: str) -> dict[str, Any]:
        row = self._row(image_id)
        sidecar = {
            "version": 2,
            "image_id": image_id,
            "status": "empty",
            "classes": self.classes,
            "instances": [],
        }
        with self._write_lock:
            dataset_annotator._atomic_write(self.label_path(row), b"")
            dataset_annotator._atomic_write(
                self.sidecar_path(image_id),
                (json.dumps(sidecar, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
            )
            self.status_by_id[image_id] = "empty"
        return {"ok": True, "status": "empty"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="完成済みZEDデータセットへ複数クラスのYOLO-segラベルを作成します"
    )
    parser.add_argument("dataset_dir", help="metadata/manifest.csvを含むデータセット")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8768)
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    try:
        if args.port not in range(1, 65536):
            raise AnnotatorError("portは1～65535にしてください")
        application = MulticlassSegAnnotator(Path(args.dataset_dir))
        ui_root = Path(__file__).resolve().parent.parent / "multiclass_annotator_ui"
        missing = [name for name in ("index.html", "app.js", "style.css") if not (ui_root / name).is_file()]
        if missing:
            raise AnnotatorError(f"アノテーターUIファイルがありません: {missing}")
        server = ThreadingHTTPServer(
            (args.host, args.port), dataset_annotator.make_handler(application, ui_root)
        )
        print(f"データセット: {application.root}")
        print(f"画像: {len(application.rows)}枚")
        print("クラス: " + ", ".join(
            f"{index} = {name}" for index, name in enumerate(application.classes)
        ))
        if application.classes == DEFAULT_CLASSES:
            config_classes = dataset_annotator.DatasetAnnotator._read_classes(application)
            if config_classes == ["nakaaze"]:
                print(
                    "注意: 旧nakaaze専用データセットです。person/obstacleを保存する前に、"
                    "学習用YAMLのnamesも3クラスへ更新してください。"
                )
        print(f"マルチクラスアノテーター: http://{args.host}:{args.port}")
        print("終了するにはCtrl-Cを押してください")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
        return 0
    except (AnnotatorError, dataset_annotator.dataset_viewer.ViewerError, OSError) as exc:
        print(f"エラー: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
