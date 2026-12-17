"""Local CERRA runs use only synthetic weather and temporary, isolated map folders."""
import csv
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from urllib.request import Request, urlopen

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from archive import write_record
from map_notes import MAP_NOTES
import fog_local as local
import fog_local_worker as fw
import fog_physics as physics

try:
    from osgeo import gdal
except ImportError:
    gdal = None


def source(hours=744):
    column = np.ones((1, hours+1), "f")
    # Temperature falls at the boundary, with cloudy, moving air.
    temp = column * 10
    temp[0, 0] = 11
    return dict(lon=np.array([-2.5]), lat=np.array([37.]), height=np.array([500.]),
                t=temp, d=temp-.2, u=column*4, v=column*0, low=column*70,
                solar=column*15, cloud=column*70)


def terrain():
    return dict(lon=np.array([-2.5, -2.5001]), lat=np.array([37., 37.]),
                height=np.array([500., 500.]), slope=np.array([30., 0.]),
                aspect=np.array([270., 90.]), cold=np.zeros(2), exposure=np.ones(2),
                x=np.array([500002.5,500007.5]), y=np.array([4100002.5]*2),
                inside=np.ones(2, bool))


class LocalStudy(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.root/local.BASE
        self.folder.mkdir(parents=True)
        self.body = dict(region="a", metres=5, mode="hour", first="2021-02-01T00")
        self.roi = dict(type="Polygon", coordinates=[[[-2.5,37],[-2.51,37],[-2.5,37.01],[-2.5,37]]])
        write_record(self.root/MAP_NOTES, {"features":[dict(id="a", properties={"name":"Test"}, geometry=self.roi)]})
        self.enterContext(patch.object(local, "scope", return_value=("area", self.roi, ["01"])))
        self.enterContext(patch.object(shutil, "disk_usage", return_value=Mock(free=10**12)))
        self.estimate = dict(cells=2, blocked="", estimatedBytes=0, terrainRevision="one")
        self.enterContext(patch("fog_local_grid.estimate", side_effect=lambda *a: dict(self.estimate)))
        self.files = {m: {"sha256":m} for m in (local.fog_cerra.WARMUP, "2021-01", "2021-02")}
        self.enterContext(patch.object(local.fog_cerra, "archive_status",
                                      side_effect=lambda root: ({},list(self.files),self.files)))

    def plan(self, **args):
        return local.request(self.root, "fog-local-plan", dict(self.body, **args))

    def test_planning_includes_prior_hour_and_freezes_confirmed_dates(self):
        plan = self.plan(mode="all")
        self.assertEqual(plan["estimate"]["hours"], 1416)
        self.assertEqual(plan["available"]["last"], "2021-02-28T23")
        self.assertEqual(self.plan(mode="range",first="2021-01-31T23",last="2021-02-01T00")
                         ["estimate"]["hours"], 2)
        key = self.plan()["key"]
        self.files["2021-03"] = {"sha256":"new"}
        self.assertEqual(self.plan()["key"], key)
        with self.assertRaisesRegex(ValueError, "changed"):
            local.request(self.root,"fog-local-start", dict(self.body, mode="all", key=plan["key"]))
        self.files["2021-01"]["sha256"] = "new"
        self.assertNotEqual(self.plan()["key"], key)
        original = self.plan()["key"]
        self.estimate["terrainRevision"] = "two"
        self.assertNotEqual(self.plan()["key"], original)
        del self.files["2021-01"]
        self.assertTrue(self.plan()["estimate"]["blocked"])

    def test_refuse_non_hourly_windows_unavailable_data_or_untrusted_paths(self):
        for opts in (dict(metres=1), dict(first="2021-01-01T04:30"), dict(first="2021-03-01T00"),
                     dict(first="2020-12-31T23"), dict(mode="range",last="2021-01-31T23"),
                     dict(mode="future"), dict(region=""), dict(key="../../")):
            with self.subTest(opts), self.assertRaises(ValueError):
                self.plan(**opts)
        with self.assertRaises(ValueError):
            local.asset(self.root, "/api/eco/fog-local/"+self.plan()["key"]+"/../job.json")

    def test_single_event_keeps_previous_temperature_and_excludes_missing(self):
        data, cells = source(3), terrain()
        data["u"][0,2] = np.nan
        refs, ratios = physics.weights(data, cells)
        def run(a,b):
            return fw._calculate(data, cells, refs, ratios, a,b,lambda x:None)
        batch = run(0,3)
        for h in range(3):
            np.testing.assert_equal(run(h,h+1)["hours"][:,:,0], batch["hours"][:,:,h])
        all_hours = batch["hours"][0]
        np.testing.assert_equal(all_hours[0], [2,0,1])
        np.testing.assert_equal(all_hours[1], [2,0,2])
        adv = list(physics.BITS).index("advection")
        np.testing.assert_equal(batch["hours"][adv,0], [2,0,0])
        self.assertIsNone(fw._percent(0,0))

    def test_completed_months_reuse_checked_summaries_and_recover_corruption(self):
        cells = terrain()
        weather = source()
        callback = lambda *a: None
        task = local._plan(self.root,dict(self.body,mode="all"),*local._archive(self.root))[1]
        with patch.object(fw.fog_cerra,"months",side_effect=lambda *a,only: iter([(only,weather)])) as reader:
            initial = list(fw._months(self.root, task, cells, callback))
            self.assertEqual(reader.call_count, 2)
            again = list(fw._months(self.root, task, cells, callback))
            self.assertEqual(reader.call_count, 2)
            np.testing.assert_equal(initial[1]["hours"], again[1]["hours"])
            next((self.folder/"months").glob("*.npz")).write_bytes(b"damage")
            list(fw._months(self.root, task, cells, callback))
            self.assertEqual(reader.call_count, 3)

    def test_stop_is_separate_from_regional_queue(self):
        start = threading.Event()
        def worker(root, mode, task):
            start.wait(2)
            raise InterruptedError()
        key = self.plan()["key"]
        with patch("eco_api.worker",side_effect=worker):
            reply = local.request(self.root, "fog-local-start", dict(self.body,key=key))
            try:
                self.assertEqual(reply["job"]["state"],"running")
                local.request(self.root,"fog-local-cancel",{"key":key})
                self.assertTrue((self.folder/"cancel").exists())
                self.assertFalse((self.root/"regional/fog/v2/cancel").exists())
            finally:
                start.set()
            for _ in range(250):
                if not local.preparation_active(self.folder/"worker"):
                    break
                time.sleep(.01)
            self.assertEqual(local._job(self.folder)["state"],"cancelled")

    @unittest.skipIf(gdal is None, "Use QGIS Python to check published rasters.")
    def test_real_routes_consistent_map_chart_csv_and_reopening(self):
        from server import open_server
        meta = dict(width=3, height=1, bounds=[500000,4100000,500015,4100005], cells=2, epsg=25830)
        task = dict(self.body, mode="range",last="2021-02-01T02")
        with open_server(0, self.root, self.root, False) as server:
            home = f"http://127.0.0.1:{server.server_port}/api/eco/fog-local"
            def post(action, body):
                req = Request(home+"-"+action, data=json.dumps(body).encode(),
                              headers={"Origin":home.split("/api")[0], "X-Map-Import-Token":server.import_token})
                with urlopen(req, timeout=10) as response:
                    return json.load(response)
            threading.Thread(target=server.serve_forever,daemon=True).start()
            try:
                plan = post("plan",task)
                key = plan["key"]
                with patch.object(fw,"grid",return_value=(terrain(),meta)), \
                        patch.object(fw.fog_cerra,"months",return_value=iter([("2021-02",source())])), \
                        patch("eco_api.worker",side_effect=lambda r,m,t:fw.build(r,t)) as worker:
                    result = post("start", dict(task,key=key))
                    for _ in range(250):
                        if result["job"]["state"] != "running":
                            break
                        time.sleep(.02)
                        result = post("status",{"key":key})
                    self.assertEqual(result["job"]["state"],"complete",result["job"])
                    self.assertEqual(post("start",dict(task,key=key))["result"],result["result"])
                    worker.assert_called_once()
                with urlopen(home+"/"+key+"/all.csv",timeout=10) as file:
                    rows = list(csv.DictReader(file.read().decode().splitlines()))
                self.assertEqual([int(row["favourable_cells"]) for row in rows], [2,1,1])
                with urlopen(home+"/"+key+"/all-detail.png",timeout=10) as image:
                    self.assertEqual(image.read()[:4], b"\x89PNG")
                with gdal.Open(str(self.folder/key/"all.tif")) as dataset:
                    self.assertEqual(dataset.GetGeoTransform(), (500000,5,0,4100005,0,-5))
                    np.testing.assert_array_equal(dataset.ReadAsArray()[1,0],[3,1,-9999])
                self.assertAlmostEqual(result["result"]["series"]["all"]["frequency"],100*4/6)
            finally:
                server.shutdown()


if __name__ == "__main__":
    unittest.main()
