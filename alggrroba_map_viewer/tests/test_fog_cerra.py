"""Synthetic CERRA fixtures. No CDS account, network, jobs or study data."""
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fog_cerra as cerra

try:
    import numpy as np
    import fog_cds_fetch as bridge
except ImportError as error:
    raise unittest.SkipTest("Run with viewer or QGIS NumPy.") from error
try:
    import eccodes as ec
except (RuntimeError, ImportError):
    ec = None


def synthetic(task):
    q = task["query"]
    n = len(bridge.coordinates(q["area"])[0])
    count = len(task["cycles"])
    leads = q.get("leadtime_hour", ["0"])
    h = count*len(leads)
    shape = n, h
    if "height_level" in q:
        shape += (len(q["height_level"]),)
    value = {"t": 280, "rh": 80, "speed": 3, "direction": 90, "low": 60,
             "cloud": 80, "height": 456, "level_t": 278, "level_rh": 85, "liquid": .0003}
    result = {}
    for field in q["variable"]:
        key = bridge.FIELDS[field][1]
        if key == "energy":
            result[key] = np.tile(np.array([3600, 10800, 21600], np.float32), (n, count))
        else:
            result[key] = np.full(shape, value[key], np.float32)
    if "t" in result and len(leads) == 3:
        result["t"] += np.tile([1, 2, 3], count)
    return dict(result, transferred=123)


