# ZED Dataset Tools

Tools for reproducible extraction and preparation of datasets from Stereolabs ZED camera recordings.

The current implementation samples selected frames from SVO2 recordings and exports synchronized left images, right images, and depth maps. Large recordings and generated datasets remain local and are excluded from Git.

## Features

- Discover SVO2 recordings using the existing dataset directory structure
- Reproducible stratified-random, uniform-random, interval, explicit, or existing-frame sampling
- Export rectified left and right images as JPEG or PNG
- Export depth as 16-bit PNG or NumPy NPY
- Optional depth preview images
- Seek, scan, and hybrid playback strategies
- Manifest-based interruption and resume
- Configurable progress reporting
- Output validation for missing, corrupt, or mismatched files
- Separate source recordings from sibling `<session>_exports` directories
- Focus and grid browser review with keep, reject reason, hold, and auto-advance
- Reproducible per-session assignment to disjoint dataset increments
- Site/increment directories with cumulative 10/40/100/200-image YAML files
- Named dataset materialization with TXT or image label support
- Read-only completed-dataset viewer with add/site filters and Left/Right/Depth switching
- On-demand 16-bit depth colormaps with distance range and gamma controls
- Local YOLO-seg annotator with add/site/status filters, line or curve ridge boundaries,
  and an optional two-point angled far-end boundary
- Successor multi-class YOLO-seg annotator for ridge, person, obstacle, and multiple
  instances per image

## Requirements

- Linux with an NVIDIA GPU supported by the ZED SDK
- Stereolabs ZED SDK and its Python API (`pyzed`)
- Python 3.10 or later
- Dependencies listed in `requirements-extractor.txt`

Install the Python dependencies with:

```bash
python3 -m pip install -r requirements-extractor.txt
```

The ZED Python API is installed with the ZED SDK and is therefore not included in the requirements file.

## Expected data layout

The default configuration discovers recordings with the following structure:

```text
dataset-root/
└── 20260611-12Ehime/
    └── 20260611_104824/
        ├── recording.svo2
        ├── meta.json
        └── imu.csv
```

Generated files are written beside the source session directory:

```text
20260611-12Ehime/
├── 20260611_104824/
│   └── recording.svo2
└── 20260611_104824_exports/
    └── 500images_v1/
        ├── left/
        ├── right/
        ├── depth/
        ├── depth_preview/
        ├── manifest.csv
        └── config.yaml
```

The source session directory is treated as read-only.

## Quick start

Inspect available SVO2 recordings:

```bash
python3 scripts/svo_extract.py inspect .
```

Review and edit `configs/extract.example.yaml`, then create extraction manifests:

```bash
python3 scripts/svo_extract.py plan \
  --config configs/extract.example.yaml
```

Run extraction:

```bash
python3 scripts/svo_extract.py extract \
  --config configs/extract.example.yaml
```

Resume an interrupted extraction:

```bash
python3 scripts/svo_extract.py extract \
  --config configs/extract.example.yaml \
  --resume
```

Validate one completed export:

```bash
python3 scripts/svo_extract.py verify \
  20260611-12Ehime/20260611_104824_exports/500images_v1
```

Copy synchronized Left, Right, Depth, and Depth Preview files for a list of
already-exported frame numbers:

```bash
python3 scripts/select_exported_frames.py \
  ../source_images/20260707_120532_robot_exports/10000images_v1 \
  frames.txt \
  ../selected_frames
```

Write one `actual_frame_index` or inclusive range such as `001000-003000` per line
in `frames.txt`. A range selects the already-exported frames that fall within it;
it does not extract every source-video frame. Image IDs are also accepted; use
`--key image-id` when specifying them explicitly. The command creates a filtered
`manifest.csv` and refuses to overwrite an existing output directory.

Prepare and review a dataset after extraction:

```bash
python3 scripts/dataset_prepare.py plan \
  --config configs/dataset.example.yaml

python3 scripts/dataset_prepare.py review \
  --config configs/dataset.example.yaml
```

After every session has at least the configured number of images marked `keep`:

```bash
python3 scripts/dataset_prepare.py select \
  --config configs/dataset.example.yaml

python3 scripts/dataset_prepare.py build \
  --config configs/dataset.example.yaml

python3 scripts/dataset_prepare.py verify \
  ../ridge_data/dataset01_20260611_ehime
```

Browse a completed dataset without modifying it:

```bash
python3 scripts/dataset_viewer.py \
  ../ridge_data/dataset01_20260611_ehime
```

Create Ultralytics YOLO-seg labels for a completed dataset:

```bash
python3 scripts/dataset_annotator.py \
  ../dataset_field_bund/data0001_20260611-12_ehime
```

For new annotation work, use the successor tool, which also supports nakaaze-only
images as well as multiple people and obstacles:

```bash
python3 scripts/multiclass_seg_annotator.py \
  ../dataset_field_bund/data0001_20260611-12_ehime
```

The annotator keeps images and the build manifest read-only. It writes labels under
`labels/siteXX_addNNN/` and editable control-point state under
`metadata/annotation_state/`.

The annotation canvas can show Raw Depth or Lateral Depth. Lateral Depth subtracts
a smoothed per-row median so that the forward distance gradient is reduced while
left-to-right differences remain visible in a continuous Turbo color map. It is a
human visual aid and is not stored in labels or annotation sidecars.

Open the displayed local URL in a browser. The viewer can combine increment groups,
filter sites, switch Left/Right/Depth, and colorize 16-bit millimeter depth maps on demand.

## Tests

The unit tests do not require a GPU or an SVO2 file:

```bash
python3 -m unittest discover -s tests -v
```

Real SVO2 extraction requires access to the NVIDIA GPU through the ZED SDK.

## Documentation

- [SVO2 to MP4 video export](docs/svo_to_video.md)
- [Extractor usage](docs/svo2_extractor_usage.md)
- [Extractor design](docs/svo2_extractor_design.md)
- [Dataset review and preparation](docs/dataset_preparation.md)
- [Completed dataset viewer](docs/dataset_viewer.md)
- [YOLO-seg annotation tool](docs/dataset_annotation.md)
- [Multi-class YOLO-seg annotation tool](docs/multiclass_annotation.md)

## Repository safety

This repository uses a deny-by-default `.gitignore`: all top-level paths are ignored unless explicitly allowed. Only project code, configurations, documentation, tests, and dependency metadata should be committed. Before every commit, verify the staged file list with:

```bash
git diff --cached --name-only
```
