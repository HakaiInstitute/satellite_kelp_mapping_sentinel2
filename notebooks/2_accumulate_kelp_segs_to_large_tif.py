#!/usr/bin/env python
# coding: utf-8

import os
from glob import glob
from pathlib import Path

import dask.distributed
import geopandas as gpd
import numpy as np
import rasterio as rio
import rioxarray as rxr
import xarray as xr
import xarray_regrid as xrr
import zarr.codecs
from rasterio.warp import Resampling
from tqdm.auto import tqdm

os.environ["LOGURU_LEVEL"] = "INFO"
from loguru import logger


YEARS_TO_PROCESS = [2026, 2025, 2024, 2023, 2022, 2021, 2020, 2019, 2018, 2017, 2016]
TARGET_CRS = "EPSG:3005"  # BC Albers
ROOT_DIR = "/mnt/data2/SKeMa"
KSA_BUF_PATH = "/mnt/data2/planet_kelp/v2/data/shapefiles/kelp_search_area/BC_KelpSearchArea_20mbathy_120mbuffer.shp"


try:
    client = dask.distributed.get_client()
except ValueError:
    client = dask.distributed.Client(processes=False)

print(client.dashboard_link)


def find_target_indices(mask_bounds, target_x, target_y):
    """Find the indices in the target grid that correspond to the mask bounds."""
    west, south, east, north = mask_bounds

    # Add small buffer to ensure we capture all relevant cells
    buffer = 20  # meters
    west -= buffer
    south -= buffer
    east += buffer
    north += buffer

    x_vals = target_x.values
    y_vals = target_y.values

    # Handle both ascending and descending y coordinates
    if y_vals[0] > y_vals[-1]:  # Descending y
        y_start = np.searchsorted(-y_vals, -north, side="left")
        y_end = np.searchsorted(-y_vals, -south, side="right")
    else:  # Ascending y
        y_start = np.searchsorted(y_vals, south, side="left")
        y_end = np.searchsorted(y_vals, north, side="right")

    x_start = np.searchsorted(x_vals, west, side="left")
    x_end = np.searchsorted(x_vals, east, side="right")

    # Ensure indices are within bounds
    x_start = max(0, x_start)
    x_end = min(len(x_vals), x_end)
    y_start = max(0, y_start)
    y_end = min(len(y_vals), y_end)

    return x_start, x_end, y_start, y_end


def initialize_zarr_store(zarr_path, target_dataset, chunk_size=(1024, 1024)):
    """
    Initialize a Zarr store with the target grid structure.

    Parameters:
    -----------
    zarr_path : str
        Path to the zarr store
    target_dataset : xarray.Dataset
        Template dataset with correct dimensions and coordinates
    chunk_size : tuple
        Chunk size for the zarr arrays (y, x)
    """
    logger.info(f"Initializing Zarr store at {zarr_path}")

    # Remove existing store if it exists
    if os.path.exists(zarr_path):
        import shutil

        shutil.rmtree(zarr_path)

    # Create dataset with proper structure
    ds = xr.Dataset(
        {
            "kelp_count": xr.DataArray(
                np.zeros(
                    (len(target_dataset.y), len(target_dataset.x)), dtype=np.uint16
                ),
                coords={"y": target_dataset.y, "x": target_dataset.x},
                dims=["y", "x"],
            ),
            "observation_count": xr.DataArray(
                np.zeros(
                    (len(target_dataset.y), len(target_dataset.x)), dtype=np.uint16
                ),
                coords={"y": target_dataset.y, "x": target_dataset.x},
                dims=["y", "x"],
            ),
            # Don't include kelp_frequency here - calculate it at the end
        },
        coords={"y": target_dataset.y, "x": target_dataset.x},
    )

    # Set CRS
    ds = ds.rio.write_crs(TARGET_CRS)
    ds = ds.rio.set_spatial_dims(x_dim="x", y_dim="y")

    # Define encoding with chunking
    compressor = zarr.codecs.BloscCodec(cname="zstd", clevel=3, shuffle="bitshuffle")

    encoding = {
        "kelp_count": {
            "chunks": chunk_size,
            "compressors": [compressor],
            "dtype": np.uint16,  # Allows counts up to 65535
        },
        "observation_count": {
            "chunks": chunk_size,
            "compressors": [compressor],
            "dtype": np.uint16,
        },
    }

    # Write initial structure to zarr
    ds.to_zarr(zarr_path, mode="w", encoding=encoding, consolidated=True)
    logger.info(f"Zarr store initialized with shape {ds.kelp_count.shape}")

    return zarr_path


