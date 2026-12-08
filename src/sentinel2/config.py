"""Shared defaults and path helpers for the Sentinel-2 kelp pipeline."""

import os
import re
from datetime import date
from pathlib import Path

# A lot of data (0.5-1 TB per year) is written here. Override with --working-root
# or the SKEMA_WORKING_ROOT environment variable.
DEFAULT_WORKING_ROOT = Path(os.environ.get("SKEMA_WORKING_ROOT", "/mnt/data2/SKeMa"))

_KSA_DIR = Path(
    os.environ.get(
        "SKEMA_KSA_DIR", "/mnt/data2/planet_kelp/v2/data/shapefiles/kelp_search_area"
    )
)
# Area of interest for scene searches (WGS84, 120 m buffer around the 20 m bathymetry).
DEFAULT_KSA_WGS84_PATH = _KSA_DIR / "BC_KelpSearchArea_20mbathy_120mbuffer_wgs84.shp"
# Same area; reprojected to BC Albers when building the accumulation grid.
DEFAULT_KSA_PATH = _KSA_DIR / "BC_KelpSearchArea_20mbathy_120mbuffer.shp"

DEFAULT_MODEL_NAME = "kelp-skema"
DEFAULT_START = "07-01"
DEFAULT_END = "09-30"
DEFAULT_MAX_CLOUD_COVER = 50

TARGET_CRS = "EPSG:3005"  # BC Albers
GRID_RESOLUTION_M = 10.0
SCL_CLEAR_CLASSES = (4, 5, 6, 7)  # vegetation, non-vegetation, water, unclassified
NODATA = 255


def parse_month_day(value: str, year: int) -> date:
    """Parse an MM-DD string into a date in `year`."""
    if not re.fullmatch(r"\d{2}-\d{2}", value):
        raise ValueError(f"Expected MM-DD, got {value!r}")
    month, day = (int(p) for p in value.split("-"))
    return date(year, month, day)


def year_dir(working_root: Path, year: int) -> Path:
    """Directory holding downloaded SAFE scenes and per-scene kelp TIFs for a year."""
    return working_root / str(year)


def zarr_path(working_root: Path, year: int) -> Path:
    return working_root / f"s2l2a_{year}_q3_lt50cc.zarr"


def product_path(working_root: Path, year: int, name: str) -> Path:
    """Path of a final COG, e.g. name='kelp_fraction'."""
    return working_root / f"{year}q3_BC_s2l2a_{name}.tif"
