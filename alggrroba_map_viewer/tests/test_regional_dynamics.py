"""Cross-check publication boundaries and the background follower without using the user's archive."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

from archive import write_record
import regional_dynamics as dynamics
import regional_vegetation as display
import regional_runtime as runtime
from regional_ndvi import FOLDER as monthly_folder
from ndvi_series import archive_name

CODE, OTHER = runtime.PILOT


def sample_block(years=(2019, 2020, 2021), final=False, key="mainland"):
    frames = [{"asset": f"month-{year}-{i}", "captured": f"{year}-{i:02}-15"}
              for year in years for i in range(1, 13)]
    return dict(id=CODE, key=key, blockCount=1, complete=final,
                manifest=dict(monthlyRelease=final, title="Example", regionalKey=key, layers=[dict(frames=frames)]))


def result(block, years, ids):
    source = block["manifest"]
    return dict(regionalKey=block["key"], method=dynamics.METHOD, years=years,
                monthlyRelease=source["monthlyRelease"], inputs=dynamics.year_inputs(source),
                fireRevision="burns", bounds=[-2.8, 36.9, -2.7, 37],
                layers=[dict(id=layer, frames=[dict(captured=f"{years[-1]}-12-31", asset="extension-"+layer,
                                                     values={"path":"private.tif"})]) for layer in ids])


class RegionalPublicationTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.block = sample_block()
        self.target = dynamics.destination(self.root, self.block)
        self.target.parent.mkdir(parents=True)
        self.target.touch()
        self.town = dict(id=CODE, area=20, overlap=1)
        self.enterContext(patch.dict(runtime._vegetation, {}, clear=True))

    def view(self, built, year=2021, fire="burns"):
        layers = [dict(id=lid, frames=[dict(captured=f"{year}-12-31", asset="original-"+lid,
                                            values=dict(path="original.tif"), coverage=70)]) for lid in dynamics.LAYERS]
        region = dict(ids=[CODE], municipalities=[self.town], key=runtime.selection_key([CODE]),
                      fires=dict(revision=fire))
        with patch.object(display, "read_manifest", return_value=built):
            display.attach(self.root, dict(layers=layers, regional=region), [self.block])
        return {l["id"]:l["frames"] for l in layers}

    def test_calendar_and_fingerprints_follow_actual_months(self):
        monthly = self.block["manifest"]
        published = monthly["layers"][0]["frames"]
        self.assertEqual(dynamics.eligible_years(monthly), [2019, 2020, 2021])
        valid = dynamics.year_inputs(monthly)
        previous = published.pop(11)
        changed = dynamics.year_inputs(monthly)
        self.assertNotIn("2019", changed)
        self.assertNotEqual(changed["2020"], valid["2020"])
        self.assertEqual(changed["2021"], valid["2021"])
        published.insert(0, previous)
        self.assertEqual(dynamics.year_inputs(monthly), valid)
        published.append(previous)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            dynamics.eligible_years(monthly)

    def test_upgrade_keeps_older_outputs_visible_until_new_layers_are_published(self):
        older = result(self.block, [2019,2020,2021], ["eco-annual"])
        self.assertTrue(dynamics.fits(older, self.block["manifest"]))
        self.assertFalse(dynamics.current(older, self.block["manifest"], {"revision": "burns"}))
        frames = self.view(older)
        self.assertIn("regionalTile", frames["eco-annual"][0])
        self.assertNotIn("regionalTile", frames["eco-winter"][0])

    def test_complete_release_mosaics_all_ten_with_original_exports_and_immutable_sources(self):
        self.block["manifest"]["monthlyRelease"] = True
        built = result(self.block, [2019,2020,2021], dynamics.LAYERS)
        frames = self.view(built)
        for key in dynamics.LAYERS:
            frame, = frames[key]
            self.assertTrue(frame["regionalDynamics"]["complete"])
            self.assertEqual(frame["values"]["path"], "original.tif")
            self.assertEqual(runtime.mosaic_entries(self.root, frame["regionalRevision"], frame["regionalTile"]),
                             [(self.root / "andarax.eco.sqlite", "original-"+key), (self.target, "extension-"+key)])
            entries = runtime.mosaic_entries(self.root, frame["regionalRevision"], frame["regionalTile"], (8,0,0))
            self.assertEqual(len(entries), 1)
        # Exact source list is keyed by revision, not the most recently viewed selection.
        annual = frames["eco-annual"][0]
        self.assertIsNone(runtime.mosaic_entries(self.root, "unknown", annual["regionalTile"]))

    def test_interim_maps_cannot_create_false_zero_sensitivity_or_unchecked_fire_windows(self):
        built = result(self.block, [2019,2020,2021], dynamics.LAYERS)
        frames = self.view(built, fire="new-catalogue")
        self.assertNotIn("regionalTile", frames["eco-sensitivity"][0])
        self.assertNotIn("regionalTile", frames["eco-median"][0])
        self.assertNotIn("regionalTile", frames["eco-stability"][0])
        self.assertEqual(frames["eco-annual"][0]["regionalDynamics"]["provisional"],1)
        self.assertFalse(frames["eco-annual"][0]["regionalDynamics"]["complete"])
        # An updated 2019 input leaves the ordinary 2021 map available.
        self.block["manifest"]["layers"][0]["frames"][0]["asset"] = "new-source"
        frames = self.view(built)
        self.assertIn("regionalTile", frames["eco-annual"][0])
        self.assertNotIn("regionalTile", frames["eco-median"][0])
        self.assertNotIn("regionalTile", frames["eco-stability"][0])
        self.assertNotIn("regionalTile", frames["eco-trend"][0])

    def test_outside_selected_original_area_exposes_no_other_towns_or_exports(self):
        self.town["overlap"] = 0
        self.block["blockCount"] = 2
        self.block["manifest"]["monthlyRelease"] = True
        built = result(self.block, [2019,2020,2021], dynamics.LAYERS)
        frames = self.view(built, year=2022)
        trend, = frames["eco-trend"]
        self.assertEqual(trend["captured"], "2022-12-31")
        self.assertEqual(trend["regionalDynamics"]["lastYear"],2021)
        self.assertNotIn("values", trend)
        self.assertTrue(trend["regionalOnly"])
        self.assertFalse(trend["regionalDynamics"]["complete"])
        self.assertEqual(runtime.mosaic_entries(self.root, trend["regionalRevision"], trend["regionalTile"]),
                         [(self.target, "extension-eco-trend")])
        self.assertEqual(frames["eco-annual"][0]["regionalDynamics"]["municipalities"], [CODE])
        self.assertNotIn("regionalTile", frames["eco-annual"][1])

    def test_trend_counts_actual_annual_maps_across_discontinuous_blocks(self):
        years = [2008, 2009, 2010, 2011, 2012, 2020, 2021, 2022, 2023]
        self.block = sample_block(years)
        self.block["blockCount"] = 2
        second = sample_block(years, final=True, key="mainland-1-2")
        second["blockCount"] = 2
        other = sample_block(years, final=True)
        other["id"] = OTHER
        extra = dynamics.destination(self.root, second)
        extra.parent.mkdir(parents=True)
        extra.touch()

        def published(block, observed):
            built = result(block, years, ["eco-annual", "eco-trend"])
            template = built["layers"][0]["frames"][0]
            built["layers"][0]["frames"] = [dict(template, captured=f"{y}-12-31") for y in observed]
            return built

        # 2008 has all monthly files in both blocks but only one annual estimate.
        saved = {self.target: published(self.block, years), extra: published(second, years[1:])}
        layers = []
        with patch.object(display, "read_manifest", side_effect=saved.__getitem__):
            display.assemble(self.root, layers, "test", [self.block, second, other], [self.town], "burns")
        trend = next(row for row in layers if row["id"] == "eco-trend")
        self.assertEqual(trend["dynamicsInputs"], dict(blocks=2, fullYears=2, validated=1))
        info = trend["frames"][0]["regionalDynamics"]
        self.assertEqual((info["blocks"], info["provisional"]), (2,1))
        self.assertEqual((info["minYears"], info["maxYears"]), (8,9))
        self.assertEqual(info["yearBlockCounts"], {y: 1 if y == 2008 else 2 for y in years})

    def test_follow_published_inputs_after_new_source_and_skip_unchanged_files(self):
        folder = self.root / monthly_folder / CODE / "mainland"
        folder.mkdir(parents=True)
        archive = folder / archive_name("monthly")
        archive.touch()
        stop = Mock()
        stop.is_set.return_value = False
        visits = []
        def check(_):
            visits.append(1)
            if len(visits) == 2:
                archive.with_name(archive.name+"-wal").write_bytes(b"added")
            if len(visits) == 3:
                stop.is_set.return_value = True
        stop.wait.side_effect = check
        with patch.object(runtime,"active",return_value=[CODE]), patch("eco_api.worker",return_value={"state":"waiting"}) as worker:
            dynamics.watch(self.root,stop)
        self.assertEqual(worker.call_count,2)
        worker.assert_called_with(self.root,"regional-dynamics",dict(ids=[CODE]))

    def test_ready_waits_for_every_selected_extension_and_all_its_blocks(self):
        complete = sample_block(final=True)
        with patch.object(runtime, "products", return_value=[complete]), \
             patch.object(dynamics, "read_manifest", return_value={}), \
             patch.object(dynamics, "current", return_value=True):
            self.assertEqual(dynamics.prepare(self.root, [CODE, OTHER])["state"], "waiting")
            complete["blockCount"] = 2
            self.assertEqual(dynamics.prepare(self.root, [CODE])["state"], "waiting")
            complete["blockCount"] = 1
            self.assertEqual(dynamics.prepare(self.root, [CODE])["state"], "ready")

    def test_unreadable_output_does_not_break_other_vegetation_maps(self):
        with patch.object(runtime, "products", return_value=[self.block]), \
             patch.object(dynamics, "read_manifest", side_effect=ValueError("Invalid archive")):
            status = dynamics.prepare(self.root, [CODE])
        self.assertEqual((status["state"],status["done"],status["total"]), ("error",0,1))
        with patch.object(display, "read_manifest", side_effect=ValueError("Invalid archive")):
            self.assertEqual(list(display._published(self.root, [self.block], "burns")), [])

    def test_lock_and_budget_protect_other_jobs(self):
        write_record(self.root / dynamics.STATUS, dict(state="running", revision="old"))
        with dynamics.preparation_lock(self.root / dynamics.LOCK), patch.object(runtime, "products") as lookup:
            self.assertEqual(dynamics.prepare(self.root, [CODE])["state"],"running")
            lookup.assert_not_called()
        with patch("regional_jobs.space",return_value={"blocked":"Reserved space"}), \
             patch.object(dynamics, "read_manifest",return_value={}), \
             patch.object(runtime, "products",return_value=[self.block]), \
             patch("regional_dynamics_worker.build_block") as build:
            state = dynamics.prepare(self.root, [CODE])
            self.assertEqual(state["state"], "error")
            self.assertEqual(state["error"],"Reserved space")
            self.assertEqual(state["revision"],"old")
            build.assert_not_called()