def process_file_to_zarr(tif_file, zarr_path, target_x, target_y):
    """
    Process a single TIF file and update the zarr store incrementally.

    Parameters:
    -----------
    tif_file : str
        Path to the TIF file
    zarr_path : str
        Path to the zarr store
    target_x, target_y : xarray.DataArray
        Coordinates of the target grid
    """
    try:
        # Open and reproject the raster
        da = rxr.open_rasterio(
            tif_file,
            chunks={"band": 1, "y": "auto", "x": "auto"},
        )

        logger.debug("Reprojecting mask")
        da = da.rio.reproject(TARGET_CRS)

        # Get the bounds of this mask
        mask_bounds = da.rio.bounds()
        logger.debug(f"Mask bounds: {mask_bounds}")

        # Find corresponding indices in target grid
        x_start, x_end, y_start, y_end = find_target_indices(
            mask_bounds, target_x, target_y
        )

        logger.debug(f"Target indices: x[{x_start}:{x_end}], y[{y_start}:{y_end}]")

        # Skip if no overlap
        if x_start >= x_end or y_start >= y_end:
            logger.warning(
                f"No overlap with target grid for {os.path.basename(tif_file)}"
            )
            return False

        # Open the zarr store for this region only
        # Use region parameter to write to specific slice
        ds_zarr = xr.open_zarr(zarr_path, consolidated=True)

        # Get the existing data for this region
        existing_kelp = (
            ds_zarr["kelp_count"]
            .isel(x=slice(x_start, x_end), y=slice(y_start, y_end))
            .values
        )

        existing_obs = (
            ds_zarr["observation_count"]
            .isel(x=slice(x_start, x_end), y=slice(y_start, y_end))
            .values
        )

        # Create subset of target coordinates for regridding
        target_subset = xr.Dataset(
            {"x": target_x[x_start:x_end], "y": target_y[y_start:y_end]}
        )

        # Convert mask to dataset
        ds = da.to_dataset(name="kelp_data")

        # Clean up the dataset before regridding
        if "spatial_ref" in ds.coords:
            ds = ds.drop_vars("spatial_ref")

        # Regrid to target resolution (only for the subset)
        logger.debug(
            f"Regridding mask to subset [{x_end - x_start} x {y_end - y_start}]"
        )
        ds_regridded = ds.regrid.nearest(target_subset)

        # Get the regridded kelp data
        kelp_data = ds_regridded["kelp_data"].sel(band=1)

        # Compute if it's a dask array
        if hasattr(kelp_data, "compute"):
            kelp_values = kelp_data.compute().values
        else:
            kelp_values = kelp_data.values

        # Create masks
        observed_mask = ~np.isnan(kelp_values)
        kelp_mask = kelp_values == 1

        # Update the arrays
        updated_kelp = existing_kelp + kelp_mask.astype(np.uint16)
        updated_obs = existing_obs + observed_mask.astype(np.uint16)

        # Write back to zarr using region parameter
        # This writes only to the specified slice
        ds_update = xr.Dataset(
            {
                "kelp_count": xr.DataArray(updated_kelp, dims=["y", "x"]),
                "observation_count": xr.DataArray(updated_obs, dims=["y", "x"]),
            }
        )

        # Write to the specific region
        ds_update.to_zarr(
            zarr_path,
            mode="r+",  # Read-write mode for updating
            region={"y": slice(y_start, y_end), "x": slice(x_start, x_end)},
        )

        logger.debug(
            f"Added {observed_mask.sum()} observations, {kelp_mask.sum()} with kelp"
        )
        return True

    except Exception as e:
        logger.error(f"Error processing {os.path.basename(tif_file)}: {e}")
        return False


