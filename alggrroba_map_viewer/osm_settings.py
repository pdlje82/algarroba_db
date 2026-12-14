"""Display preferences for the offline OpenStreetMap study overlay."""

from archive import OSM_SETTINGS, preparation_lock, read_record, write_record

SWITCHES = {"enabled", "places", "water", "settlements", "roads", "streets", "paths"}


def checked_settings(settings):
    if not isinstance(settings, dict) or set(settings) != SWITCHES | {"opacity"}:
        raise ValueError("Provide the complete OpenStreetMap selection.")
    if any(type(settings[key]) is not bool for key in SWITCHES):
        raise ValueError("OpenStreetMap switches must be on or off.")
    if type(settings["opacity"]) is not int or not 0 <= settings["opacity"] <= 100:
        raise ValueError("Choose an OpenStreetMap opacity from 0 to 100 percent.")
    return settings


def read_osm_settings(root):
    settings = read_record(root / OSM_SETTINGS)
    return None if settings == {} else checked_settings(settings)


def store_osm_settings(root, settings):
    path = root / OSM_SETTINGS
    with preparation_lock(path):
        write_record(path, checked_settings(settings))
    return settings
