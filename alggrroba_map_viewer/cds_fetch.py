"""Download an ERA5-Land subset with the locally configured CDS client."""

import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    import cdsapi

    query = json.loads(args.request.read_text(encoding="utf-8"))
    cdsapi.Client().retrieve("reanalysis-era5-land-timeseries", query, str(args.output))


if __name__ == "__main__":
    main()
