# Sentinel-2 Kelp Mapping

Map kelp extent along the British Columbia coast from Sentinel-2 L2A imagery, using the [SKeMa](https://huggingface.co/HakaiInstitute/kelp-skema) machine learning model via [kelp-o-matic](https://github.com/HakaiInstitute/kelp-o-matic) (`habitat-mapper`).

## Overview

For a given year the pipeline:

1. **Searches** the Copernicus Data Space for Sentinel-2 L2A scenes over the kelp search area (default 1 Jul – 30 Sep, < 50% cloud cover)
2. **Downloads** each scene (`.SAFE`) to local storage
3. **Segments** kelp in each scene with SKeMa, then masks the result with the SCL band so only clear-sky pixels remain
4. **Accumulates** the per-scene results onto a 10 m BC Albers grid in a Zarr store, tracking kelp and observation counts per pixel
5. **Exports** kelp detections, observations and kelp fraction as Cloud-Optimized GeoTIFFs

## Pipeline Architecture

```mermaid
graph TB
    subgraph "s2-kelp segment YEAR"
        A1[Search Copernicus<br/>L2A, date window, cloud cover] --> A2[Filter to kelp search area]
        A2 --> A3[Download .SAFE scenes]
        A3 --> A4[SKeMa segmentation]
        A4 --> A5[Mask with SCL clear-sky classes 4-7]
        A5 --> OUT1[*_kelp_masked.tif per scene]
    end

    subgraph "s2-kelp accumulate YEAR"
        B1[Discover *_kelp_masked.tif] --> B2[Initialize Zarr on 10 m BC Albers grid]
        B2 --> B3[Reproject and add each scene<br/>kelp_count, observation_count]
        B3 --> B4[Compute kelp_frequency]
        B4 --> OUT2[Zarr store]
        B4 --> OUT3[3 COG GeoTIFFs]
    end

    API1[(Copernicus Data Space)] -.-> A1
    API1 -.-> A3
    OUT1 --> B1

    style OUT1 fill:#90EE90
    style OUT2 fill:#90EE90
    style OUT3 fill:#90EE90
    style API1 fill:#87CEEB
```

## Getting Started

### Prerequisites

- Python 3.13+ and [uv](https://docs.astral.sh/uv/)
- **Copernicus Data Space credentials**, configured per the [phidown user guide](https://esa-philab.github.io/phidown/user_guide.html)
- **SKeMa model**: the model is not public. Request access from the maintainers, then download it from [HuggingFace](https://huggingface.co/HakaiInstitute/kelp-skema) to `~/onnx_models/` (see the HuggingFace repo for the current filename). It is loaded by name (`kelp-skema`) from the kelp-o-matic model registry.
- **Storage**: each year produces 0.5–1 TB. Point `--working-root` at a disk with enough space.

### Installation

```bash
uv sync
```

## Usage

All commands are run through the `s2-kelp` CLI. Run the steps in order for each year.

### Segment

```bash
# Download and segment all July–September scenes for 2025
uv run s2-kelp segment 2025

# Different date window, stricter cloud cover, custom storage location
uv run s2-kelp segment 2025 --start 06-15 --end 10-15 --max-cloud-cover 30 \
    --working-root /data/SKeMa
```

The command is resumable: scenes already downloaded are not fetched again and scenes that already have a `*_kelp_masked.tif` are skipped.

### Accumulate

```bash
uv run s2-kelp accumulate 2025
```

Existing COGs are not overwritten; delete a GeoTIFF to regenerate it. The Zarr store is always rebuilt from scratch.

Run `s2-kelp <command> --help` for all options.

## Configuration

| Option | Default | Description |
|---|---|---|
| `--working-root` | `/mnt/data2/SKeMa` | Root for downloads and outputs. Also set with `SKEMA_WORKING_ROOT`. |
| `--start` / `--end` | `07-01` / `09-30` | Search window as `MM-DD` (`segment` only) |
| `--max-cloud-cover` | `50` | Maximum scene cloud cover, % (`segment` only) |
| `--model-name` | `kelp-skema` | kelp-o-matic model registry name (`segment` only) |
| `--ksa-path` | see below | Kelp search area shapefile |

Set `LOGURU_LEVEL=DEBUG|INFO|WARNING` to control log verbosity. Set `SKEMA_KSA_DIR` to change the directory the default shapefiles are read from.

## Data Storage

Everything lives under the working root (default `/mnt/data2/SKeMa`).

| Stage | Path | Description |
|---|---|---|
| Segment | `{year}/{scene}.SAFE/` | Downloaded Sentinel-2 L2A scenes |
| Segment | `{year}/{scene}_kelp_masked.tif` | Per-scene kelp mask: 1 = kelp, 0 = no kelp, 255 = nodata (cloud, shadow, etc.) |
| Accumulate | `s2l2a_{year}_q3_lt50cc.zarr` | Zarr store with `kelp_count`, `observation_count` (uint16) and `kelp_frequency` (float32) |
| Accumulate | `{year}q3_BC_s2l2a_kelp_detections.tif` | Number of scenes with kelp detected per pixel |
| Accumulate | `{year}q3_BC_s2l2a_observations.tif` | Number of clear-sky observations per pixel |
| Accumulate | `{year}q3_BC_s2l2a_kelp_fraction.tif` | Kelp frequency, 0–1 (detections / observations) |

Shapefiles (read from `/mnt/data2/planet_kelp/v2/data/shapefiles/kelp_search_area/`):

| File | Used by | Description |
|---|---|---|
| `BC_KelpSearchArea_20mbathy_120mbuffer_wgs84.shp` | `segment` | Area of interest for scene searches |
| `BC_KelpSearchArea_20mbathy_120mbuffer.shp` | `accumulate` | Same area, defines the extent of the output grid |

## Technical Notes

- **Coordinate system**: all outputs and the accumulation grid use BC Albers (EPSG:3005).
- **SCL masking**: pixels are clear if the Scene Classification Layer value is in {4, 5, 6, 7} (vegetation, non-vegetation, water, unclassified).
- **Zarr format**: Blosc+ZSTD compression, 1024×1024 chunks, `uint16` counts, 10 m resolution.
- **COG format**: DEFLATE compression, 512×512 tiles, overviews at 2/4/8/16×.
- **Output names** contain `q3` regardless of the `--start`/`--end` window.

## Repository Structure

```
├── src/sentinel2/
│   ├── cli.py          # Typer CLI (s2-kelp)
│   ├── config.py       # Defaults and output path helpers
│   ├── segment.py      # Search, download, segment, SCL mask
│   └── accumulate.py   # Zarr accumulation and COG export
├── pyproject.toml
└── uv.lock
```
