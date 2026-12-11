"""Map products exposed by the interactive importer."""

from itertools import combinations

SATELLITE = ("ndmi", "ndvi", "rgb")
TERRAIN = ("elevation", "hillshade", "slope", "aspect")
AERIAL = ("al20-pnoa-current", "al20-ams-series-b")
VECTORS = ("soils", "watercourses", "land-cover")
WEATHER = {"pti-weather": "pti", "era5-land-weather": "era5-land"}
GROUP_TERRAIN = "Landscape, terrain and soils"
GROUP_WATER = "Water, moisture and climate"
GROUP_VEGETATION = "Vegetation and ecosystem condition"
GROUP_BASE = "Reference maps"

GROUPS = (
    ("Satellite captures", (("ndvi", "Greenness · NDVI"), ("rgb", "Natural colour"), ("ndmi", "Vegetation moisture · NDMI"))),
    ("Aerial photography", ((AERIAL[0], "Current aerial mosaic"), (AERIAL[1], "Historical aerial photos · 1956–57"))),
    ("Terrain", tuple(zip(TERRAIN, ("Elevation", "Shaded relief", "Slope", "Slope aspect")))),
    ("Reference maps", (("soils", "Soils"), ("watercourses", "Watercourses"), ("land-cover", "Land-cover surveys"))),
    ("Weather packages", (("pti-weather", "PTI-grid rainfall and temperature"),
                          ("era5-land-weather", "ERA5-Land rainfall and temperature"))),
)
PRODUCTS = {key: title for _, items in GROUPS for key, title in items}


def selected_products(products, *, allow_empty=False):
    if not isinstance(products, (list, tuple)) or (not products and not allow_empty) or len(products) > len(PRODUCTS):
        raise ValueError("Select one or more map layers to import.")
    if any(not isinstance(key, str) or key not in PRODUCTS for key in products):
        raise ValueError("Select layers from the map import list.")
    return tuple(sorted(set(products)))


def preparation_options(products):
    flags = []
    for key in products:
        if key in SATELLITE:
            flags.extend(("--satellite-layer", key))
        elif key in TERRAIN:
            flags.extend(("--terrain-layer", key))
        elif key in AERIAL:
            flags.extend(("--aerial-layer", key))
        elif key in VECTORS:
            flags.append("--" + key)
        else:
            flags.extend(("--weather-provider", WEATHER[key]))
    return flags


def published_layers(product):
    if product in WEATHER:
        return {f"{WEATHER[product]}-{variable}" for variable in ("rain", "tmin", "tmax")}
    return {product}


CATALOG = [{"label": group, "items": [{"id": key, "label": label, "layers": sorted(published_layers(key))}
                                      for key, label in items]} for group, items in GROUPS]

LAYER_CATALOG = [
    {"id": key, "title": PRODUCTS[key], "group": group}
    for group, keys in (
        (GROUP_VEGETATION, ("ndvi", "rgb", *AERIAL, "land-cover")),
        (GROUP_WATER, ("ndmi", "watercourses")),
        (GROUP_TERRAIN, (*TERRAIN, "soils")),
    )
    for key in keys
] + [
    {"id": f"{provider}-{variable}", "title": f"{label} · {source}", "group": GROUP_WATER}
    for provider, source in (("pti", "PTI-grid"), ("era5-land", "ERA5-Land"))
    for variable, label in (("rain", "Rainfall"), ("tmin", "Minimum temperature"), ("tmax", "Maximum temperature"))
]


def satellite_checkpoint_keys(first, last, requested):
    other = sorted(set(SATELLITE) - set(requested))
    for size in range(len(other) + 1):
        for extra in combinations(other, size):
            yield f"{first}/{last}/{'-'.join(sorted((*requested, *extra)))}"