def finalize_zarr(zarr_path):
    """
    Add final calculations (frequency, apply masks) to the zarr store.
    """
    logger.info("Finalizing zarr store...")

    # Open the zarr store
    ds = xr.open_zarr(zarr_path, consolidated=False)

    # Calculate kelp frequency
    # Use dask for computation if dataset is large
    kelp_freq = ds["kelp_count"] / ds["observation_count"]

    # Mask areas with no observations
    kelp_freq = kelp_freq.where(ds["observation_count"] > 0)

    # Add frequency to dataset
    ds["kelp_frequency"] = kelp_freq.astype(np.float32)

    # Define encoding for the new variable
    compressor = zarr.codecs.BloscCodec(cname="zstd", clevel=3, shuffle="bitshuffle")

    encoding = {
        "kelp_frequency": {
            "chunks": (1024, 1024),
            "compressors": [compressor],
            "dtype": np.float32,
        }
    }

    # Write the frequency variable
    ds[["kelp_frequency"]].to_zarr(zarr_path, mode="a", encoding=encoding)

    # Write spatial metadata
    ds.rio.write_crs(TARGET_CRS, inplace=True)
    ds.rio.set_spatial_dims(x_dim="x", y_dim="y", inplace=True)

    # Consolidate metadata for faster reading
    zarr.consolidate_metadata(zarr_path)

    logger.info("Zarr store finalized")



def create_tif_from_zarr(
    ds: xr.Dataset,
    output_tif: Path,
    layer: str = "kelp_frequency",
    window_size: int = 1024,
):
    """
    Create a Cloud-Optimized GeoTIFF from zarr using memory-efficient windowed writing.
    Ensures proper spatial reference information is preserved.
    """
    import rasterio
    from rasterio.windows import Window

    logger.info(f"Creating COG from zarr layer '{layer}' using windowed writing")

    if layer not in ds.data_vars:
        logger.error(
            f"Layer '{layer}' not found in zarr. Available layers: {list(ds.data_vars.keys())}"
        )
        return

    data_array = ds[layer]

    # Get spatial information
    height, width = data_array.shape

    crs = rio.crs.CRS.from_wkt(ds.spatial_ref.crs_wkt)
    transform = data_array.rio.transform()
    logger.info(f"Retrieved CRS from rioxarray: {crs}")

    # Determine nodata value
    nodata = np.nan if layer == "kelp_frequency" else 0

    # Create output GeoTIFF profile with proper CRS
    profile = {
        "driver": "GTiff",
        "height": height,
        "width": width,
        "count": 1,
        "dtype": str(data_array.dtype),
        "crs": crs,
        "transform": transform,
        "compress": "deflate",
        "tiled": True,
        "blockxsize": 512,
        "blockysize": 512,
        "nodata": nodata,
        "BIGTIFF": "IF_SAFER",  # Use BigTIFF if file might exceed 4GB
    }

    logger.info(
        f"Writing {width}x{height} array in {window_size}x{window_size} windows"
    )
    logger.info(f"Output CRS: {crs}")
    logger.info(f"Output Transform: {transform}")

    # Write in windows to control memory usage
    with rasterio.open(output_tif, "w", **profile) as dst:
        # Write CRS tags explicitly as backup
        dst.update_tags(ns="rio", crs=str(crs))

        # Process in windows
        for row in tqdm(range(0, height, window_size), desc="Writing tif windows"):
            for col in range(0, width, window_size):
                # Define window bounds
                row_end = min(row + window_size, height)
                col_end = min(col + window_size, width)

                # Create rasterio window
                window = Window(col, row, col_end - col, row_end - row)

                # Read window from zarr (only this small piece)
                window_data = data_array.isel(
                    y=slice(row, row_end), x=slice(col, col_end)
                ).values

                # Handle dtype conversion if needed
                if str(data_array.dtype) != str(window_data.dtype):
                    window_data = window_data.astype(data_array.dtype)

                # Write window to GeoTIFF
                dst.write(window_data, 1, window=window)

                # Clean up window data
                del window_data

        # Build overviews for COG
        logger.info("Building overviews...")
        dst.build_overviews([2, 4, 8, 16], Resampling.average)
        dst.update_tags(ns="rio_overview", resampling="average")

    # Verify the output has proper spatial reference
    with rasterio.open(output_tif, "r") as src:
        if src.crs is not None:
            logger.info(f"✅ Created TIF with CRS: {src.crs}")
            logger.info(f"   Bounds: {src.bounds}")
        else:
            logger.error("❌ Warning: Output TIF has no CRS!")

    logger.info(f"Created tif: {output_tif}")


