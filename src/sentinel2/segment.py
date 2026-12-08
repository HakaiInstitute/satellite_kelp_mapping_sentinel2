"""Download Sentinel-2 L2A scenes and segment kelp with SKeMa (kelp-o-matic)."""

import gc
import queue
import threading
from datetime import date
from pathlib import Path

from loguru import logger
from tqdm.auto import tqdm

from sentinel2.config import (
    NODATA,
    SCL_CLEAR_CLASSES,
    year_dir,
)


def search_scenes(
    ksa_path: Path,
    start: date,
    end: date,
    max_cloud_cover: int,
):
    """Search Copernicus for L2A scenes intersecting the kelp search area.

    Returns (searcher, scenes DataFrame). To keep the request small the query uses
    the simplified convex hull of the search area, then filters footprints
    against the exact polygons.
    """
    import fiona
    import geopandas as gpd
    import pandas as pd
    from phidown.search import CopernicusDataSearcher
    from shapely.geometry import MultiPolygon, shape

    with fiona.open(ksa_path) as shp:
        poly = MultiPolygon([shape(v.geometry) for _, v in shp.items()])
    aoi = poly.convex_hull.simplify(0.1)

    searcher = CopernicusDataSearcher()
    searcher.query_by_filter(
        collection_name="SENTINEL-2",
        product_type="S2MSI2A",
        cloud_cover_threshold=max_cloud_cover,
        aoi_wkt=aoi.wkt,
        start_date=f"{start.isoformat()}T00:00:00",
        end_date=f"{end.isoformat()}T23:59:59",
        top=1000,
        attributes={"instrumentShortName": "MSI"},
    )
    df = searcher.execute_query()

    gdf = gpd.GeoDataFrame(df, geometry=df["GeoFootprint"].apply(lambda x: shape(x)))
    gdf = gdf[gdf.intersects(poly)]
    df = pd.DataFrame(gdf)

    dates = pd.to_datetime([d.get("Start") for d in df.ContentDate]).date
    logger.info(f"Found {len(df)} products over {len(set(dates))} unique dates")
    return searcher, df


def mask_with_scl(safe_dir: Path, kelp_path: Path, masked_path: Path) -> None:
    """Keep only clear-sky kelp pixels (per the SCL band); others become nodata."""
    import numpy as np
    import rioxarray as rxr
    import xarray as xr

    scl_band = rxr.open_rasterio(
        next(safe_dir.glob("GRANULE/*/IMG_DATA/R20m/*SCL_20m.jp2"))
    )
    try:
        clear_pixels = np.zeros_like(scl_band)
        for clear_class in SCL_CLEAR_CLASSES:
            clear_pixels |= scl_band == clear_class
    finally:
        scl_band.close()

    kelp_raster = rxr.open_rasterio(kelp_path)
    try:
        if clear_pixels.shape[-2:] != kelp_raster.shape[-2:]:
            clear_da = xr.DataArray(clear_pixels, dims=["band", "y", "x"])
            clear_da = clear_da.rio.reproject_match(kelp_raster, resampling=1)
            clear_pixels = clear_da.values
            del clear_da

        kelp_masked = kelp_raster.where(clear_pixels.astype(bool))
        kelp_masked.rio.set_nodata(NODATA)
        kelp_masked.rio.to_raster(masked_path)
        del kelp_masked
    finally:
        kelp_raster.close()
    del clear_pixels


def segment_year(
    year: int,
    working_root: Path,
    ksa_path: Path,
    start: date,
    end: date,
    max_cloud_cover: int,
    model_name: str,
) -> None:
    """Download and segment every matching scene for `year`.

    Scenes already downloaded are not fetched again, and scenes that already have a
    `*_kelp_masked.tif` are skipped, so an interrupted run can simply be restarted.
    """
    import habitat_mapper as hab

    hab.models()
    model = hab.model_registry[model_name]

    searcher, df = search_scenes(ksa_path, start, end, max_cloud_cover)

    download_dir = year_dir(working_root, year)
    download_dir.mkdir(parents=True, exist_ok=True)

    names = list(df["Name"])
    download_queue: queue.Queue = queue.Queue()
    segment_queue: queue.Queue = queue.Queue()

    # Already on disk -> segment directly; missing -> download first.
    for name in names:
        safe_dir = download_dir / name
        if safe_dir.exists():
            segment_queue.put(safe_dir)
        else:
            download_queue.put((name, safe_dir))

    def download_worker():
        try:
            while True:
                try:
                    name, safe_dir = download_queue.get_nowait()
                except queue.Empty:
                    break
                searcher.download_product(
                    name, str(download_dir), show_progress=False, verbose=False
                )
                segment_queue.put(safe_dir)
        except BaseException as e:  # surface to the main thread rather than hang
            segment_queue.put(e)

    download_thread = threading.Thread(target=download_worker, daemon=True)
    download_thread.start()

    try:
        with tqdm(total=len(names), desc=f"{year} segmentation") as pbar:
            for _ in range(len(names)):
                # Poll with a timeout so a dead worker (e.g. stale TCP connection)
                # is detected instead of blocking forever.
                while True:
                    try:
                        item = segment_queue.get(timeout=600)
                        break
                    except queue.Empty:
                        if not download_thread.is_alive():
                            raise RuntimeError(
                                "Download worker exited without signaling completion"
                            )

                if isinstance(item, BaseException):
                    raise item
                safe_dir = item
                pbar.set_postfix(
                    to_segment=segment_queue.qsize(), to_download=download_queue.qsize()
                )

                tif = download_dir / safe_dir.name.replace("SAFE", "tif")
                kelp_path = tif.with_stem(f"{tif.stem}_kelp")
                masked_path = kelp_path.with_stem(f"{kelp_path.stem}_masked")

                if not masked_path.exists():
                    model.process(img_path=safe_dir, output_path=kelp_path, quiet=True)
                    mask_with_scl(safe_dir, kelp_path, masked_path)
                    # Remove the unmasked intermediate to avoid doubling disk usage.
                    kelp_path.unlink(missing_ok=True)
                    gc.collect()

                pbar.update(1)
    finally:
        # On failure, stop the worker from fetching the remaining scenes.
        while True:
            try:
                download_queue.get_nowait()
            except queue.Empty:
                break
        download_thread.join()
