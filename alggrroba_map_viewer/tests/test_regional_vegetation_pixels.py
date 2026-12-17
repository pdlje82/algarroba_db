"""Inspect the displayed vegetation release on either side of the original map."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    import numpy as np
    from osgeo import gdal
except ImportError as error:
    raise unittest.SkipTest("Run the raster tests with QGIS Python.") from error

from archive import ArchiveWriter, write_record
import eco_pixels
from geodata import NODATA, keep_values, make_raster
import regional_pixels
import regional_runtime

CODE = "34010404013"
OTHER = "34010404088"
KEY = regional_runtime.selection_key([CODE])
VIEWS = ("annual", "amplitude", "summer", "median", "sensitivity", "trend", "winter", "contrast", "quality", "stability")


def polygon(left, right):
    return {"type": "Polygon", "coordinates": [[
        [left, 36.9], [left, 37.1], [right, 37.1], [right, 36.9], [left, 36.9],
    ]]}


def source(path, left, value, regional=False):
    """Two bands distinguish the displayed observed map from supported estimates."""
    layers, assets = [], {}
    bounds = [left, 36.9, left + .2, 37.1]
    with ArchiveWriter(path) as writer:
        for i, view in enumerate(VIEWS):
            layer = "eco-" + view
            day = "2021-12-31" if regional and view == "trend" else "2025-12-31"
            unit = {"trend": "NDVI/decade", "quality": "%"}.get(view, "NDVI")
            asset = layer + "-" + day[:4] + ("-extension" if regional else "-base")
            raster = np.full((2, 2, 2), .99, dtype=np.float32)
            raster[0] = [[value + i / 100, NODATA], [0., value]]
            ds = make_raster(bounds, raster, 4326, [layer, "estimates"], [unit, unit])
            values = keep_values(path, asset, ds)
            with writer.write_asset(asset, {}, allow_empty=True):
                pass
            assets[view] = (path, asset)
            layers.append(dict(id=layer, frames=[dict(asset=asset, captured=day, interval="year", values=values)]))
        meta = dict(regionalKey="grid", monthlyRelease=False, years=[*range(2008, 2015), 2021]) if regional else {}
        writer.publish(dict(title="Fixture", bounds=bounds, boundary=polygon(left, left+.2), layers=layers,
                            base="eco-annual", start="2008-01-01", end="2025-12-31", coverage=[],
                            revision="fixture", **meta))
    return assets


def request(view="annual", **changes):
    return {"archive": "andarax", "asset": f"rg-{KEY}-{view}-2025-12-31", "regionalRevision": "current",
            "layer": "eco-"+view, "captured": "2025-12-31", "interval": "year", **changes}


class VegetationReadings(unittest.TestCase):
    def setUp(self):
        gdal.UseExceptions()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        name = "andarax.eco.sqlite"
        self.original = source(self.root / name, -3.0, .1)
        self.extra = source(self.root / "regional/dynamics" / CODE / "mainland" / name, -2.8, .4, True)
        write_record(self.root / "regional/municipalities.geojson", {"features": [
            {"properties": {"id": CODE}, "geometry": polygon(-3, -2.6)},
            {"properties": {"id": OTHER}, "geometry": polygon(-2.6, -2.4)},
        ]})
        self.entries = {request(v)["asset"]: [self.original[v], self.extra[v]] for v in VIEWS}
        self.enterContext(patch.dict(regional_runtime._vegetation, clear=True))
        regional_runtime.remember_vegetation(self.root, "current", self.entries, {})
        regional_runtime.remember_vegetation(self.root, "earlier", {request()["asset"]: [self.original["annual"]]}, {})
        self.enterContext(patch.object(regional_pixels, "_single", eco_pixels._inspect))
        self.enterContext(patch.object(eco_pixels, "_single", eco_pixels._inspect))
        self.enterContext(patch.object(eco_pixels, "_many",
            lambda *args: eco_pixels._inspect_many(*args)["readings"]))

    def test_all_displayed_layers_and_each_local_trend_endpoint(self):
        for i, view in enumerate(VIEWS):
            with self.subTest(view=view):
                body = request(view, lon=-2.75, lat=37.05)
                data = eco_pixels.block(self.root, body)
                self.assertEqual(data["layer"], "eco-"+view)
                self.assertAlmostEqual(data["values"][0], .4+i/100)
                self.assertTrue(data["provisional"])
                original = eco_pixels.block(self.root, {**body, "lon": -2.95})
                self.assertAlmostEqual(original["values"][0], .1+i/100)
                self.assertFalse(original["provisional"])
                self.assertEqual(data["unit"], {"trend": "NDVI/decade", "quality": "%"}.get(view, "NDVI"))
                if view == "trend":
                    self.assertEqual(data["captured"], "2021-12-31")
                    self.assertEqual(data["eligibleYears"], [*range(2008, 2015), 2021])
                    self.assertEqual(original["captured"], "2025-12-31")

    def test_probe_order_and_valid_zero_differ_from_missing_cells(self):
        points = [dict(lon=x, lat=y) for x, y in (
            (-2.75, 37.05), (-2.95, 37.05), (-2.65, 37.05), (-2.75, 36.95), (-2.55, 37.05))]
        data = eco_pixels.block(self.root, request(points=points))["readings"]
        self.assertEqual([r.get("values") for r in data], [[.4], [.1], [None], [0.], None])
        self.assertFalse(data[-1]["available"])

    def test_no_newer_values_leak_into_older_or_unselected_frames(self):
        body = request(lon=-2.75, lat=37.05)
        old = eco_pixels.block(self.root, {**body, "regionalRevision": "earlier"})
        self.assertFalse(old["available"])
        for bad in (dict(layer="eco-median"), dict(captured="2024-12-31"), dict(regionalRevision="expired"),
                    dict(archive="../test"), dict(regionalRevision=None)):
            with self.assertRaises(ValueError):
                eco_pixels.block(self.root, {**body, **bad})
        self.entries[body["asset"]] = [(self.extra["annual"][0], "obsolete-annual")]
        self.assertFalse(eco_pixels.block(self.root, body)["available"])
        self.entries[body["asset"]] = [self.extra["summer"]]
        self.assertFalse(eco_pixels.block(self.root, body)["available"])
        # An earlier annual frame can never use the current year's data.
        asset = f"rg-{KEY}-annual-2024-12-31"
        self.entries[asset] = [self.extra["annual"]]
        earlier = eco_pixels.block(self.root, {**body, "asset": asset, "captured": "2024-12-31"})
        self.assertFalse(earlier["available"])
