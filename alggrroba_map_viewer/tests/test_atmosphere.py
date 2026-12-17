"""Tiny CERRA and terrain publications. No account, external requests or user maps."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import atmosphere as atm
import fog_cerra as cerra
import fog_history
import fog_jobs
from archive import checksum, write_record
from fog_physics import AIR_VALID, INVERSION, LIFT, WIND_VALID, WINDWARD


def signature(path):
    stat = path.stat()
    return dict(sha256=checksum(path), bytes=stat.st_size, mtime=stat.st_mtime_ns)


class Atmosphere(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(cerra, "AREA", (37., -2.55, 37., -2.50)))
        self.scope = "a"*16
        self.folder = self.root / fog_jobs.BASE / self.scope
        self.folder.mkdir(parents=True)
        self.cells = dict(lon=np.array([-2.55, -2.525, -2.50, -2.55]), lat=np.full(4, 37.),
                          inside=np.array([True, True, True, False]), cold=np.array([0., .1, .2, .3]),
                          exposure=np.array([.25, .5, .75, .8]))
        fog_jobs.save(self.folder / "terrain.npz", self.cells)
        raw = self.root / cerra.FOLDER
        raw.mkdir(parents=True)
        files = {}
        for i, stamp in enumerate((cerra.WARMUP, "2021-01", "2021-02")):
            shape = 2, len(cerra._origins(stamp))*3
            data = {k: np.full(shape, v, "f") for k, v in
                    dict(t=20, d=10, u=0, v=-2, solar=10*i, cloud=80, low=50).items()}
            data["solar"][:, -1] = 100+i
            data["t"][1] = 24
            if i == 0:
                data["height"] = np.array([100, 200], "f")
            if i == 1:
                data["t"][0, :3] = [-4, 4, np.nan]
                data["t"][1, :3] = [4, -4, 8]
                data["d"][:, :3] = -5
                data["d"][0, 3] = np.nan
                data["u"][0, :2] = [1, -1]
                data["u"][1, :2] = [-1, 1]
                data["v"][1, 2:4] = [-2, 2]
                data["v"][1, 4] = 0
            for key, base in (("liquid", 0), ("level_t", 15), ("level_d", 5)):
                data[key] = (np.full((*shape, 6), base, "f") + np.arange(6, dtype="f"))
            data["liquid"][:, -1] += i*10+1
            path = raw / (stamp+".npz")
            np.savez_compressed(path, month=stamp, version=cerra.VERSION, area=cerra.AREA, levels=cerra.LEVELS, **data)
            files[stamp] = signature(path)
        write_record(raw/"manifest.json", dict(source=cerra._metadata(), files=files))

        source = cerra.prefix_revision(self.root, 2)
        cache = fog_jobs._cache_key(self.folder, "incremental")
        self.cache = self.folder / cache
        self.cache.mkdir()
        files = {}
        for stamp in ("2021-01", "2021-02"):
            for name, count in (("core", 3), ("ring", 1)):
                shape = count, len(cerra._origins(stamp))*3
                flags = np.full(shape, AIR_VALID | WIND_VALID | WINDWARD, "u2")
                flags[:, ::2] |= INVERSION | LIFT
                flags[:, 1] = 0
                data = dict(flags=flags, summary=fog_history.summary(flags, stamp),
                            adjustment=np.full(shape, 135 if name == "core" else 140, "u1"),
                            humidity=np.full(shape, 100, "u1"))
                path = self.cache / f"{name}-{stamp}.npz"
                fog_jobs.save(path, fog_history.partition(data))
                files[path.name] = signature(path)
        write_record(self.cache / "files.json", files)
        self.revision = fog_jobs._map_revision(cache, source, 2, "ring")
        self.meta = dict(ready=True, contextReady=True, ring=True, incremental=True, months=2,
                         partial=True, first="2021-01-01", last="2021-02-28",
                         revision=self.revision, source=source, cache=cache)
        write_record(self.folder / "history.json", self.meta)

    def asset(self, field="temp", level=2, mode="blend", agg="mean", threshold="0",
              first="20210101", last=None, months="fff", hour=24):
        return (f"fog-a2-{self.scope}-{self.revision}-{field}-{level}-{mode}-{agg}-{threshold}-"
                f"{first}-{last or first}-{months}-{hour}")

    def values(self, *args, **kwargs):
        return atm.resolve(self.root, self.asset(*args, **kwargs))[1]

    def rows(self, asset, sites=(0, 1, 2, 3)):
        chunks = atm.series(self.root, self.cells, atm.parse(asset), sites)
        times, data = zip(*chunks)
        return np.concatenate(times), np.concatenate(data, axis=1)

    def test_validate_modes_levels_dates_and_stale_maps(self):
        opts = atm.parse(self.asset(agg="below", threshold="m3.5"))
        self.assertEqual(opts["threshold"], -3.5)
        for settings in (dict(field="liquid"), dict(field="temp", level=10), dict(mode="terrain"),
                         dict(level=10, field="direction", agg="max"), dict(field="inversion", mode="terrain", agg="below"),
                         dict(months="0"), dict(last="20210301"), dict(last="20210102", hour=28), dict(threshold="NaN")):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                self.values(**settings)
        with self.assertRaises(ValueError):
            atm.resolve(self.root, self.asset().replace(self.revision, "b"*12))
        with self.assertRaises(ValueError):
            list(atm.series(self.root, self.cells, opts, [-1]))

    def test_complete_interpolation_preserves_float32_results_and_missing_pairs(self):
        rng = np.random.default_rng(42)
        # A non-contiguous source and enough rows to span several working strips.
        pair = tuple(rng.uniform(-12, 38, size=(47, 22)).astype("f").T for _ in range(2))
        for neighbours in (1, 2, 4):
            ids = rng.integers(0, 22, size=(3400, neighbours))
            ratios = rng.random(ids.shape, dtype=np.float32)
            ratios /= ratios.sum(axis=1, keepdims=True)
            refs = ids, ratios
            expected, _ = atm._paired(pair, *refs)
            for field in ("humidity", "spread", "direction", "speed"):
                np.testing.assert_array_equal(atm._convert(field, pair, refs), atm._convert(field, expected, None))
        a, b = pair
        b[0, 0] = np.nan
        expected, _ = atm._paired(pair, *refs)
        np.testing.assert_array_equal(atm._convert("humidity", pair, refs), atm._convert("humidity", expected, None))
        np.testing.assert_array_equal(atm._convert("vpd", (a, b, np.zeros((22, 1), "f")), refs), expected[0])

    def test_replay_retains_sixty_frames_but_rechecks_publication(self):
        atm._frame.cache_clear()
        self.addCleanup(atm._frame.cache_clear)
        # Simulate the five-year monthly replay with 60 distinct hours.
        frames = [self.asset("humidity", 100, first=f"202101{day:02}", hour=h)
                  for day in (2, 3, 4) for h in range(27, 47)]
        for asset in frames:
            atm.resolve(self.root, asset)
        with patch.object(atm, "_convert", side_effect=AssertionError("recomputed a cached frame")):
            for asset in frames:
                self.assertFalse(atm.resolve(self.root, asset)[1].flags.writeable)
        cache = atm._frame.cache_info()
        self.assertEqual((cache.hits, cache.misses, cache.maxsize), (60, 60, 64))
        write_record(self.folder / "history.json", dict(self.meta, revision="c"*12))
        with self.assertRaisesRegex(ValueError, "changed"):
            atm.resolve(self.root, frames[0])

    def test_utc_forecast_shift_and_madrid_month(self):
        np.testing.assert_equal(self.values("solar", 0, hour=27), 100)
        np.testing.assert_equal(self.values("solar", 0, hour=28), 10)
        time, values = self.rows(self.asset("solar", 0, first="20210201", months="2"))
        self.assertEqual(time[0], 743)
        np.testing.assert_equal(values[0, :3], [10, 101, 20])
        np.testing.assert_equal(self.values("liquid", 50, first="20210201", hour=27), 12)
        np.testing.assert_equal(self.values("temp", 500, mode="grid", hour=27), 20)
        np.testing.assert_equal(self.values("dew", 300, hour=27), 9)

    def test_blend_precedes_threshold_extrema_and_ignores_missing(self):
        np.testing.assert_allclose(self.values(hour=27), [-4, 0, 4, -4], atol=1e-5)
        np.testing.assert_allclose(self.values(agg="min"), [-4, 0, -4, -4], atol=1e-5)
        np.testing.assert_allclose(self.values(agg="max"), [20, 22, 24, 20])
        # Only the left station has a missing hour. Exactly 0 is not above 0.
        _, share, scale = atm.resolve(self.root, self.asset(agg="above"))
        self.assertEqual(scale, "atmshare")
        np.testing.assert_allclose(share, 100*np.array([21/22, 21/23, 22/23, 21/22]))
        np.testing.assert_allclose(self.values(mode="grid", agg="below", threshold="m3.5")[[0, 2]], [100/22, 100/23])

    def test_wind_components_circular_direction_and_calm(self):
        np.testing.assert_allclose(self.values("speed", 10, hour=27), [np.sqrt(5), 2, np.sqrt(5), np.sqrt(5)])
        self.assertTrue(np.isnan(self.values("direction", 10, hour=31)[2]))
        opts = atm.parse(self.asset("direction", 10))
        result = atm._reduce([(None, np.array([[359, 1], [0, 180], [np.nan, 270]]))], 3, opts)
        self.assertAlmostEqual(result[0], 0, places=4)
        self.assertTrue(np.isnan(result[1]))
        self.assertEqual(result[2], 270)

    def test_published_terrain_support_adjustment_and_hourly_vpd(self):
        local = dict(mode="terrain", hour=27)
        np.testing.assert_allclose(self.values("localtemp", **local), [-2, 2, 6, -1], atol=1e-5)
        self.assertTrue(np.isnan(self.values("localtemp", mode="terrain", hour=30)[0]))
        np.testing.assert_allclose(self.values("localhumidity", **local), 50)
        self.assertAlmostEqual(self.values("vpd", **local)[1], .61094 * np.exp(17.625*2/245.04) / 2, places=5)
        np.testing.assert_allclose(self.values("cold", **local), [0, 10, 20, 30])
        np.testing.assert_allclose(self.values("exposure", **local), [25, 50, 75, 80])
        for field in ("lift", "inversion", "exposure"):
            self.assertTrue(np.isnan(self.values(field, mode="terrain", hour=28)).all())
        self.meta["contextReady"] = False
        write_record(self.folder / "history.json", self.meta)
        for field, mode in (("temp", "grid"), ("temp", "blend"), ("cold", "terrain"), ("vpd", "terrain")):
            self.assertTrue(np.isnan(self.values(field, mode=mode)[-1]))

    def test_series_preserves_subset_order_and_matches_all_mean_maps(self):
        with patch.object(atm, "CHUNK", 12):
            for times, values in atm.series(self.root, self.cells, atm.parse(self.asset("lift", mode="terrain")),
                                            [0, 1, 2, 3]):
                self.assertEqual(len(times), values.shape[1])
                self.assertLessEqual(values.size, 12)
            times, data = self.rows(self.asset("localtemp", mode="terrain"), (3, 0, 3, 1))
            self.assertEqual(len(times), 23)
            np.testing.assert_allclose(data[:, 0], [-1, -2, -1, 2], atol=1e-5)
        for field, levels in atm.LEVELS.items():
            if field == "direction":
                continue
            for mode in (("terrain",) if field in atm.LOCAL else ("blend", "grid")):
                with self.subTest(field=field, mode=mode):
                    asset = self.asset(field, levels[0], mode, last="20210201")
                    _, values = self.rows(asset)
                    np.testing.assert_allclose(atm.resolve(self.root, asset)[1], np.nanmean(values, axis=1), rtol=2e-6)


if __name__ == "__main__":
    unittest.main()
