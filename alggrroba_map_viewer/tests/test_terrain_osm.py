"""Exercise the local OSM pipeline without contacting the source provider."""

from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import terrain_osm as osm
except ImportError:
    osm = None


# A square near Alhama. The road crosses it, and there is a village
# point both inside the study area and outside the 20 km buffer.
AREA = {"type": "Polygon", "coordinates": [[[-2.65, 36.95], [-2.57, 36.95], [-2.57, 37],
                                              [-2.65, 37], [-2.65, 36.95]]]}
DATA = """<osm version="0.6">
  <node id="1" lat="36.98" lon="-2.8" />
  <node id="2" lat="36.98" lon="-2.5"><tag k="place" v="village"/><tag k="name" v="Peña"/></node>
  <node id="3" lat="36.97" lon="-2.5" />
  <node id="4" lat="36.97" lon="-2.52" />
  <node id="5" lat="36.98" lon="-2.6"><tag k="place" v="village"/><tag k="name" v="Inside"/></node>
  <node id="6" lat="36.98" lon="-2.1"><tag k="place" v="village"/><tag k="name" v="Too far"/></node>
  <node id="7" lat="36.97" lon="-2.6" />
  <node id="8" lat="36.97" lon="-2.62" />
  <node id="9" lat="36.95" lon="-2.61"><tag k="place" v="hamlet"/><tag k="name" v="At edge"/></node>
  <way id="1"><nd ref="1"/><nd ref="2"/><tag k="highway" v="primary"/></way>
  <way id="2"><nd ref="2"/><nd ref="3"/><tag k="highway" v="secondary"/></way>
  <way id="3"><nd ref="3"/><nd ref="4"/><tag k="highway" v="residential"/></way>
  <way id="4"><nd ref="2"/><nd ref="4"/><tag k="highway" v="track"/></way>
  <way id="5"><nd ref="1"/><nd ref="3"/><tag k="waterway" v="river"/></way>
  <way id="6"><nd ref="2"/><nd ref="3"/><nd ref="4"/><nd ref="2"/><tag k="landuse" v="residential"/></way>
  <way id="7"><nd ref="5"/><nd ref="7"/><tag k="highway" v="secondary"/></way>
  <way id="8"><nd ref="7"/><nd ref="8"/><tag k="highway" v="residential"/></way>
  <way id="9"><nd ref="5"/><nd ref="8"/><tag k="highway" v="track"/></way>
  <way id="10"><nd ref="5"/><nd ref="7"/><nd ref="8"/><nd ref="5"/><tag k="landuse" v="residential"/></way>
  <way id="11"><nd ref="2"/><nd ref="3"/><tag k="waterway" v="stream"/></way>
</osm>"""


@unittest.skipIf(osm is None, "Run terrain tests with QGIS Python.")
class TerrainOsmTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.file = self.root / "places.osm"
        self.file.write_text(DATA, encoding="utf-8")

    def test_features_split_at_study_boundary_and_water_is_only_inside(self):
        study, extent = osm._masks(AREA)
        rows = list(osm._features(self.file, study, extent, lambda *_: None))
        self.assertEqual({row[0] for row in rows}, set(osm.LAYERS))
        self.assertEqual([name for group, geometry, name, rank in rows if group == "places"], ["Peña"])
        self.assertCountEqual([name for group, _, name, _ in rows if group == "study-places"], ["Inside", "At edge"])
        self.assertEqual([group for group, *_ in rows if "water" in group], ["study-water"])
        road = next(geom for group, geom, *_ in rows if group == "main")
        self.assertEqual(len(road.geoms), 2)
        inside = next(geom for group, geom, *_ in rows if group == "study-main")
        self.assertAlmostEqual(road.length + inside.length, .3)
        ring = extent.difference(study)
        for group, geom, *_ in rows:
            mask = study if group.startswith("study-") else ring
            self.assertTrue(mask.covers(geom), group)

    def test_plain_xyz_vector_tiles_and_cancel_preserves_archive(self):
        with patch.object(osm, "_download", return_value=self.file):
            meta = osm.build_osm(self.root, self.root, AREA, lambda *_: None)
            output = self.root / "osm.sqlite"
            with closing(sqlite3.connect(output)) as db:
                rows = db.execute("SELECT z,x,y,data FROM tiles").fetchall()
            self.assertTrue(meta["studyOverlay"])
            self.assertEqual(len(rows), meta["tileCount"])
            self.assertEqual(max(z for z, *_ in rows), meta["maxZoom"])
            for z, x, y, tile in rows:
                self.assertLess(y, 2 ** (z - 1))  # northern hemisphere XYZ, not TMS
                self.assertFalse(tile.startswith(b"\\x1f\\x8b"))
            self.assertTrue(any("Peña".encode() in tile for *_, tile in rows))
            self.assertTrue(any(b"study-places" in tile and b"Inside" in tile for *_, tile in rows))
            self.assertTrue(any(b"study-water" in tile for *_, tile in rows))
            self.assertFalse(any(b"Too far" in tile for *_, tile in rows))
            initial = output.read_bytes()

            def pause(stage, *_):
                if stage.startswith("Saving"):
                    raise InterruptedError()

            with self.assertRaises(InterruptedError):
                osm.build_osm(self.root, self.root, AREA, pause)
            self.assertEqual(output.read_bytes(), initial)

    def test_verified_local_extract_is_used_offline(self):
        cache = self.root / "sources" / "andarax" / "terrain"
        cache.mkdir(parents=True)
        path = cache / f"andalucia-{osm._digest(self.file)}.osm.pbf"
        self.file.replace(path)
        with patch.object(osm.requests, "get", side_effect=AssertionError("Unexpected network access")):
            self.assertEqual(osm._download(self.root, lambda *_: None, False), path)

    def test_interrupted_download_resumes_matching_extract(self):
        digest = osm._digest(self.file)
        payload = self.file.read_bytes()
        checksum = MagicMock()
        checksum.__enter__.return_value.text = f"{digest}  andalucia-latest.osm.pbf"
        initial = MagicMock()
        initial.__enter__.return_value.headers = {"Content-Length": str(len(payload))}
        initial.__enter__.return_value.iter_content.return_value = [payload[:100], payload[100:]]
        resumed = MagicMock()
        resumed.__enter__.return_value.status_code = 206
        resumed.__enter__.return_value.headers = {
            "Content-Length": str(len(payload) - 100),
            "Content-Range": f"bytes 100-{len(payload) - 1}/{len(payload)}",
        }
        resumed.__enter__.return_value.iter_content.return_value = [payload[100:]]

        def pause(stage, *_):
            if stage.startswith("Downloading"):
                raise InterruptedError()

        with patch.object(osm.requests, "get", side_effect=[checksum, initial, checksum, resumed]) as fetch:
            with self.assertRaises(InterruptedError):
                osm._download(self.root, pause, False)
            path = osm._download(self.root, lambda *_: None, False)
            self.assertEqual(fetch.call_args.kwargs["headers"], {"Range": "bytes=100-"})
            self.assertEqual(path.read_bytes(), payload)
