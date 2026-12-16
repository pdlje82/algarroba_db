"""Exercise the local analysis API with temporary archives and no external downloads."""
import json
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import eco_api as api
import eco_worker
from archive import ArchiveWriter, preparation_active, preparation_lock, write_record
from server import MapServer, TRANSPARENT


class EcoTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.data = self.root / api.DATA
        self.data.mkdir(parents=True)
        self.server = self.enterContext(MapServer(0, self.root, self.root))
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        self.worker = self.enterContext(patch("eco_api.worker"))
        self.enterContext(patch("eco_api.shutil.disk_usage", return_value=SimpleNamespace(free=100_000_000_000)))

    def request(self, action, body=None, status=200, token=True):
        headers = {"Origin": self.origin, "Content-Type": "application/json"}
        if token:
            headers["X-Map-Import-Token"] = self.server.import_token
        data = None
        if body is not None:
            data = json.dumps(body).encode() if token else b""
        request = Request(self.origin + "/api/eco/" + action, data=data, headers=headers)
        try:
            response = urlopen(request, timeout=4)
        except HTTPError as error:
            response = error
        with response:
            value = json.load(response) if response.headers.get_content_type() == "application/json" else response.read()
            self.assertEqual(response.status, status, value)
            return value

    def test_status_and_interrupted_preparation(self):
        status = self.request("status", token=False)
        self.assertEqual(status["token"], self.server.import_token)
        self.assertEqual([s["state"] for s in status["sources"]], ["missing"] * len(api.PRODUCTS))
        write_record(self.data / "status.json", {"state": "running"})
        self.assertEqual(self.request("status")["state"], "failed")
        with preparation_lock(self.data / "building"):
            self.assertEqual(self.request("status")["state"], "running")

    def test_inspection_is_local_and_preserves_nulls(self):
        shape = {"type": "Point", "coordinates": [-2.7, 36.91]}
        body = {"geometry": {**shape, "ignore": "unused"}}
        self.request("inspect", body, 403, token=False)
        for coordinates in ([0, 0], [False, 36.91], [-2.7, float("nan")], [], "coordinates"):
            self.request("inspect", {"geometry": {**shape, "coordinates": coordinates}}, 400)
        self.worker.assert_not_called()
        result = {"cells": 1, "series": [{"date": "2018-03", "ndvi": None, "coverage": 0, "rain": 0}],
                  "years": [{"year": 2018, "values": {"eco-annual": None}}]}
        self.worker.return_value = result
        self.assertEqual(self.request("inspect", body), result)
        self.worker.assert_called_once_with(self.root, "inspect", {"geometry": shape})
        self.worker.side_effect = ValueError("Outside study area")
        self.assertIn("Outside", self.request("inspect", body, 400)["error"])

    def test_probe_capability_and_bounded_authenticated_batch(self):
        with urlopen(self.origin + "/api/map-notes", timeout=4) as response:
            self.assertTrue(json.load(response)["probeBatch"])
        point = {"lon": -2.75, "lat": 36.9}
        body = {"asset": "rg-1-rainmonthly-2010-03-01", "points": [point]}
        self.request("pixels", body, 403, token=False)
        for points in (None, {}, [], [point] * 65):
            self.request("pixels", {**body, "points": points}, 400)
        self.request("pixels", {**body, **point}, 400)
        with patch("regional_runtime.rain_pixel", return_value={"available": True, "values": [0]}) as read:
            cells = self.request("pixels", {**body, "points": [point] * 64})["readings"]
            self.assertEqual(len(cells), 64)
            self.assertTrue(all(c["values"] == [0] for c in cells))
            read.assert_called_with(self.root, {"asset": body["asset"], **point, "compact": True})

    def test_terrain_queries_and_fire_scope(self):
        for endpoint in ("pixels", "surface", "inspect", "daily-rain"):
            self.request(endpoint, {}, 403, token=False)
        self.request("inspect", {"whole": True, "terrain": "north"}, 400)
        self.request("inspect", {"fireId": "unknown"}, 400)
        self.worker.assert_not_called()
        self.worker.return_value = {"cells": 123}
        terrain = {"directions": [0, 1, 7], "maxSlope": 15}
        self.request("inspect", {"whole": True, "terrain": terrain, "compare": True})
        self.worker.assert_called_once_with(self.root, "inspect", {"geometry": None, "terrain": terrain, "compare": True})
        with patch("eco_api.product", return_value={"fires": {"one": {}}}):
            self.request("inspect", {"fireId": "one", "terrain": terrain})
        self.worker.assert_called_with(self.root, "inspect", {"geometry": None, "fire_id": "one", "terrain": terrain})

    def test_daily_history_shares_the_map_selection_and_preserves_missing_days(self):
        shape = {"type": "Point", "coordinates": [-2.7, 36.91]}
        self.request("daily-rain", {"geometry": {**shape, "coordinates": [0, 0]}}, 400)
        self.request("daily-rain", {"fireId": "absent"}, 400)
        self.worker.assert_not_called()
        days = {"start": "2020-01-01", "end": "2020-01-03", "series": {"selected": [0, None, 1.2]}}
        self.worker.return_value = days
        self.assertEqual(self.request("daily-rain", {"geometry": shape}), days)
        self.worker.assert_called_once_with(self.root, "daily-rain", {"geometry": shape})
        terrain = {"minSlope": 10}
        with patch("eco_api.product", return_value={"fires": {"one": {}}}):
            self.request("daily-rain", {"fireId": "one", "terrain": terrain, "compare": True})
        self.worker.assert_called_with(self.root, "daily-rain",
                                       {"geometry": None, "fire_id": "one", "terrain": terrain, "compare": True})

    def test_rain_period_preview_is_local_and_requires_monthly_source(self):
        (self.root / "andarax.sqlite").touch()
        rain = {"months": [12, 1, 2], "periodA": [2009, 2016], "periodB": [2017, 2025]}
        body = {"jobs": ["rain"], "rain": rain}
        self.assertIn("monthly rainfall", self.request("preview", body)["blocked"])
        (self.root / api.PRODUCTS["rain"]).touch()
        plan = self.request("preview", body)
        self.assertNotIn("blocked", plan)
        self.assertEqual(plan["downloadBytes"], 0)
        self.request("preview", {**body, "rain": {**rain, "periodA": [2009, 2017]}}, 400)
        self.worker.assert_not_called()

    def test_dependencies_storage_and_duplicate_start(self):
        options = {"jobs": ["trees", "trees"]}
        self.assertEqual(api.selection(self.root, options)["jobs"], ["dynamics", "structure", "trees"])
        self.assertIn("blocked", self.request("preview", options))
        (self.root / "andarax.sqlite").touch()
        self.assertIn("Monthly", self.request("preview", options)["blocked"])
        (self.root / "andarax.ndvi-monthly-fused.sqlite").touch()
        plan = self.request("preview", options)
        self.assertEqual(len(plan["steps"]), 3)
        self.assertGreater(plan["downloadBytes"], 0)
        self.assertNotIn("blocked", plan)
        with patch("eco_api.usage", return_value=api.LIMIT - 1):
            self.assertIn("blocked", self.request("preview", options))
            self.request("start", options, 400)
        with preparation_lock(self.data / "building"):
            self.request("start", options, 409)
        for job in ("dynamics", "structure"):
            (self.root / api.PRODUCTS[job]).touch()
        self.assertEqual(api.selection(self.root, options)["jobs"], ["trees"])
        self.assertEqual(self.request("preview", options)["downloadBytes"], 0)
        self.worker.assert_not_called()

    def test_historical_tree_preview_has_a_separate_protected_reader(self):
        body = {"year": 2008, "bounds": [-3.1, 36.7, -2.0, 37.2]}
        with patch("eco_pixels._request", return_value={"inputs": {"height": [None]}}) as read:
            self.request("history-preview", body, 403, token=False)
            for change in ({"year": 2007}, {"year": "2008"}, {"path": "file.tif"},
                           {"point": [-2.7, 37.]}, {"bounds": [-2.1, 37., -3., 37.2]}):
                self.request("history-preview", {**body, **change}, 400)
            read.assert_not_called()
            self.assertEqual(self.request("history-preview", body)["inputs"], {"height": [None]})
            read.assert_called_once_with("history-preview", str(self.root), body)
        self.worker.assert_not_called()

    def test_first_height_survey_is_an_explicit_separate_job_and_uses_saved_windows(self):
        from regional_survey_status import TILES
        body = {"jobs": ["height2014"]}
        self.assertIn("boundaries", self.request("preview", body)["blocked"])
        for invalid in ({"jobs": ["trees", "height2014"]}, {"area": {}}, {"weights": api.DEFAULTS}):
            self.request("preview", {**body, **invalid}, 400)
        (self.root / "andarax.sqlite").touch()
        (self.root / "regional").mkdir()
        write_record(self.root / "regional/municipalities.geojson", {"features": []})
        base = self.request("preview", body)
        self.assertNotIn("blocked", base)
        self.assertTrue(base["treeRegional"])
        (self.root / TILES).mkdir(parents=True)
        (self.root / TILES / "523590-4086810-300.tif").touch()
        saved = self.request("preview", body)
        self.assertLess(saved["downloadBytes"], base["downloadBytes"])
        self.assertEqual(saved["treeSources"]["height2014"]["done"], 1)
        self.worker.assert_not_called()
        stub = SimpleNamespace(download=lambda *_: {"coverage": 64.5, "total": 12})
        with patch.dict(sys.modules, {"regional_tree_survey": stub}):
            result = eco_worker.prepare(self.root, body)
        self.assertIn("64.5%", result["detail"])
        self.assertEqual(result["state"], "complete")
        self.assertFalse((self.root / api.PRODUCTS["trees"]).exists())

    def test_historical_input_refresh_does_not_run_either_model(self):
        body = {"jobs": ["historyInputs"]}
        for invalid in ({"jobs": ["historyInputs", "history"]}, {"includeCopernicus": True},
                        {"weights": api.DEFAULTS}, {"ids": ["unlisted"]}):
            self.request("preview", {**body, **invalid}, 400)
        self.assertIn("boundaries", self.request("preview", body)["blocked"])
        (self.root / "regional").mkdir()
        write_record(self.root / "regional/municipalities.geojson", {"features": []})
        self.assertTrue(self.request("status")["historyInputs"])
        with patch("regional_jobs.space", return_value={"used": 3, "limit": 4, "blocked": None}):
            self.assertEqual(self.request("preview", body)["usedBytes"], 3)
        self.worker.assert_not_called()
        result = dict(state="partial", jobs=body["jobs"], historyIssues=["Check the connection."])
        with patch("regional_history_refresh.run", return_value=result) as check:
            self.assertEqual(eco_worker.prepare(self.root, body), result)
            check.assert_called_once()
        self.assertEqual(self.request("status")["historyIssues"], result["historyIssues"])
        for key in ("trees", "history"):
            self.assertFalse((self.root / api.PRODUCTS[key]).exists())

    def test_historical_tree_preparation_is_isolated_local_and_can_run_during_monthly_download(self):
        (self.root / "andarax.sqlite").touch()
        body = {"jobs": ["history"], "weights": {**api.DEFAULTS, "canopy": 0}, "requireAll": True}
        self.assertIn("boundaries", self.request("preview", body)["blocked"])
        region = self.root / "regional"
        region.mkdir()
        write_record(region / "municipalities.geojson", {"features": []})
        for invalid in ({"jobs": ["trees", "history"]}, {"jobs": ["structure", "history"]},
                        {"requireAll": 1}, {"weights": {**body["weights"], "height": 0}}):
            self.request("preview", {**body, **invalid}, 400)
        with patch("historical_tree.available_years", return_value=[]) as years:
            self.assertIn("No year", self.request("preview", body)["blocked"])
            years.assert_called_once_with(self.root, weights=body["weights"], require_all=True)
            years.return_value = [2010, 2020]
            plan = self.request("preview", body)
            self.assertNotIn("blocked", plan)
            self.assertTrue(plan["treeRegional"])
            self.assertEqual(plan["downloadBytes"], 0)
            self.assertEqual(plan["treeYears"], [2010, 2020])
        self.worker.assert_not_called()
        (self.root / api.PRODUCTS["dynamics"]).touch()
        with (preparation_lock(self.root / "andarax.ndvi-monthly-fused.sqlite"),
              preparation_lock(self.root / api.PRODUCTS["trees"]),
              patch("historical_tree.build") as build):
            build.side_effect = lambda *a, **k: self.assertTrue(preparation_active(self.root / api.PRODUCTS["history"]))
            result = eco_worker.prepare(self.root, body)
            self.assertEqual(result["state"], "complete")
            self.assertEqual(result["jobs"], ["history"])
            build.assert_called_once()
            self.assertEqual(build.call_args.args[:2], (self.root, body["weights"]))
            self.assertTrue(build.call_args.kwargs["require_all"])
        self.assertFalse((self.root / api.PRODUCTS["structure"]).exists())
        self.assertFalse((self.data / "samples.json").exists())

    def test_historical_download_requires_explicit_choice_and_separate_access(self):
        (self.root / "andarax.sqlite").touch()
        (self.root / "regional").mkdir()
        (self.root / "regional/municipalities.geojson").touch()
        payload = dict(jobs=["history"], includeCopernicus=True)
        with patch("archive.profile_directory", return_value=self.root / "app"), patch.dict("os.environ", CDSE_ACCESS_TOKEN=""):
            self.assertIn("copernicus-token.txt", self.request("preview", payload)["blocked"])
            self.request("preview", dict(payload, jobs=["trees"]),400)
            self.request("preview", dict(payload, includeCopernicus=1),400)
            (self.root / "copernicus-token.txt").write_text("fixture")
            plan = self.request("preview",payload)
            self.assertNotIn("blocked", plan)
            self.assertGreater(plan["downloadBytes"],0)
        self.worker.assert_not_called()

    def test_historical_tree_status_exposes_download_progress_and_detects_new_inputs(self):
        source = self.root / "regional/structure/historical/csic.json"
        source.parent.mkdir(parents=True)
        write_record(source, dict(state="running", done=2, total=9, detail="Reading 2009", inputs={"internal": 1}))
        for name in ("gpw-2008", "glad-2008", "gfcc-2010", "gfcc-dated-2009", "gfcc-2015", "clms-2012"):
            (source.parent / (name + ".tif")).touch()
        with preparation_lock(source), preparation_lock(source.parent / "gpw"):
            transfers = self.request("status")["historySources"]
            self.assertEqual(transfers["csic"],
                             dict(state="running", done=2, total=9, detail="Reading 2009"))
            self.assertEqual(transfers["gpw"]["state"], "running")
            self.assertEqual(transfers["gpw"]["done"], 1)
            self.assertEqual(transfers["glad"]["done"], 1)
            self.assertEqual(transfers["gfcc"]["done"], 2)
            self.assertEqual(transfers["gfcc"]["state"], "complete")
            self.assertIn("2012", transfers["clms"]["detail"])
        with (patch("eco_api.product", side_effect=lambda root, key: {"sourceRevision": "saved"} if key == "history" else {}),
              patch("historical_tree.revision", return_value="new")):
            status = self.request("status")
        self.assertEqual(status["historySources"]["csic"]["state"], "paused")
        self.assertEqual(status["historySources"]["gpw"]["state"], "paused")
        self.assertEqual(next(p["state"] for p in status["sources"] if p["id"] == "history"), "outdated")
        self.assertGreaterEqual(status["usedBytes"], source.stat().st_size)

    def test_only_matching_years_change_historical_tree_status(self):
        from regional_dynamics import STATUS
        import historical_tree
        from tree_vegetation import vegetation_record
        weights = historical_tree.DEFAULTS
        (self.root / STATUS).parent.mkdir(parents=True, exist_ok=True)
        write_record(self.root / STATUS, {"revision": "old"})
        item = {"sourceRevision": historical_tree.revision(self.root), "weights": weights,
                "vegetationCheck": vegetation_record(self.root, "old", [2010], weights)}

        def result():
            return next(s for s in api.status(self.root)["sources"] if s["id"] == "history")

        write_record(self.root / STATUS, {"revision": "new"})
        with patch("eco_api.product", side_effect=lambda root, key: item if key == "history" else {}):
            self.assertEqual(result()["state"], "ready")
            with patch("tree_vegetation.changed_years", return_value=["2010"]):
                self.assertIn("2010", result()["detail"])
                self.assertEqual(result()["state"], "outdated")
            folder = self.root / historical_tree.FOLDER
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "glad-2010.tif").touch()
            self.assertEqual(result()["state"], "outdated")

    def test_start_passes_the_previewed_request_to_worker_and_writes_completion(self):
        (self.root / "andarax.sqlite").touch()
        request = {"jobs": ["rain", "rain"]}
        started = threading.Event()
        release = threading.Event()

        def run(root, mode, body):
            started.set()
            release.wait(5)
            write_record(self.data / "status.json", {"state": "complete"})

        self.worker.side_effect = run
        try:
            self.assertEqual(self.request("start", request)["state"], "running")
            self.assertTrue(started.wait(2))
            self.worker.assert_called_once_with(self.root, "prepare", api.selection(self.root, request))
            self.request("start", request, 409)
        finally:
            thread = api._RUNS.get(self.root)
            release.set()
            if thread:
                thread.join(5)
        self.assertEqual(self.request("status")["state"], "complete")

    def test_invalid_options_cannot_start_preparation(self):
        for weights in ({}, dict.fromkeys(api.DEFAULTS, 0), {**api.DEFAULTS, "height": 0, "canopy": 0},
                        {**api.DEFAULTS, "canopy": True},
                        {**api.DEFAULTS, "height": 101}, {**api.DEFAULTS, "summer": float("inf")}):
            self.request("start", {"jobs": ["trees"], "weights": weights}, 400)
        for jobs in ([], "trees", [None], ["unknown"]):
            self.request("preview", {"jobs": jobs}, 400)
        point = {"type": "Point", "coordinates": [-2.7, 36.91]}
        self.request("preview", {"jobs": ["structure"], "area": {"type": "Feature", "geometry": point}}, 400)
        self.worker.assert_not_called()

    def test_labels_need_year_matched_photos_and_only_holdouts_count(self):
        rows = [{"id": str(i), "year": 2020, "score": score, "holdout": i != 4}
                for i, score in enumerate([50, 20, 70, 10, 90, 55, 60])]
        write_record(self.data / "samples.json", {"samples": rows})
        empty = self.request("samples")["metrics"]
        self.assertIsNone(empty["precision"])
        self.assertIsNone(empty["recall"])
        self.assertIsNone(empty["accuracy"])
        self.request("sample/unknown", status=404)
        body = {"id": "0", "label": "orchard", "confidence": "high"}
        self.request("label", body, 400)
        photos = self.data / "photos"
        photos.mkdir(exist_ok=True)
        write_record(photos / "0.json", {"year": 2020, "source": "PNOA"})
        self.request("label", body, 400)
        (photos / "0.jpg").write_bytes(b"photo")
        write_record(photos / "0.json", {"year": 2019, "source": "PNOA"})
        self.request("label", body, 400)
        for i, label in enumerate(["orchard", "tree", "bare", "shrub", "tree", "mixed", "tree"]):
            write_record(photos / f"{i}.json", {"year": 2020, "source": "PNOA"})
            (photos / f"{i}.jpg").write_bytes(b"photo")
            self.request("label", {**body, "id": str(i), "label": label, "confidence": "low" if i == 6 else "high"})
        self.assertEqual(self.request("sample/0"), b"photo")
        self.worker.assert_not_called()
        expected = dict(reviewed=7, tp=1, tn=1, fp=1, fn=1, accuracy=.5, precision=.5, recall=.5)
        self.assertEqual(self.request("samples")["metrics"], expected)

    def test_only_matching_boundary_and_revisions_extend_fire_series(self):
        manifest = {"boundary": "approved", "layers": []}
        row = {"date": "2020-07"}
        products = {
            "dynamics": {"revision": "d", "fires": {"fire": {"series": [row]}}},
            "structure": {"revision": "s-new"}, "rain": {"revision": "r"},
            "trees": {"revision": "t", "boundary": "previous"},
            "history": {"revision": "h", "boundary": "previous"},
        }
        report = {"revisions": {"dynamics": "d", "structure": "s-old", "rain": "r"},
                  "fires": {"fire": {"2020-07": {"rain": 0, "height": 4.2, "canopy": 80}}}}
        write_record(self.data / "summaries.json", report)
        with patch("eco_api.product", side_effect=lambda root, k: {"layers": [], "boundary": "approved", **products[k]}):
            api.attach(self.root, manifest)
        self.assertEqual(row, {"date": "2020-07", "rain": 0})
        self.assertNotIn("trees", manifest["eco"]["revisions"])
        self.assertNotIn("history", manifest["eco"]["revisions"])
        self.assertIn("eco-history-score", [entry["id"] for entry in manifest["layerCatalog"]])

    def test_history_and_detailed_maps_have_separate_settings_tiles_probes_and_exports(self):
        target = self.root / api.PRODUCTS["history"]
        settings = {**api.DEFAULTS, "height": 0}
        (self.root / "values").mkdir()
        for name, keys in [("andarax.sqlite", ["map"]), (api.PRODUCTS["trees"], ["eco-score"]),
                           (target.name, ["eco-history-score", "eco-history-support"])]:
            layers = []
            with ArchiveWriter(self.root / name) as writer:
                for key in keys:
                    asset = key + "-2008-sample"
                    path = "values/" + asset + ".tif"
                    (self.root / path).write_bytes(key.encode())
                    frame = dict(asset=asset, values={"path": path}, captured="2008-12-31", year=2008)
                    if name == target.name:
                        frame.update(regionalTree=True, regionalTile=asset)
                    layers.append(dict(id=key, title=key, frames=[frame]))
                    with writer.write_asset(asset, frame) as add:
                        add([(7, 62, 49, "image/png", key.encode())])
                writer.publish(dict(title="Area", base=keys[0], boundary={}, bounds=[-3, 36, -2, 37],
                                    revision=keys[0], coverage=[], start="2008-01-01", end="2008-12-31",
                                    layers=layers, weights=settings if name == target.name else api.DEFAULTS,
                                    requireAll=name == target.name))
        origin = self.origin + "/api/archives/andarax"
        with patch("historical_tree.available_years", return_value=[2008, 2010]), urlopen(origin, timeout=4) as response:
            opened = json.load(response)
        self.assertEqual(opened["eco"]["history"], dict(weights=settings, requireAll=True, years=[2008, 2010]))
        self.assertEqual(opened["eco"]["weights"], api.DEFAULTS)
        self.assertFalse(opened["eco"]["requireAll"])
        self.assertEqual(opened["eco"]["revisions"], dict(trees="eco-score", history="eco-history-score"))
        for key in ("eco-score", "eco-history-score", "eco-history-support"):
            asset = key + "-2008-sample"
            with urlopen(origin + "/tiles/test/" + asset + "/7/62/49", timeout=4) as response:
                self.assertEqual(response.read(), key.encode())
            with urlopen(origin + "/values/" + key + "/" + asset, timeout=4) as response:
                self.assertEqual(response.read(), key.encode())
            with patch("eco_pixels._single", return_value={"values": [25]}) as read:
                result = self.request("pixels", dict(layer=key, asset=asset, lon=-2.7, lat=37, compact=True))
                self.assertEqual(result["layer"], key)
                self.assertEqual(Path(read.call_args.args[0]).name, asset + ".tif")

    def test_eco_maps_are_served_with_tiles_and_analysis_values(self):
        for filename, key in [("andarax.sqlite", "map"), (api.PRODUCTS["dynamics"], "eco-sensitivity")]:
            asset = key + "-sample"
            frame = {"asset": asset, "values": {"path": "values/test.tif"}}
            manifest = {
                "title": "Region", "bounds": [-3, 36, -2, 37], "boundary": {"type": "Polygon", "coordinates": []},
                "base": key, "revision": "test-1", "coverage": [], "start": "2020-01-01", "end": "2020-01-31",
                "layers": [{"id": key, "title": key, "frames": [frame]}], "fires": {},
            }
            with ArchiveWriter(self.root / filename) as writer:
                with writer.write_asset(asset, {"asset": asset}) as add:
                    add([(7, 62, 49, "image/png", TRANSPARENT)])
                writer.publish(manifest)
        (self.root / "values").mkdir(exist_ok=True)
        (self.root / "values/test.tif").write_bytes(b"analysis")
        origin = self.origin + "/api/archives/andarax"
        with urlopen(origin, timeout=4) as response:
            opened = json.load(response)
        self.assertEqual(opened["eco"]["revisions"], {"dynamics": "test-1"})
        with urlopen(origin + "/tiles/test-1/eco-sensitivity-sample/7/62/49", timeout=4) as response:
            self.assertEqual(response.read(), TRANSPARENT)
        with urlopen(origin + "/values/eco-sensitivity/eco-sensitivity-sample", timeout=4) as response:
            self.assertEqual(response.read(), b"analysis")
