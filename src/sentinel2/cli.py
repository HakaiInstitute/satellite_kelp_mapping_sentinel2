"""Command line interface for the Sentinel-2 kelp pipeline (`s2-kelp`)."""

from pathlib import Path
from typing import Annotated

import typer

from sentinel2.config import (
    DEFAULT_END,
    DEFAULT_KSA_PATH,
    DEFAULT_KSA_WGS84_PATH,
    DEFAULT_MAX_CLOUD_COVER,
    DEFAULT_MODEL_NAME,
    DEFAULT_START,
    DEFAULT_WORKING_ROOT,
    parse_month_day,
)

app = typer.Typer(
    help="Map kelp from Sentinel-2 L2A imagery with SKeMa.", no_args_is_help=True
)

YearArg = Annotated[int, typer.Argument(help="Year to process, e.g. 2025.")]
WorkingRootOpt = Annotated[
    Path,
    typer.Option(
        envvar="SKEMA_WORKING_ROOT",
        help="Root directory for downloads and outputs (0.5-1 TB per year).",
    ),
]


def _parse_day(value: str, year: int):
    try:
        return parse_month_day(value, year)
    except ValueError as e:
        raise typer.BadParameter(str(e))


@app.command()
def segment(
    year: YearArg,
    working_root: WorkingRootOpt = DEFAULT_WORKING_ROOT,
    start: Annotated[
        str, typer.Option(help="Search start date as MM-DD.")
    ] = DEFAULT_START,
    end: Annotated[str, typer.Option(help="Search end date as MM-DD.")] = DEFAULT_END,
    max_cloud_cover: Annotated[
        int, typer.Option(min=0, max=100, help="Maximum scene cloud cover (%).")
    ] = DEFAULT_MAX_CLOUD_COVER,
    ksa_path: Annotated[
        Path, typer.Option(help="Kelp search area shapefile (WGS84).")
    ] = DEFAULT_KSA_WGS84_PATH,
    model_name: Annotated[
        str, typer.Option(help="kelp-o-matic model registry name.")
    ] = DEFAULT_MODEL_NAME,
) -> None:
    """Download Sentinel-2 scenes for YEAR and segment kelp (resumable)."""
    start_date, end_date = _parse_day(start, year), _parse_day(end, year)
    if start_date > end_date:
        raise typer.BadParameter("--start must not be after --end")

    from sentinel2.segment import segment_year

    segment_year(
        year, working_root, ksa_path, start_date, end_date, max_cloud_cover, model_name
    )


@app.command()
def accumulate(
    year: YearArg,
    working_root: WorkingRootOpt = DEFAULT_WORKING_ROOT,
    ksa_path: Annotated[
        Path, typer.Option(help="Kelp search area shapefile (defines the grid extent).")
    ] = DEFAULT_KSA_PATH,
) -> None:
    """Accumulate YEAR's segmented scenes into a Zarr store and export COGs."""
    import dask.distributed

    from sentinel2.accumulate import accumulate_year

    with dask.distributed.Client(processes=False) as client:
        typer.echo(f"Dask dashboard: {client.dashboard_link}")
        accumulate_year(year, working_root, ksa_path)


if __name__ == "__main__":
    app()
