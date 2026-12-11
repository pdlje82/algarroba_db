"""Build offline map packs through user-invoked preparation commands."""

import argparse
from datetime import date
import os
from pathlib import Path
import sys

from archive import data_directory, preparation_lock, relocate_archive
from import_products import AERIAL, TERRAIN

# The QGIS distribution is used only for data preparation.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def iso_date(value):
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("Use a date in YYYY-MM-DD format.") from error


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
    region.add_argument("--basemap-only", action="store_true", help="Prepare regional reference layers without a satellite download")
    region.add_argument("--terrain", action="store_true", help="Download regional elevation and derive terrain layers")
    region.add_argument("--terrain-layer", action="append", choices=TERRAIN, help="Prepare selected regional terrain layers")
    region.add_argument("--aerial", action="store_true", help="Download current and 1956–57 regional aerial imagery")
    region.add_argument("--aerial-layer", action="append", choices=AERIAL, help="Prepare selected regional aerial imagery")
    region.add_argument("--soils", action="store_true", help="Clip the MITECO LUCDEME soil survey to AL20")
    region.add_argument("--watercourses", action="store_true", help="Clip the IGN watercourse inventory to AL20")
    region.add_argument("--land-cover", action="store_true", help="Prepare the six regional REDIAM land-cover surveys")
    region.add_argument("--satellite-layer", action="append", choices=("ndvi", "rgb", "ndmi"),
                        help="Prepare selected satellite layers. With no selection, prepare all three.")
    region.add_argument("--weather", type=Path, action="append", default=[],
                        help="Weather input manifest referencing a daily CSV, as documented in README")
    region.add_argument("--weather-provider", action="append", choices=("pti", "era5-land"),
                        help="Download the public weather inputs for the selected provider")
    args = parser.parse_args()
    try:
        directory = os.environ.get("MAP_VIEWER_DATA_DIR")
        args.data_dir = (args.data_dir or (Path(directory) if directory else data_directory())).resolve()
        if args.command == "relocate":
            target = relocate_archive(args.data_dir, args.destination)
            print(f"Verified and selected map archives in {target}", flush=True)
            return 0
        args.data_dir.mkdir(parents=True, exist_ok=True)
        if args.command == "weather-cds":
            from cds_weather import download_current_era5
            download_current_era5(args.data_dir, args.through)
            return 0
        if args.command == "weather-sources":
            from weather_sources import download_weather
            for provider in dict.fromkeys(args.provider or ("pti", "era5-land")):
                download_weather(args.data_dir, provider, args.through)
            return 0
        target = args.data_dir / (args.command + ".sqlite")
        with preparation_lock(target):
            if args.command == "alhama":
                from alhama import build_alhama
                build_alhama(args.qfield_folder.resolve(), target, resume=args.resume)
            elif args.command == "andarax-draft":
                from andarax_draft import build_preview
                build_preview(args.data_dir, target)
            else:
                from regional import build_region
                build_region(args)
    except (OSError, RuntimeError, ValueError, ImportError) as error:
        print(f"Map preparation stopped. {error}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
