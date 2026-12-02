# SVO2からMP4への動画変換

`scripts/svo_to_video.py` はZED SDKでSVO2を読み出し、FFmpegでH.264/MP4に変換する。OpenCVは使用しない。

## 必要な環境

- Python 3.10以降、NumPy
- ZED SDK、Python API (`pyzed`)、SDKで録画を読み出せるGPU環境
- `ffmpeg` コマンド（`libx264` エンコーダー対応）
- テスト時は `ffprobe` コマンドも使用

FFmpegはPythonパッケージではなく実行ファイルをPATH上に用意する。`inspect` はFFmpeg不要だがZED SDKは必要。

## 操作例

以下はワークスペースのルートから実行する。

```bash
# 元ファイルの情報を表示。出力ファイルは作成しない
python3 zed_dataset_tools/scripts/svo_to_video.py inspect \
  zed_data/20260623_094930/recording.svo2

# 左カメラの全フレームを変換
python3 zed_dataset_tools/scripts/svo_to_video.py export \
  zed_data/20260623_094930/recording.svo2 --view left

# 開始60秒以上・終了90秒未満を左右横並びで変換
python3 zed_dataset_tools/scripts/svo_to_video.py export \
  zed_data/20260623_094930/recording.svo2 \
  --view side-by-side --start-sec 60 --end-sec 90 --name video_sbs_60_90

# 左右を別々の動画に保存
python3 zed_dataset_tools/scripts/svo_to_video.py export \
  zed_data/20260623_094930/recording.svo2 --view separate --name video_stereo
```

## 設定

| オプション | 既定値 | 内容 |
|---|---|---|
| `--view` | `left` | `left`、`right`、`side-by-side`、`separate` |
| `--start-sec` | `0` | 開始位置（含む） |
| `--end-sec` | 最後まで | 終了位置（含まない）。録画末尾を超える場合は末尾まで |
| `--name` | `video_v1` | 出力の実行名 |
| `--output-dir` | 自動決定 | 出力ディレクトリを直接指定。指定時は `--name` に優先 |
| `--crf` | `18` | H.264画質。0～51。小さいほど高画質・大容量 |
| `--preset` | `medium` | 圧縮速度。例：`fast`、`slow` |
| `--progress-seconds` | `5` | 進捗表示間隔。0なら毎フレーム |
| `--overwrite` | 無効 | このツールで生成した既存出力を削除し、最初から再生成 |

画像はSDKの補正済みLEFT/RIGHT。深度計算は無効。元の片眼解像度と記録FPSを使い、横並びでは幅のみ2倍になる。H.264/yuv420pのため奇数の幅・高さはエラーとする。音声・IMU・深度データは動画に含めない。

秒指定は **SVOフレーム番号 ÷ 記録FPS** の時間軸を使用し、対象は `ceil(start_sec * fps)` 以上、`ceil(end_sec * fps)` 未満のフレームになる。出力は固定FPSで、意図的な間引き・フレーム複製は行わない。収録時の欠落や不規則な撮影間隔がある場合、実際の経過時間と動画の長さは一致しないことがある。撮影時刻はCSVに保存する。

## 出力

```text
zed_data/20260623_094930_exports/video_v1/
├── left.mp4
├── frames.csv
└── export.json
```

`right` は `right.mp4`、`side-by-side` は `side_by_side.mp4`、`separate` は `left.mp4` と `right.mp4` を作る。

- `frames.csv`：0始まりの出力フレーム番号、0始まりのSVOフレーム番号、SDKの画像タイムスタンプ（ナノ秒）。左右別動画も同一行で対応する。
- `export.json`：元ファイル情報、SDKバージョン、変換設定、出力仕様、フレーム数、完了状態、処理時間。

元の入力セッション内およびその親ディレクトリを出力先には指定できない。既定の出力は入力セッションと同じ階層の `<session>_exports/<name>/`。

## エラー・中断・上書き

変換中は `*.partial.mp4` と `frames.partial.csv` に書き込む。すべてのエンコーダーが正常終了した後に正式名へ変更し、最後に `export.json` の状態を `complete` にする。複数ファイルの名前変更は一括の原子的操作ではないため、完了判定には `status: complete` を使用する。

読み出し失敗、フレーム番号の不一致、エンコード失敗では停止し、`export.json` に `failed` と原因を記録する。Ctrl+Cは `interrupted`、終了コード130。通常のエラーは終了コード1、成功は0。強制終了・電源断の場合には `running` のまま残ることがある。

途中追記による再開は未対応。別の `--name` で再実行するか、`--overwrite` で生成物を削除して最初から再実行する。上書きはこのツールの `export.json` がある出力に限定し、未知のファイル・ディレクトリ・シンボリックリンクが含まれる場合は拒否する。上書き開始後は以前の生成物を保持しない。

## テスト（FFmpeg導入後）

```bash
cd zed_dataset_tools
python3 -m unittest discover -s tests -v
python3 -m py_compile scripts/svo_extract.py tests/test_svo_extract.py scripts/svo_to_video.py tests/test_svo_to_video.py
python3 scripts/svo_to_video.py --help
python3 scripts/svo_to_video.py export --help
git diff --check
```

追加テストには、範囲指定、上書き保護、疑似SDKによる左右同期・横並び・異常終了、合成画像を実際にFFmpegでエンコードしてffprobeで検査するテストが含まれる。実FFmpegテストはffmpeg/ffprobeがない環境ではスキップされる。これらのテストは元のSVO2を変換しない。

実SVO2での動作確認はGPU環境で別途実施する。初回は1フレーム相当の短い範囲と一時出力を使い、確認後に全体変換する。