class AccessTests(unittest.TestCase):
    def test_setup_detects_only_usable_configuration_without_contacting_cds(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "cds-config"
            with patch.dict(cerra.os.environ, {"CDSAPI_RC": str(path)}):
                cerra.os.environ.pop("CDSAPI_KEY", None)
                self.assertFalse(cerra._key_present())
                for value in ("", "value-only", "url: https://cds.climate.copernicus.eu/api", "key: ", "key: <TOKEN>", "key: old:format"):
                    path.write_text(value)
                    self.assertFalse(cerra._key_present())
                path.write_text("url: https://cds.climate.copernicus.eu/api\nkey: example-only\n")
                self.assertTrue(cerra._key_present())
                path.unlink()
                cerra.os.environ["CDSAPI_KEY"] = "environment-example"
                self.assertTrue(cerra._key_present())

    def test_access_denial_does_not_always_mean_a_missing_licence(self):
        def explain(text):
            exc = RuntimeError(text + " secret-value")
            exc.response = Mock(status_code=403)
            msg = bridge.message(exc)
            self.assertNotIn("secret-value", msg)
            return msg
        self.assertIn("licence acceptance", explain("Required licences not accepted"))
        self.assertIn("HTTP 403", explain("Forbidden"))


class CerraTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.root / cerra.FOLDER
        self.enterContext(patch.object(cerra, "_access", return_value=dict(
            configured=True, dependenciesReady=True, credentialsFound=True)))
        self.enterContext(patch.object(cerra, "_terrain"))
        self.enterContext(patch.object(cerra.shutil, "disk_usage", return_value=Mock(free=100_000_000_000)))
        self.enterContext(patch.object(cerra, "AREA", (37.05, -2.55, 37, -2.5)))
        self.enterContext(patch.object(cerra, "MONTHS", ("2024-01", "2024-02")))
        self.requests = self.enterContext(patch.object(cerra, "_request", side_effect=self.supply))

    def supply(self, folder, task, cancelled):
        target = folder / "test.part"
        with target.open("wb") as file:
            np.savez(file, **synthetic(task))
        return target

    def prepare(self):
        return cerra.fetch(self.root, lambda *args: None, lambda: False)

    def test_pilot_resume_valid_times_and_previous_hour(self):
        initial = cerra.status(self.root)
        self.assertFalse(initial["pilotReady"])
        self.assertFalse(self.folder.exists())
        ready = self.prepare()
        self.assertTrue(ready["ready"])
        self.assertTrue(ready["pilotReady"])
        self.assertEqual(ready["estimatedBytes"], 0)
        tasks = [c.args[1] for c in self.requests.call_args_list]
        self.assertEqual(len(tasks), 5 + 2*4)
        self.assertEqual({q["product"] for q in tasks[:5]}, {cerra.SINGLE, cerra.PROFILE})
        self.assertTrue(all(len(q["cycles"]) == 1 for q in tasks[:5]))
        self.assertTrue(all(q["query"]["grid"] == [.05,.05] for q in tasks))
        self.assertEqual(tasks[-1]["query"]["leadtime_hour"], ["1","2","3"])
        self.assertEqual(tasks[-1]["query"]["product_type"], ["forecast"])
        self.assertEqual(tasks[-2]["query"]["product_type"], "forecast")
        self.assertEqual(tasks[-2]["query"]["level_type"], "surface_or_atmosphere")
        self.assertNotIn("specific_cloud_liquid_water_content", tasks[-3]["query"]["variable"])
        self.assertEqual(self.prepare()["revision"], ready["revision"])
        self.assertEqual(len(tasks), self.requests.call_count)
        (jan, a), (feb, b) = cerra.months(self.root)
        self.assertEqual([jan, feb], ["2024-01", "2024-02"])
        self.assertEqual(a["t"].shape, (4, 745))
        self.assertEqual(b["liquid"].shape, (4, 697, len(cerra.LEVELS)))
        np.testing.assert_allclose(a["level_z"][0,0], np.array(cerra.LEVELS)+456)
        np.testing.assert_allclose(a["t"][1,:6], [8.85, 6.85, 7.85, 8.85, 6.85, 7.85], atol=1e-5)
        np.testing.assert_allclose(a["solar"][2,:6], [2,3,1,2,3,1])
        np.testing.assert_allclose(a["liquid"], .3)
        np.testing.assert_allclose(a["u"], -3, atol=1e-6)
        np.testing.assert_allclose(a["v"], 0, atol=1e-6)
        self.assertTrue((a["d"] < a["t"]).all())
        for field in cerra.SAVED:
            np.testing.assert_allclose(a[field][:,-1], b[field][:,0])
        (self.folder / "2024-02.npz").write_bytes(b"interrupted")
        self.assertFalse(cerra.status(self.root)["ready"])
        with self.assertRaisesRegex(ValueError, "2024-02"):
            list(cerra.months(self.root))
        self.assertTrue(self.prepare()["ready"])
        self.assertEqual(self.requests.call_count, len(tasks)+4)

    def test_brief_manifest_lock_reuses_all_published_months(self):
        baseline = self.prepare()
        stored = self.folder / "manifest.json"
        original_read = Path.read_text
        tries = []

        def sometimes_locked(path, *args, **kwargs):
            if path == stored and not tries:
                tries.append(path)
                raise PermissionError()
            return original_read(path, *args, **kwargs)

        self.requests.reset_mock()
        with patch.object(Path, "read_text", sometimes_locked), patch.object(cerra.time, "sleep") as pause:
            self.assertEqual(self.prepare()["revision"], baseline["revision"])
            pause.assert_called_once()
        self.requests.assert_not_called()

    def test_locked_or_unreadable_manifest_never_starts_an_empty_replacement(self):
        self.prepare()
        stored = self.folder / "manifest.json"
        before = stored.read_bytes()
        self.requests.reset_mock()
        with patch.object(Path, "read_text", side_effect=PermissionError()), patch.object(cerra.time, "sleep"):
            with self.assertRaisesRegex(ValueError, "saved CERRA index"):
                self.prepare()
        self.assertEqual(stored.read_bytes(), before)
        for invalid in ("{", "{}", "null"):
            stored.write_text(invalid)
            with self.assertRaisesRegex(ValueError, "saved CERRA index"):
                self.prepare()
            self.assertEqual(stored.read_text(), invalid)
        self.requests.assert_not_called()

    def test_locked_weather_or_pending_part_does_not_trigger_a_download(self):
        self.prepare()
        self.requests.reset_mock()
        with patch.object(cerra, "checksum", side_effect=PermissionError()), patch.object(cerra.time, "sleep"):
            with self.assertRaisesRegex(ValueError, "Cannot verify"):
                self.prepare()
        task = cerra._task("surface analysis", cerra._origins("2024-01"))
        part = self.folder / (cerra._task_name(task) + ".npz")
        part.write_bytes(b"saved")
        with patch.object(np, "load", side_effect=PermissionError()), patch.object(cerra.time, "sleep"):
            with self.assertRaisesRegex(ValueError, "Cannot read a saved"):
                cerra._batch(self.folder, task, lambda: False)
        self.assertEqual(part.read_bytes(), b"saved")
        self.requests.assert_not_called()

    def test_full_weather_check_detects_same_size_corruption_on_resume(self):
        self.assertTrue(self.prepare()["ready"])
        count = self.requests.call_count
        path = self.folder / "2024-01.npz"
        before, data = path.stat(), path.read_bytes()
        path.write_bytes(b"x" + data[1:])
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertFalse(cerra.status(self.root, verify=True)["ready"])
        self.assertTrue(self.prepare()["ready"])
        self.assertEqual(self.requests.call_count, count + 4)
        self.assertEqual(path.read_bytes(), data)

    def test_first_month_interruption_preserves_all_earlier_batches(self):
        def stop(label, done, total):
            if "2024-01" in label and "profile forecast" in label:
                raise InterruptedError()
        with self.assertRaises(InterruptedError):
            cerra.fetch(self.root, stop, lambda: False)
        self.assertFalse(cerra.status(self.root)["pilotReady"])
        self.assertEqual(self.requests.call_count, 8)
        self.assertTrue(self.prepare()["ready"])
        self.assertEqual(self.requests.call_count, 13)

    def test_january_map_is_published_before_february_and_reused_on_resume(self):
        import fog
        import fog_jobs as jobs
        import fog_physics
        months = ("2021-01", "2021-02", "2021-03")
        self.enterContext(patch.object(cerra, "MONTHS", months))
        self.enterContext(patch.object(jobs, "MONTHS", list(months)))
        key = jobs.scope(self.root, "")[0]
        folder = self.root/jobs.BASE/key
        folder.mkdir(parents=True)
        (self.folder.parent/"terrain.npz").touch()
        x, y = np.array([32312]), np.array([25509])
        cells = dict(height=np.array([456.]), inside=np.array([True]), x=x, y=y,
                     lon=(x+.5)*360/65536-180, lat=np.degrees(np.arctan(np.sinh(np.pi*(1-2*(y+.5)/65536)))),
                     cold=np.ones(1), slope=np.zeros(1), aspect=np.zeros(1), exposure=np.ones(1))
        jobs.save(folder/"terrain.npz", cells)
        def build(stage):
            jobs.reconstruct(self.root, folder, cells, stage, lambda: False, lambda: None)
        def stop(label, done, total):
            if "2021-02" in label:
                raise InterruptedError()
        with self.assertRaises(InterruptedError):
            build(stop)
        jan = jobs.plan(self.root, {})["history"]
        self.assertTrue(jan["ready"] and jan["partial"])
        self.assertEqual(jan["last"], "2021-01-31")
        self.assertFalse(cerra.status(self.root)["ready"])
        self.assertEqual(fog.status(self.root)["overview"]["history"], jan)
        loc = dict(lon=cells["lon"][0], lat=cells["lat"][0])
        opts = dict(first="2021-01-01", last="2021-01-31", type="all")
        profile = fog.profile(self.root, {**loc, **opts})
        self.assertEqual(profile["validHours"], 743)
        with self.assertRaisesRegex(ValueError, "2021-01-31"):
            fog.profile(self.root, {**loc, **opts, "last": "2021-02-01"})
        with patch.object(fog_physics, "compute", wraps=fog_physics.compute) as compute:
            build(lambda *args: None)
            self.assertEqual(compute.call_count, 2)
        full = jobs.plan(self.root, {})["history"]
        self.assertFalse(full["partial"])
        self.assertEqual(full["months"], 3)
        self.assertNotEqual(full["revision"], jan["revision"])
        self.assertEqual(full["cache"], jan["cache"])
        self.assertEqual(full["source"], cerra.status(self.root)["revision"])
        for month, expected in cerra.months(self.root):
            arrived, data = next(cerra.months(self.root, only=month))
            self.assertEqual(arrived, month)
            for field in cerra.SAVED:
                np.testing.assert_array_equal(data[field], expected[field])
        (self.folder/"2021-01.npz").unlink()
        self.assertFalse(jobs.plan(self.root, {})["history"]["ready"])

    def test_progress_distinguishes_saved_and_requested_parts_without_revealing_job_id(self):
        folder = self.folder / ("pending-" + cerra.WARMUP)
        folder.mkdir(parents=True)
        terrain, surface = [folder / cerra._task_name(cerra._task(kind, cerra._origins(cerra.WARMUP)))
                            for kind in ("terrain", "surface analysis")]
        terrain.with_suffix(".npz").touch()
        surface.with_suffix(".job").write_text("private-ticket")
        view = cerra.status(self.root)
        self.assertEqual(view["done"], 0)
        self.assertFalse(view["cropReady"])
        self.assertTrue(view["progress"]["pilot"])
        self.assertEqual([f["state"] for f in view["progress"]["fields"]],
                         ["saved", "requested", "pending", "pending", "pending"])
        self.assertNotIn("private-ticket", str(view))

    def test_no_access_cancelled_low_space_and_oversize_all_stop_early(self):
        with patch.object(cerra, "_access", return_value=dict(configured=False, dependenciesReady=True)):
            with self.assertRaisesRegex(ValueError, "token"):
                self.prepare()
        with self.assertRaises(InterruptedError):
            cerra.fetch(self.root, None, lambda: True)
        with patch.object(cerra.shutil, "disk_usage", return_value=Mock(free=50_100_000_000)):
            with self.assertRaisesRegex(ValueError, "50 GB"):
                self.prepare()
        self.requests.assert_not_called()
        with patch.object(cerra, "_batch", return_value={"transferred": 3_000_000}) as batch:
            with self.assertRaisesRegex(ValueError, "transfer size"):
                self.prepare()
            self.assertEqual(batch.call_count, 1)
        self.assertFalse(cerra.status(self.root)["ready"])

    def test_saturated_levels_survive_small_packing_excursions(self):
        origins = cerra._origins(cerra.WARMUP)
        surface = synthetic(cerra._task("surface forecast", origins))
        profile = synthetic(cerra._task("profile forecast", origins))
        for field in (surface["rh"], surface["cloud"], profile["level_rh"]):
            field[0] = 100.00151
            field[1] = 101
            field[2] = np.nan
        surface["low"][0] = -.001
        surface["direction"][0] = 360.00146
        surface["direction"][1] = 361
        surface["direction"][2] = np.nan
        profile["liquid"][0] = -7.7e-19
        profile["liquid"][1] = -1.e-6
        profile["liquid"][2] = np.nan
        converted = cerra._convert(surface, profile)
        for key in ("d", "cloud", "level_d", "liquid", "u", "v"):
            self.assertTrue(np.isfinite(converted[key][0]).all())
            self.assertTrue(np.isnan(converted[key][1:3]).all())
        np.testing.assert_array_equal(converted["cloud"][0], 100)
        np.testing.assert_array_equal(converted["low"][0], 0)
        np.testing.assert_array_equal(converted["liquid"][0], 0)
        np.testing.assert_array_equal(converted["u"][0], 0)
        np.testing.assert_array_equal(converted["v"][0], -3)
        np.testing.assert_allclose(converted["liquid"][3], .3)
        np.testing.assert_allclose(converted["d"][0], converted["t"][0], atol=1e-4)

    def test_missing_energy_and_humidity_stay_missing(self):
        values = np.array([[3600, np.nan, 18000, 7200, 0, 3600]], np.float32)
        np.testing.assert_allclose(cerra._solar(values), [[1,np.nan,np.nan,2,np.nan,1]], equal_nan=True)
        dew = cerra._dewpoint(np.array([10,10,10,-10]), np.array([100,0,np.nan,100]))
        self.assertEqual(dew[0], 10)
        self.assertTrue(np.isnan(dew[1:3]).all())
        self.assertLess(dew[3], -10)

    def test_interrupted_transfer_reuses_one_result_and_replaces_partial_bytes(self):
        import requests
        from contextlib import nullcontext
        url = "https://example.invalid/result?signature=hidden"
        result = Mock(location=url, content_length=4)
        path = self.root / "sample.grib"
        def stream(data):
            reply = Mock()
            reply.iter_content.return_value = [data]
            return nullcontext(reply)
        busy = requests.HTTPError(response=Mock(status_code=429, headers={"Retry-After": "123"}))
        with patch("requests.get", side_effect=[stream(b"bad"), busy, requests.Timeout(),
                                                 stream(b"good")]) as get, patch("time.sleep") as sleep:
            self.assertEqual(bridge.transfer(result, path, 4), 4)
        self.assertEqual(path.read_bytes(), b"good")
        self.assertEqual([x.args[0] for x in sleep.call_args_list], [5, 123, 60])
        self.assertEqual(get.call_count, 4)
        for call in get.call_args_list:
            self.assertEqual(call.args, (url,))
            self.assertEqual(call.kwargs, {"stream": True, "timeout": (15, 90)})

    def test_only_transient_download_failures_are_retried_with_a_limit(self):
        import requests
        result = Mock(location="https://example.invalid/result", content_length=4)
        for code, wait, attempts in [(401, 0, 1), (403, 0, 1), (404, 0, 1), (410, 0, 1),
                                     (429, 1200, 1), (503, 0, 4)]:
            error = requests.HTTPError(response=Mock(status_code=code, headers={"Retry-After": str(wait)}))
            with self.subTest(code=code), patch("requests.get", side_effect=error) as get, patch("time.sleep") as sleep:
                with self.assertRaises(requests.HTTPError):
                    bridge.transfer(result, self.root / "sample.grib", 4)
                self.assertEqual(get.call_count, attempts)
                self.assertEqual(sleep.call_count, attempts-1)
        with patch("requests.get", side_effect=requests.exceptions.SSLError()) as get:
            with self.assertRaises(requests.exceptions.SSLError):
                bridge.transfer(result, self.root / "sample.grib", 4)
            get.assert_called_once()

    def test_progress_lock_cannot_end_the_overview_while_worker_is_live(self):
        import fog_jobs as jobs
        initial = dict(scope="regional", history={"ready": False})
        final = dict(history={"ready": True})
        live = {self.root}
        def finish(seconds):
            if seconds == 3:
                live.clear()
        with patch.object(jobs, "RUNNING", live), patch.object(jobs, "request") as start, \
                patch.object(jobs, "plan", side_effect=[initial, final]), patch("time.sleep", side_effect=finish), \
                patch.object(jobs, "read_record", side_effect=[PermissionError()] * 4 + [{"state": "complete"}]):
            jobs.run_overview(self.root)
        start.assert_called_once()
        with patch.object(jobs, "read_record", side_effect=PermissionError()), patch("time.sleep"):
            with self.assertRaises(PermissionError):
                jobs.job(self.root)

    def test_protect_size_identity_and_redact_exceptions(self):
        result = Mock(content_length=5_000_000)
        with self.assertRaisesRegex(bridge.SourceError, "large"):
            bridge.transfer(result, self.root/"oversize", 2000)
        task = cerra._task("surface forecast", cerra._origins(cerra.WARMUP))
        self.assertLess(task["limit"], 1_000_000)
        self.assertNotIn("abc123", bridge.message(RuntimeError("invalid key abc123")))
        self.assertNotIn("abc123", bridge.message(RuntimeError("unexpected URL with token abc123")))

    @unittest.skipIf(ec is None, "Install requirements-cds.txt to test the ecCodes bridge.")
    def test_expired_result_releases_only_the_expired_ticket(self):
        import requests
        path = self.root / "sample.part"
        ticket = path.with_suffix(".job")
        task = cerra._task("terrain", cerra._origins(cerra.WARMUP))
        with patch("cdsapi.Client"), patch.object(bridge, "_result"), patch.object(bridge, "transfer") as transfer:
            ticket.write_text("{}")
            transfer.side_effect = requests.HTTPError(response=Mock(status_code=503))
            with self.assertRaises(requests.HTTPError):
                bridge.run(task, path)
            self.assertTrue(ticket.exists())
            transfer.side_effect = requests.HTTPError(response=Mock(status_code=410))
            with self.assertRaisesRegex(bridge.SourceError, "expired"):
                bridge.run(task, path)
            self.assertFalse(ticket.exists())

    @unittest.skipIf(ec is None, "Install requirements-cds.txt to test the ecCodes bridge.")
    def test_grib_identity_time_bounds_and_order(self):
        origins = cerra._origins(cerra.WARMUP)
        for kind in ("terrain", "surface analysis", "profile analysis", "surface forecast", "profile forecast"):
            task = cerra._task(kind, origins)
            query = task["query"]
            raw = self.root / "sample.grib"
            with raw.open("wb") as file:
                for variable in reversed(query["variable"]):
                    for step in reversed(query.get("leadtime_hour", ["0"])):
                        for level in reversed(query.get("height_level", [None])):
                            msg = ec.codes_grib_new_from_samples("regular_ll_sfc_grib2")
                            try:
                                for k, v in dict(Ni=2, Nj=2, latitudeOfFirstGridPointInDegrees=37.05,
                                                 latitudeOfLastGridPointInDegrees=37.,
                                                 longitudeOfFirstGridPointInDegrees=357.45,
                                                 longitudeOfLastGridPointInDegrees=357.5,
                                                 iDirectionIncrementInDegrees=.05, jDirectionIncrementInDegrees=.05,
                                                 dataDate=20201231, dataTime=2100).items():
                                    ec.codes_set(msg, k, v)
                                if level:
                                    ec.codes_set(msg, "typeOfLevel", "heightAboveGround")
                                    ec.codes_set(msg, "level", int(level[:-2]))
                                ec.codes_set(msg, "paramId", bridge.FIELDS[variable][0])
                                ec.codes_set(msg, "endStep", int(step))
                                ec.codes_set_values(msg, np.arange(4.)+10*int(step))
                                ec.codes_write(msg, file)
                            finally:
                                ec.codes_release(msg)
            with raw.open("rb") as file:
                decoded = bridge.decode(ec, file, query, origins)
                first = next(iter(decoded.values()))
                expected = np.array([2,3,0,1]) + (10 if "forecast" in kind else 0)
                np.testing.assert_equal(first.reshape(4,-1)[:,0], expected)
                file.seek(0)
                with self.assertRaisesRegex(bridge.SourceError, "coordinates"):
                    bridge.decode(ec, file, dict(query, area=[37.05, -2.5, 37, -2.45]), origins)
                file.seek(0)
                with self.assertRaisesRegex(bridge.SourceError, "crop"):
                    bridge.decode(ec, file, dict(query, area=[37.1, -2.5, 37, -2.45]), origins)
                file.seek(0)
                with self.assertRaisesRegex(bridge.SourceError, "cycle"):
                    bridge.decode(ec, file, query, cerra._origins("2021-01")[:1])


if __name__ == "__main__":
    unittest.main()
