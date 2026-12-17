"""Regional weather, checked on local synthetic observations without network access."""
from contextlib import closing
import csv
from datetime import date
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from archive import ArchiveWriter, readonly, write_record
import regional_base_weather as grids

try:
    import numpy as np
    from PIL import Image
    from shapely.geometry import box
    import orbit_weather
    from regional_rain import _mx, _my
    from weather_sources import WEATHER_SOURCES
except ImportError as error:
    raise unittest.SkipTest("QGIS Python and Pillow required.") from error


class RegionalWeatherTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.region = {"ids": ["north", "south"]}
        shapes = {"north": box(-2.499,37.026,-2.476,37.049), "south": box(-2.499,37.001,-2.476,37.024)}
        self.record = {"features": [{"properties":{"id":key}, "geometry": polygon.__geo_interface__}
                                    for key, polygon in shapes.items()]}
        (self.root / "regional").mkdir()
        write_record(self.root/"regional/municipalities.geojson", self.record)
        self.first = date(2024,2,28)
        self.data = np.array([[[[1],[2]], [[-2],[7]], [[3],[10]]],
                              [[[5],[6]], [[-1],[4]], [[1],[14]]],
                              [[[7],[9]], [[-8],[2]], [[4],[9]]]],dtype="f")

    def pack(self,product="pti"):
        target = self.root / ("andarax.regional-" + product + ".sqlite")
        source = "_pti" if product == "pti" else "_era"
        with patch.object(grids,source,return_value=[(self.first,self.data,self.first)]):
            with ArchiveWriter(target,resume=True) as db:
                layers = grids.pack(db,self.region,product,lambda *args:None)
                db.publish(dict(title="sample",layers=layers,base=layers[0]["id"],bounds=[],boundary={},
                                start="",end="",coverage=[],revision="test"))
        return layers

    def test_native_daily_grids_and_slot_extremes(self):
        layers = self.pack()
        self.assertEqual([l["id"] for l in layers], ["pti-rain","pti-tmin","pti-tmax"])
        for layer,north,south in zip(layers, [13,-8,4], [17,2,14]):
            days = layer["weatherDays"]
            self.assertEqual((days["days"],days["last"],days["nativeCells"]),(3,"2024-03-01",2))
            self.assertEqual(days["municipalities"]["north"]["completeDays"],3)
            body = dict(asset=days["prefix"]+"2024-02-28-3",lon=-2.4875,lat=37.0375)
            self.assertEqual(grids.pixel(self.root,body,["north"])["values"],[north])
            self.assertFalse(grids.pixel(self.root,body,["south"])["available"])
            body.update(lat=37.0125)
            self.assertEqual(grids.pixel(self.root,body,["south"])["values"],[south])
            result = grids.pixel(self.root,body,["south"])
            self.assertEqual(result["unit"],"mm" if layer is layers[0] else "°C")
            body.update(asset=days["prefix"]+"2024-03-01-4")
            self.assertRaises(ValueError,grids.pixel,self.root,body,["north","south"])
        with (self.root/layers[0]["values"]["path"]).open() as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows),6)
        self.assertEqual([float(rows[0][key]) for key in ["latitude","tmin_c","tmax_c"]],[37.0375,-2,3])
        self.assertEqual(float(rows[1]["rain_mm"]),2)

    def test_missing_values_never_partly_sum_or_turn_into_zero(self):
        self.data[1,0] = np.nan
        self.data[2,1,1] = np.nan
        layers = self.pack()
        self.assertEqual(layers[0]["weatherDays"]["missing"],["2024-02-29"])
        for layer in layers[:2]:
            body = dict(asset=layer["weatherDays"]["prefix"]+"2024-02-28-3",lon=-2.4875,lat=37.0125)
            self.assertEqual(grids.pixel(self.root,body,["south"])["values"],[None])
        with closing(readonly(self.root/"andarax.regional-pti.sqlite")) as db:
            row = db.execute("SELECT cells FROM daily WHERE day='2024-03-01'").fetchone()
            counts = np.frombuffer(row[0],dtype="<u2").reshape(3,2)
            self.assertEqual(counts.tolist(),[[1,1],[1,0],[1,1]])

    def test_tiles_obey_selected_municipality_and_revision(self):
        layer = self.pack()[0]
        asset = layer["frames"][0]["asset"]
        u,v = _mx(-2.4875)*1024, _my(37.0375)*1024
        for code,visible in [("north",True),("south",False)]:
            image = Image.open(BytesIO(grids.tile(self.root,asset,10,int(u),int(v),[code])))
            self.assertEqual(image.getpixel((int((u%1)*256),int((v%1)*256)))[3] > 0,visible)
        self.data[0,0,0] = 8
        self.pack()
        self.assertRaisesRegex(ValueError,"changed",grids.tile,self.root,asset,10,int(u),int(v),["north"])

    def test_reuse_pti_source_and_fetch_missing_rectangle_only(self):
        cached = self.root/"sources/weather/andarax/pti/netcdf/tmin-2024-01-01-2024-12-31.nc"
        cached.parent.mkdir(parents=True)
        cached.touch()
        x,y = np.array([-2.4875]),np.array([37.0375,37.0125])
        def subset(path,variable,first,last,index):
            offset = 0 if path == cached else 1
            return [first], y[offset:offset+1], x, np.array([[[offset+1]]])
        with patch("weather_sources.read_subset",side_effect=subset), patch("weather_sources.ncss_file") as fetch:
            data = grids._pti_field(self.root, WEATHER_SOURCES["pti"]["variables"][1],
                                    1,self.first,self.first,y,x,np.ones((2,1),bool))
        self.assertEqual(fetch.call_count,1)
        self.assertEqual(fetch.call_args.args[2],[-2.4905,37.0095,-2.4845,37.0155])
        np.testing.assert_array_equal(data.ravel(), [1.,2.])

    def test_orbit_preserves_native_centres_and_reuses_cached_period(self):
        _, _, y, x = grids._region(self.root,self.region,.1)
        self.assertEqual(y.tolist(),[37.0])
        self.assertEqual(x.tolist(),[-2.5])
        values = [np.array([[[v]]]) for v in (2.,-4.,7.)]
        result = (([self.first],y,x,values),self.first,"test")
        with patch.object(orbit_weather,"_hourly",return_value=result) as reader:
            for _ in range(2):
                block, _ = grids._era_block(self.root,self.first,self.first,y,x)
                np.testing.assert_array_equal(block.ravel(),[2.,-4.,7.])
            self.assertEqual(reader.call_count,1)
        self.data = block
        layer = self.pack("era5")[0]
        self.assertEqual(layer["id"],"era5-land-rain")
        self.assertIn("EODC",layer["values"]["sourceRelease"])

    def test_era_refresh_accepts_new_days_on_the_same_date_and_keeps_good_checkpoint(self):
        y, x = np.array([37.0]), np.array([-2.5])
        last = self.first + 2 * grids.DAY

        def release(count):
            days = [self.first + i * grids.DAY for i in range(count)]
            values = [self.data[:count, field, :1, :1] for field in range(3)]
            return (days, y, x, values), self.first, "test"

        with patch.object(orbit_weather, "_hourly", side_effect=[release(1), release(2), release(1)]):
            for expected in (1, 2):
                block, _ = grids._era_block(self.root, self.first, last, y, x)
                self.assertEqual(len(block), expected)
            with self.assertRaisesRegex(ValueError, "coverage regressed"):
                grids._era_block(self.root, self.first, last, y, x)
        with np.load(next(self.root.glob("*.npz")), allow_pickle=False) as checkpoint:
            self.assertEqual(len(checkpoint["days"]), 2)

    def test_reject_inverted_extremes_negative_rain_and_flipped_orbit_rows(self):
        for i,v in ((0,-1),(1,20),(2,67)):
            data = self.data.copy()
            data[0,i,0] = v
            self.assertRaises(ValueError,grids._validate,data)
        y,x = np.array([37.1,37.0]),np.array([-2.5])
        result = (([self.first],y[::-1],x,[]),self.first,"test")
        with patch.object(orbit_weather,"_hourly",return_value=result):
            self.assertRaisesRegex(ValueError,"latitude",grids._era_block,self.root,self.first,self.first,y,x)

    def test_shorter_refresh_keeps_the_published_data(self):
        original = self.pack()[0]
        self.data = self.data[:2]
        self.assertRaisesRegex(ValueError,"coverage regressed",self.pack)
        body = dict(asset=original["weatherDays"]["prefix"]+"2024-02-28-3",lon=-2.4875,lat=37.0375)
        self.assertEqual(grids.pixel(self.root,body,["north"])["values"],[13])

    def test_use_published_rainfall_for_native_temperature_grid(self):
        from regional_rain import ARCHIVE
        from regional_rain_build import _pack
        import json
        import sqlite3
        path = self.root / ARCHIVE
        path.parent.mkdir(parents=True)
        grid = dict(step=.025, west=-2.525,north=37.05,height=2,width=2)
        metadata = dict(grid=grid, ids=["north","south"], start="1961-01-01",end="2024-12-31")
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE metadata(json TEXT)")
            db.execute("CREATE TABLE frames(cadence TEXT, day TEXT, amounts BLOB)")
            db.execute("INSERT INTO metadata VALUES(?)",(json.dumps(metadata),))
            db.execute("INSERT INTO frames VALUES('daily',?,?)",
                       (str(self.first),_pack(np.array([[100,12],[200,5]]))))
            db.commit()
        y,x = np.array([37.0375,37.0125]),np.array([-2.4875])
        with patch.object(grids, "_pti_field", side_effect=AssertionError("Unnecessary weather transfer")):
            values = grids._pti_rain(self.root,None,self.first,self.first,y,x,np.ones((2,1),bool),self.region["ids"])
        np.testing.assert_array_equal(values.ravel(), [12.,5.])


if __name__ == "__main__":
    unittest.main()
