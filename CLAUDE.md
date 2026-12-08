# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

Sentinel-2 kelp mapping sub-project. Uses SKeMa ML model via kelp-o-matic to segment kelp from Sentinel-2 L2A imagery along the BC coast, then accumulates results into gridded frequency maps.

Standalone project with its own `pyproject.toml` and `.venv`. Split out of the former Satellite_Kelp_Mapping monorepo; the Planet 8-band pipeline lives in `satellite_kelp_mapping_planet8b`.

## Setup

```bash
# Install dependencies (Python 3.13+, uses uv)
uv sync

# Or pip
uv pip install -e .
```

## Project Structure

CLI package in `src/sentinel2/`, entry point `s2-kelp` (Typer):

- `cli.py` — `s2-kelp segment YEAR` and `s2-kelp accumulate YEAR`
- `config.py` — defaults (working root, shapefiles, date window) and output path helpers
- `segment.py` — search/download S2 scenes from Copernicus, run kelp-o-matic segmentation, mask using SCL band
- `accumulate.py` — accumulate per-scene kelp TIFs into a Zarr store on a 10m BC Albers grid, then export COG GeoTIFFs

Run `segment` before `accumulate`. Both produce 0.5-1TB per year — use `--working-root` (or `SKEMA_WORKING_ROOT`). See README.md for outputs and storage layout.

Shapefiles in `/mnt/data2/planet_kelp/v2/data/shapefiles/kelp_search_area/`:
- `BC_KelpSearchArea_20mbathy_120mbuffer.shp` — Area of interest for searches
- `BC_KelpSearchArea_20mbathy.shp` — Known kelp distribution for filtering results

## Key Technical Details

- **CRS**: Input is WGS84 (EPSG:4326), all processing in BC Albers (EPSG:3005)
- **SCL clear-sky classes**: 4 (vegetation), 5 (non-vegetation), 6 (water), 7 (unclassified)
- **Zarr compression**: Blosc+ZSTD, 1024x1024 chunks
- **COG GeoTIFFs**: DEFLATE compression, 512x512 tiles, overviews at 2/4/8/16x
- **Logging**: Uses `loguru` (`LOGURU_LEVEL` env var to control level)
- **Distributed compute**: Dask local cluster (`accumulate`)

## Prerequisites

- Copernicus credentials configured per https://esa-philab.github.io/phidown/user_guide.html
- SKeMa model downloaded from HuggingFace to `~/onnx_models/Unet_tu-maxvit_tiny_tf_512_20260222.onnx`
- No formal test suite — validation is via running the CLI and visual inspection
