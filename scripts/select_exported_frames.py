#!/usr/bin/env python3
"""Copy synchronized modalities for selected rows of an extractor manifest."""

from __future__ import annotations

import argparse
import csv
import re
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path


PATH_FIELDS = ("left_path", "right_path", "depth_path", "depth_preview_path")
FRAME_SELECTOR = re.compile(r"^(\d+)(?:\s*-\s*(\d+))?$")


class SelectionError(RuntimeError):
    """Expected user-facing failure."""


def read_selections(path: Path) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise SelectionError(f"選択リストを読み込めません: {path}: {exc}") from exc
    values = []
    for line in lines:
        value = line.split("#", 1)[0].strip()
        if value:
            values.append(value)
    if not values:
        raise SelectionError("選択リストが空です")
    duplicates = sorted(value for value, count in Counter(values).items() if count > 1)
    if duplicates:
        raise SelectionError(f"選択リストに重複があります: {', '.join(duplicates)}")
    return values


def read_manifest(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    try:
        with path.open(newline="", encoding="utf-8") as stream:
            reader = csv.DictReader(stream)
            fields = reader.fieldnames or []
            required = {"image_id", "actual_frame_index", "status", *PATH_FIELDS}
            missing = required - set(fields)
            if missing:
                raise SelectionError(
                    f"manifestに必要な列がありません: {', '.join(sorted(missing))}"
                )
            return fields, list(reader)
    except OSError as exc:
        raise SelectionError(f"manifestを読み込めません: {path}: {exc}") from exc


def select_rows(
    rows: list[dict[str, str]], values: list[str], key: str
) -> list[dict[str, str]]:
    if key == "auto":
        frame_like = [FRAME_SELECTOR.fullmatch(value) is not None for value in values]
        if any(frame_like) and not all(frame_like):
            raise SelectionError(
                "autoではフレーム指定とimage IDを混在できません。--keyを指定してください"
            )
        key = "frame" if all(frame_like) else "image-id"

    field = "actual_frame_index" if key == "frame" else "image_id"
    by_value: dict[str, dict[str, str]] = {}
    for row in rows:
        row_value = str(int(row[field])) if key == "frame" else row[field]
        if row_value in by_value:
            raise SelectionError(f"manifest内で{field}が重複しています: {row_value}")
        by_value[row_value] = row

    selected: list[dict[str, str]] = []
    selected_ids: set[str] = set()
    if key == "frame":
        frame_rows = sorted(rows, key=lambda row: int(row["actual_frame_index"]))
        for value in values:
            match = FRAME_SELECTOR.fullmatch(value)
            if match is None:
                raise SelectionError(f"不正なフレーム指定です: {value}")
            first = int(match.group(1))
            last_text = match.group(2)
            if last_text is None:
                matches = [by_value.get(str(first))]
            else:
                last = int(last_text)
                if first > last:
                    raise SelectionError(f"範囲の開始が終了より大きいです: {value}")
                matches = [
                    row for row in frame_rows
                    if first <= int(row["actual_frame_index"]) <= last
                ]
            matches = [row for row in matches if row is not None]
            if not matches:
                raise SelectionError(f"manifestに該当するフレームがありません: {value}")
            for row in matches:
                if row["image_id"] not in selected_ids:
                    selected.append(dict(row))
                    selected_ids.add(row["image_id"])
    else:
        missing = [value for value in values if value not in by_value]
        if missing:
            raise SelectionError(f"manifestに存在しない選択があります: {', '.join(missing)}")
        selected = [dict(by_value[value]) for value in values]
    incomplete = [row["image_id"] for row in selected if row["status"] != "completed"]
    if incomplete:
        raise SelectionError(f"抽出未完了の画像があります: {', '.join(incomplete)}")
    return selected


def copy_selection(source: Path, destination: Path, selected: list[dict[str, str]],
                   fields: list[str]) -> None:
    if destination.exists():
        raise SelectionError(f"出力先がすでに存在します: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{destination.name}.", dir=destination.parent))
    try:
        for order, row in enumerate(selected, 1):
            row["sample_order"] = str(order)
            for field in PATH_FIELDS:
                relative_text = row[field]
                if not relative_text:
                    raise SelectionError(f"{row['image_id']} の {field} が空です")
                relative = Path(relative_text)
                if relative.is_absolute() or ".." in relative.parts:
                    raise SelectionError(f"安全でない相対パスです: {relative_text}")
                source_file = source / relative
                if not source_file.is_file():
                    raise SelectionError(f"ファイルがありません: {source_file}")
                target = staging / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_file, target)

        with (staging / "manifest.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(selected)
        staging.rename(destination)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="抽出済みmanifestからLeft/Right/Depthをフレーム単位でまとめてコピーします"
    )
    parser.add_argument("source_export", type=Path, help="manifest.csvを含む抽出済みディレクトリ")
    parser.add_argument(
        "selection_file", type=Path,
        help="フレーム番号、包含範囲（001000-003000）、またはimage IDのリスト",
    )
    parser.add_argument("output_dir", type=Path, help="新規作成する出力ディレクトリ")
    parser.add_argument(
        "--key", choices=("auto", "frame", "image-id"), default="auto",
        help="選択値の種類（既定: 数字のみならframe、それ以外はimage-id）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        source = args.source_export.resolve()
        destination = args.output_dir.resolve()
        values = read_selections(args.selection_file)
        fields, rows = read_manifest(source / "manifest.csv")
        selected = select_rows(rows, values, args.key)
        copy_selection(source, destination, selected, fields)
    except SelectionError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 1
    print(f"コピー完了: {len(selected)}フレーム -> {destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
