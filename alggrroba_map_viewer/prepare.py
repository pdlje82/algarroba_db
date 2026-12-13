"""Build offline map packs through user-invoked preparation commands."""

import argparse
from contextlib import ExitStack
from datetime import date
import os
from pathlib import Path
import sys

from archive import data_directory, preparation_lock, relocate_archive
from import_products import AERIAL, SATELLITE, TERRAIN
from ndvi_extras import ARCHIVE as EXTRA_ARCHIVE, COMMAND as EXTRA_COMMAND
from ndvi_fill import ARCHIVE as NDVI_ARCHIVE, COMMAND as NDVI_COMMAND, PREVIEW_ARCHIVE as NDVI_PREVIEW

from mtn25 import ARCHIVE as MTN25_ARCHIVE, COMMAND as MTN25_COMMAND
from ndvi_series import COMMAND as SERIES_COMMAND, SOURCES as SERIES_SOURCES, TITLES as SERIES_TITLES, archive_name
from wildfire_data import COMMAND as WILDFIRE_COMMAND

# The QGIS distribution is used only for data preparation.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def iso_date(value):
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("Use a date in YYYY-MM-DD format.") from error


def regional_products(command):
    command.add_argument("--basemap-only", action="store_true", help="Prepare selected reference layers without satellite downloads")
    command.add_argument("--terrain", action="store_true", help="Download regional elevation and derive terrain layers")
    command.add_argument("--terrain-layer", action="append", choices=TERRAIN, help="Prepare selected regional terrain layers")
    command.add_argument("--aerial", action="store_true", help="Download current and 1956–57 regional aerial imagery")
    command.add_argument("--aerial-layer", action="append", choices=AERIAL, help="Prepare selected regional aerial imagery")
    command.add_argument("--soils", action="store_true", help="Clip the MITECO LUCDEME soil survey to the study area")
    command.add_argument("--watercourses", action="store_true", help="Clip the IGN watercourse inventory to the study area")
    command.add_argument("--land-cover", action="store_true", help="Prepare the six regional REDIAM land-cover surveys")
    command.add_argument("--satellite-layer", action="append", choices=SATELLITE, help="Prepare selected satellite layers")
    command.add_argument("--weather", type=Path, action="append", default=[],
                         help="Weather input manifest referencing a daily CSV, as documented in README")
    command.add_argument("--weather-provider", action="append", choices=("pti", "era5-land"),
                         help="Download the public weather inputs for the selected provider")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    relocate = commands.add_parser("relocate", help="Copy the prepared map archives to another disk and select that location")
    relocate.add_argument("destination", type=Path)
    alhama = commands.add_parser("alhama", help="Import the prepared Alhama QField layers")
    alhama.add_argument("qfield_folder", type=Path)
    alhama.add_argument("--resume", action="store_true")
    commands.add_parser("andarax-draft", help="Prepare the topographic boundary preview for the Alpujarra and Andarax valley")
    commands.add_parser("andarax-boundary", help="Add approved local areas and reuse saved Andarax maps")
    commands.add_parser(MTN25_COMMAND, help="Prepare the IGN 1:25,000 reference map for Andarax")
    terrain = commands.add_parser("terrain-3d", help="Prepare Andarax terrain and offline surroundings")
    terrain.add_argument("--refresh-osm", action="store_true", help="Refresh the saved OpenStreetMap extract")
    terrain.add_argument("--repair", action="store_true", help="Rebuild the terrain tiles from saved heights")
    andarax = commands.add_parser("andarax", help="Prepare selected maps for the approved Alpujarra–Andarax area")
    andarax.add_argument("--through", type=iso_date, default=date.today())
    regional_products(andarax)
    composite = commands.add_parser(NDVI_COMMAND, help="Build dated gap-filled NDVI for the approved Alpujarra–Andarax area")
    composite.add_argument("--local-preview", action="store_true", help=argparse.SUPPRESS)
    supplemental = commands.add_parser(EXTRA_COMMAND, help="Screen additional Andarax Sentinel-2 dates and compare Landsat gaps")
    supplemental.add_argument("--through", type=iso_date, default=date.today())

    series = commands.add_parser(SERIES_COMMAND, help="Build a regular NDVI series")
    modes = series.add_mutually_exclusive_group()
    modes.add_argument("--local-only", action="store_true", help="Build an unpublished monthly pilot from saved data")
    modes.add_argument("--restore-cutouts", action="store_true", help="Restore omitted parts of original Sentinel-2 crops without estimating gaps")
    series.add_argument("--source", choices=SERIES_SOURCES, default="saved")
    series.add_argument("--start", type=iso_date)
    series.add_argument("--through", type=iso_date, default=date.today())

    wildfire = commands.add_parser(WILDFIRE_COMMAND, help="Prepare Andarax fire perimeters and observed Landsat NDVI")
    wildfire.add_argument("--phase", choices=("all", "pilots", "catalog", "history", "comparisons"), default="all")

    climate = commands.add_parser("weather-sources", help="Download available public CSIC daily weather subsets for AL20")
    climate.add_argument("--provider", action="append", choices=("pti", "era5-land"))
    climate.add_argument("--through", type=iso_date)
    cds = commands.add_parser("weather-cds", help="Download the current ERA5-Land history using the local Copernicus token")
    cds.add_argument("--through", type=iso_date)
    region = commands.add_parser("al20", help="Prepare the AL20 basemap and selected satellite intervals")
    region.add_argument("--start", type=iso_date)
    region.add_argument("--through", type=iso_date)
    region.add_argument("--resume", action="store_true")
    region.add_argument("--refresh", action="store_true")
    region.add_argument("--append", action="store_true", help="Append complete assets to a published archive without copying it")
    region.add_argument("--pause-file", type=Path, help="In append mode, publish progress and pause when this file exists")
    region.add_argument("--publish-every", type=int, default=0, metavar="WINDOWS",
                        help="Publish this many completed satellite windows at a time in append mode")
    region.add_argument("--prioritize-years", action="store_true",
                        help="Publish a capture for each missing year before processing the remaining windows")
    region.add_argument("--continue-on-source-error", action="store_true",
                        help="Record failed windows as unprepared and continue with later ones")
    regional_products(region)
    args = parser.parse_args()
    try:
        directory = os.environ.get("MAP_VIEWER_DATA_DIR")
        args.data_dir = (args.data_dir or (Path(directory) if directory else data_directory())).resolve()
        if args.command == "relocate":
            target = relocate_archive(args.data_dir, args.destination)
            print(f"Verified and selected map archives in {target}", flush=True)
            return 0
        args.data_dir.mkdir(parents=True, exist_ok=True)
        if args.command == "terrain-3d":
            from terrain import run_preparation
            run_preparation(args.data_dir, refresh=args.refresh_osm, repair=args.repair)
            return 0
        if args.command == "weather-cds":
            from cds_weather import download_current_era5
            download_current_era5(args.data_dir, args.through)
            return 0
        if args.command == "weather-sources":
            from weather_sources import download_weather
            for provider in dict.fromkeys(args.provider or ("pti", "era5-land")):
                download_weather(args.data_dir, provider, args.through)
            return 0
        filename = args.command + ".sqlite"
        if args.command == NDVI_COMMAND:
            filename = NDVI_PREVIEW if args.local_preview else NDVI_ARCHIVE
        elif args.command == EXTRA_COMMAND:
            filename = EXTRA_ARCHIVE
        elif args.command == SERIES_COMMAND:
            if (args.local_only or args.restore_cutouts) and args.source != "monthly":
                raise ValueError("--local-only and --restore-cutouts are available with --source monthly.")
            filename = archive_name(args.source)
            if args.local_only:
                filename = filename.removesuffix(".sqlite") + ".pilot.sqlite"
        elif args.command == "andarax-boundary":
            filename = "andarax.sqlite"
        elif args.command == MTN25_COMMAND:
            filename = MTN25_ARCHIVE
        target = args.data_dir / filename
        # The monthly pilot, source repair and release share the dated observation cache.
        lock_target = args.data_dir / archive_name("monthly") if args.command == SERIES_COMMAND and args.source == "monthly" else target
        with ExitStack() as locks:
            if args.command == SERIES_COMMAND and not (args.local_only or args.restore_cutouts):
                from satellite_import import shared_hls_access
                locks.enter_context(shared_hls_access(args.data_dir, args.source))
            locks.enter_context(preparation_lock(lock_target))
            if args.command == "alhama":
                from alhama import build_alhama
                build_alhama(args.qfield_folder.resolve(), target, resume=args.resume)
            elif args.command == "andarax-draft":
                from andarax_draft import build_preview
                build_preview(args.data_dir, target)
            elif args.command == "andarax":
                from andarax import build_andarax
                build_andarax(args, target)
            elif args.command == "andarax-boundary":
                from andarax import update_andarax_boundary
                update_andarax_boundary(args.data_dir, target)
            elif args.command == MTN25_COMMAND:
                from mtn25 import build_reference
                build_reference(args.data_dir, target)
            elif args.command == NDVI_COMMAND:
                from ndvi_composite import build_composite
                build_composite(args.data_dir, target, preview=args.local_preview)
            elif args.command == WILDFIRE_COMMAND:
                from wildfire_prepare import prepare_wildfires
                prepare_wildfires(args.data_dir, args.phase)
            elif args.command == SERIES_COMMAND:
                if args.source == "monthly":
                    from ndvi_monthly import build_monthly, restore_cutouts
                    if args.restore_cutouts:
                        restore_cutouts(args.data_dir, args.through, start=args.start)
                    else:
                        build_monthly(args.data_dir, target, args.through, start=args.start, backfill=not args.local_only)
                else:
                    from ndvi_regular import build_series
                    build_series(args.data_dir, target, args.source, args.start, args.through, title=SERIES_TITLES[args.source])
            elif args.command == EXTRA_COMMAND:
                from ndvi_extra_screen import build_extra_ndvi
                build_extra_ndvi(args.data_dir, target, args.through)
            else:
                from regional import build_region
                build_region(args)
    except (OSError, RuntimeError, ValueError, ImportError) as error:
        print(f"Map preparation stopped. {error}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
