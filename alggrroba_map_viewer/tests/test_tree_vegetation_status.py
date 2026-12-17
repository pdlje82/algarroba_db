"""Detect changed regional tree inputs without reading raster pixels."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from archive import write_record
import regional_dynamics
import tree_vegetation as vegetation


class TreeVegetationStatus(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.block = {"id": "34010404013", "key": "mainland"}
        self.db = regional_dynamics.destination(self.root, self.block)
        (self.db.parent / "values" / self.db.stem).mkdir(parents=True)
        self.published = self.enterContext(patch.object(vegetation, "_published"))
        self.revision = 0

    def frame(self, name, year, version=1):
        key = f"eco-{name}"
        asset = f"{key}-{year}-v{version}"
        path = Path("values") / self.db.stem / f"{asset}.tif"
        (self.db.parent / path).touch()
        values = {"path": path.as_posix(), "crs": "25830", "shape": [2, 2],
                  "transform": [510000, 30, 0, 4100000, 0, -30], "bands": [{"name": name}]}
        frame = {"captured": f"{year}-12-31", "asset": asset, "values": values}
        return key, {"id": key}, frame, self.db, self.block, {}

    def publish(self, *rows):
        self.published.return_value = rows
        self.revision += 1
        write_record(self.root / regional_dynamics.STATUS, {"revision": str(self.revision)})

    def test_unrelated_year_and_unselected_inputs_leave_scores_current(self):
        weights = {"canopy": 80, "summer": 20, "amplitude": 0}
        summer = self.frame("summer", 2020)
        self.publish(summer, self.frame("amplitude", 2020), self.frame("summer", 2022))
        saved = vegetation.vegetation_check(self.root, [2020, 2021], weights)
        self.assertEqual(set(saved), {"2020", "2021"})
        self.publish(self.frame("summer", 2022, 2), self.frame("amplitude", 2020, 2),
                     self.frame("annual", 2021), summer)
        self.assertEqual(vegetation.changed_years(self.root, saved, weights), [])

    def test_new_and_withdrawn_maps_change_only_their_own_years(self):
        weights = {"height": 80, "amplitude": 20}
        unchanged = self.frame("amplitude", 2019)
        self.publish(unchanged, self.frame("amplitude", 2020))
        saved = vegetation.vegetation_check(self.root, [2021, 2020, 2019], weights)
        self.publish(unchanged, self.frame("amplitude", 2021))
        self.assertEqual(vegetation.changed_years(self.root, saved, weights), ["2020", "2021"])
        refreshed = vegetation.vegetation_check(self.root, saved, weights)
        self.assertEqual(vegetation.changed_years(self.root, refreshed, weights), [])

    def test_published_variability_supersedes_reconstruction_once_per_block(self):
        old = [self.frame("annual", year) for year in range(2018, 2021)] + [self.frame("median", 2020)]
        self.publish(*old)
        self.assertEqual(len(vegetation.published_vegetation(self.root)[2020]["stability"][0].files), 4)
        self.publish(*old, self.frame("stability", 2020))
        single, = vegetation.published_vegetation(self.root)[2020]["stability"]
        file, = single.files
        self.assertEqual(file.stem, "eco-stability-2020-v1")

    def test_stability_needs_a_median_and_all_three_annual_maps(self):
        weights = {"canopy": 90, "stability": 10}
        annual = {year: self.frame("annual", year) for year in range(2017, 2023)}
        masks = [self.frame("median", year) for year in (2019, 2020, 2022)]
        years = [2019, 2020, 2021, 2022]
        self.publish(*annual.values(), *masks)
        saved = vegetation.vegetation_check(self.root, years, weights)
        annual[2019] = self.frame("annual", 2019, 2)
        self.publish(*annual.values(), *masks)
        # 2021 lacks a median. The 2022 window starts in 2020.
        self.assertEqual(vegetation.changed_years(self.root, saved, weights), ["2019", "2020"])
        saved = vegetation.vegetation_check(self.root, years, weights)
        masks.append(self.frame("median", 2021))
        self.publish(*annual.values(), *masks)
        self.assertEqual(vegetation.changed_years(self.root, saved, weights), ["2021"])
        saved = vegetation.vegetation_check(self.root, years, weights)
        del annual[2017]
        self.publish(*annual.values(), *masks)
        self.assertEqual(vegetation.changed_years(self.root, saved, weights), ["2019"])


if __name__ == "__main__":
    unittest.main()
