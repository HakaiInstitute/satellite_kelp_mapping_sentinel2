# Sentinel-2 Kelp Mapping

Map kelp extent along the British Columbia coast using Sentinel-2 satellite imagery and the [SKeMa](https://huggingface.co/HakaiInstitute/kelp-skema) machine learning model via [kelp-o-matic](https://github.com/HakaiInstitute/kelp-o-matic).

The pipeline processes multi-year imagery through three stages: download & segmentation, accumulation into gridded frequency maps, and (optionally) statistical probability estimation.

## Setup

Requires Python 3.13+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
```

### Prerequisites

1. **Copernicus Data Space credentials** — Required for downloading Sentinel-2 imagery. Configure following the [phidown user guide](https://esa-philab.github.io/phidown/user_guide.html).

2. **SKeMa model file** — Download `model.onnx` from [HuggingFace](https://huggingface.co/HakaiInstitute/kelp-skema/blob/main/model.onnx) and save to:
   ```
   ~/onnx_models/Unet_tu-maxvit_tiny_tf_512_20250818_164043.onnx
   ```

3. **Storage** — Each year of data produces 0.5–1 TB. Update `WORKING_ROOT` / `ROOT_DIR` in the notebooks to a location with sufficient space.

## Usage

Run the notebooks in `notebooks/` sequentially:

```bash
jupyter notebook notebooks/
```

### 1. Download & Segment (`1_download_s2_and_segment.ipynb`)

Searches the Copernicus Data Space for Sentinel-2 L2A scenes within the kelp search area (July–September, <50% cloud cover), downloads them, and runs kelp-o-matic segmentation. Each scene is masked using the SCL (Scene Classification Layer) band to retain only clear-sky pixels (vegetation, non-vegetation, water, unclassified).

**Outputs:** One `*_kelp_masked.tif` per scene.

### 2. Accumulate to Zarr/GeoTIFF (`2_accumulate_kelp_segs_to_large_tif.ipynb`)

Reprojects all per-scene kelp TIFs to BC Albers (EPSG:3005) and accumulates them into a 10m resolution Zarr store using Dask distributed processing. Tracks `kelp_count` and `observation_count` per pixel, then computes `kelp_frequency`. Exports each layer as a Cloud-Optimized GeoTIFF.

**Outputs:** Zarr store + COG GeoTIFFs with kelp frequency, kelp count, and observation count layers.

### 3. Beta-Binomial Probability (optional) (`3_kelp_probs_beta_binomial_mle.ipynb`)

Experimental workflow that estimates per-pixel kelp probability using Beta-Binomial Maximum Likelihood Estimation. Runs on AWS via [Coiled](https://www.coiled.io/) with data on S3. Not required for standard kelp extent outputs.

## Data

Shapefiles in `data/kelp_search_area/`:

| File | Description |
|------|-------------|
| `KelpSearchArea_BC_V4.shp` | Area of interest bounding the search region |
| `kelp_mask_v8_wgs84.shp` | Known kelp distribution used to filter search results |

## Technical Notes

- **Coordinate system**: Input imagery is in WGS84 (EPSG:4326). All processing and outputs use BC Albers (EPSG:3005).
- **SCL masking**: Pixels are considered clear if the Scene Classification Layer value is in {4, 5, 6, 7}.
- **Zarr format**: Blosc+ZSTD compression, 1024×1024 chunks, `uint16` counts.
- **COG format**: DEFLATE compression, 512×512 tiles, overviews at 2/4/8/16×.
- **Logging**: Uses [loguru](https://github.com/Delgan/loguru). Control verbosity with `LOGURU_LEVEL=DEBUG|INFO|WARNING`.