def main():
    for year in YEARS_TO_PROCESS:
        zarr_path = f"{ROOT_DIR}/s2l2a_{year}_q3_lt50cc.zarr"
        tif_pattern = f"{ROOT_DIR}/{year}/*kelp_masked.tif"

        # Load search area
        gdf = gpd.read_file(KSA_BUF_PATH)
        gdf = gdf.to_crs(TARGET_CRS)

        bounds = gdf.total_bounds
        w, s, e, n = bounds

        # Create target grid
        logger.debug("Creating target dataset")
        target_grid = xrr.Grid(
            north=n, east=e, south=s, west=w, resolution_lat=10.0, resolution_lon=10.0
        )

        target_dataset = target_grid.create_regridding_dataset(lat_name="y", lon_name="x")

        # Initialize zarr store
        initialize_zarr_store(zarr_path, target_dataset, chunk_size=(1024, 1024))

        # Get list of all tif files to process
        tif_files = glob(tif_pattern)

        logger.info(f"Found {len(tif_files)} files to process")

        # Process each file incrementally
        success_count = 0
        for i, tif_file in enumerate(tqdm(tif_files)):
            logger.debug(
                f"Processing file {i + 1}/{len(tif_files)}: {os.path.basename(tif_file)}"
            )

            success = process_file_to_zarr(
                tif_file, zarr_path, target_dataset.x, target_dataset.y
            )

            if success:
                success_count += 1

            # Optional: Consolidate metadata periodically for better performance
            if (i + 1) % 100 == 0:
                logger.info(f"Consolidating metadata after {i + 1} files...")
                zarr.consolidate_metadata(zarr_path)

        logger.info(f"Successfully processed {success_count}/{len(tif_files)} files")

        # Finalize the zarr store (calculate frequency, apply final masks)
        finalize_zarr(zarr_path)

        # Display summary
        ds_final = xr.open_zarr(zarr_path, consolidated=True)
        logger.info(f"Final dataset shape: {ds_final.kelp_count.shape}")
        logger.info(
            f"Total observations: {int(ds_final.observation_count.sum().compute())}"
        )
        logger.info(f"Total kelp detections: {int(ds_final.kelp_count.sum().compute())}")


        ds = xr.open_zarr(zarr_path, consolidated=True)

        layer2name = {
            "kelp_count": "kelp_detections",
            "observation_count": "observations",
            "kelp_frequency": "kelp_fraction",
        }
        for layer_name in list(set(ds.data_vars) - {"spatial_ref"}):
            if layer_name == "kelp_frequency":
                continue

            fname = f"{ROOT_DIR}/{year}q3_BC_s2l2a_{layer2name[layer_name]}.tif"

            if Path(fname).exists():
                print(f"{fname} already exists, skipping")
                continue

            create_tif_from_zarr(
                ds,
                fname,
                layer_name,
                window_size=2048,
            )



if __name__ == "__main__":
    main()
