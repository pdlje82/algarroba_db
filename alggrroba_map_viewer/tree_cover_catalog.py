"""10 m cover releases shared by the lightweight viewer and the GIS worker."""
from collections import defaultdict
from pathlib import Path
import re

FOLDER = Path("sources/andarax/eco-structure")
# Su et al., Scientific Data (2025), Table 3. Zenodo CC BY 4.0.
TREE_IDS = {2017: 15032307, 2018: 15032393, 2019: 15032448, 2020: 15032488, 2021: 15032553}
TCD_FILENAME = re.compile(r"CLMS_HRLVLCC_TCD_S(20\d\d)_R10m_(E\d\dN\d\d)_03035_V01_R\d\d\.tif")


def tcd_files(directory):
    """Keep the latest revision per tile, only for complete mainland pairs."""
    directory = directory.resolve()
    files = defaultdict(dict)
    for path in sorted(directory.glob("*.tif")):
        if (match := TCD_FILENAME.fullmatch(path.name)) and path.resolve() == path and path.is_file():
            year, tile = match.groups()
            if tile in ("E31N16", "E32N16"):
                files[int(year)][tile] = path
    return {year: list(tiles.values()) for year, tiles in files.items() if len(tiles) == 2}


def additional_canopy(root):
    """Keep the Iberian baseline. Files in copernicus/history belong to 30 m only."""
    return {year: paths for year, paths in tcd_files(Path(root) / FOLDER / "copernicus").items()
            if year > max(TREE_IDS)}
