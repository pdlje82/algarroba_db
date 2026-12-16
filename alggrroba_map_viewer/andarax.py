"""Prepare selected maps for the approved Alpujarra–Andarax boundary."""

from contextlib import closing
from datetime import date
from hashlib import sha256
import json
from uuid import uuid4

import numpy as np
from osgeo import gdal, ogr

from alhama import frame
from andarax_boundary import TERQUE_SOURCE, fill_marked_gaps, include_terque, local_bookmarks, revise_boundary
from archive import ArchiveWriter, read_manifest, readonly
from geodata import (
    ANALYSIS_CRS, NDVI, NODATA, cutline_mask, display_tiles, geometry_bounds, keep_values, lonlat_bounds,
    make_raster, pack_raster, raster_painter, subset_grid, transform_geometry,
)
from import_products import SATELLITE
from regional import (
    candidates, grid_for, merge_ranges, mosaic, normalized_difference, prepare_reference_layers, prepare_windows,
    prioritize_years, region_boundary, satellite_layers, scene_assets, select_scene,
)
from satellite_import import ANDARAX_PRODUCTS, START, weeks
from satellite_progress import SatelliteProgress, log_message

TITLE = "Alpujarra–Andarax"
CELL = 10


def approve_boundary(root, target):
    preview = root / "andarax-draft.sqlite"
    manifest = read_manifest(preview)
    boundary = json.loads((root / manifest["boundaryValues"]["path"]).read_text(encoding="utf-8"))
    if boundary["geometry"] != manifest["boundary"]:
        raise ValueError("The reviewed boundary and its topographic preview differ.")
    boundary["geometry"] = include_terque(root, fill_marked_gaps(boundary["geometry"]))
    manifest["boundary"] = boundary["geometry"]
    boundary["properties"].update(name=TITLE, status="Approved study area")
    provenance = boundary["properties"].get("sources", [])
    boundary["properties"]["sources"] = list(dict.fromkeys([*provenance, TERQUE_SOURCE]))
    path = root / "sources" / "andarax" / "boundary.geojson"
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(boundary, ensure_ascii=False), encoding="utf-8")
    pending.replace(path)

    manifest.pop("boundaryPreview", None)
    topo = next(layer for layer in manifest["layers"] if layer["id"] == manifest["base"])
    topo.update(title="Topographic map", note="IGN / CNIG topography for the study area.")
    manifest.update(
        title=TITLE, subtitle="Approved study area · Topographic map", layers=[topo], contextMap=True,
        bookmarks=local_bookmarks(manifest.get("bookmarks", ())),
        boundaryValues={"path": path.relative_to(root).as_posix(), "crs": "4326"}, revision=uuid4().hex[:16],
    )
    with closing(readonly(preview)) as source, ArchiveWriter(target, resume=True) as writer:
        source.backup(writer.db)
        writer.publish(manifest)
    log_message(f"Published the approved boundary and saved topography in {target}.")


def saved_observations(root):
    old = root / "al20.sqlite"
    if not old.is_file():
        return []
    manifest = read_manifest(old)
    layer = next((layer for layer in manifest["layers"] if layer["id"] == "ndvi"), None)
    return layer["frames"] if layer else []


def reuse_pixels(root, observation, grid):
    relative = observation.get("values", {}).get("path")
    if not relative:
        return None
    directory = (root / "values" / "al20").resolve()
    path = (root / relative).resolve()
    if path.parent != directory or path.suffix != ".tif" or not path.is_file():
        log_message(f"Saved NDVI for {observation['captured']} is unavailable. Checking the source archive.")
        return None
    try:
        source = gdal.Open(str(path))
        aligned = gdal.Warp("", source, format="MEM", dstSRS=f"EPSG:{ANALYSIS_CRS}", outputBounds=grid["bounds"],
                            width=grid["width"], height=grid["height"], dstNodata=NODATA, resampleAlg="near")
        values = aligned.ReadAsArray().astype(np.float32, copy=False)
        values[~grid["mask"] | ~np.isfinite(values)] = NODATA
        return values
    except RuntimeError as error:
        log_message(f"Saved NDVI for {observation['captured']} could not be read. {error}")
        return None


def extension_grid(grid, old_boundary):
    mask = grid["mask"] & ~cutline_mask(old_boundary, grid["bounds"], grid["width"], grid["height"])
    return subset_grid(grid, mask)


def prepare_saved_capture(root, writer, observation, grid, extension, region, progress):
    captured = observation["captured"]
    progress.capture(captured, 0)
    progress.stage(f"Reading saved AL20 NDVI for {captured}")
    values = reuse_pixels(root, observation, grid)
    if values is None:
        return None
    reused = int(np.count_nonzero(values != NODATA))
    if not reused:
        return None

    items = []
    if extension:
        subset, extra = extension
        extra_bounds = lonlat_bounds(extra["bounds"])
        progress.stage(f"Checking added area for {captured}", receiving=True)
        items = candidates(extra_bounds, captured, captured, ("ndvi",)).get(captured, [])
        if items:
            progress.capture(captured, 2 * len(items))
            progress.stage("Reading red and near-infrared for the added area", receiving=True)
            fill_grid = {**extra, "mask": extra["mask"] & (values[subset] == NODATA)}
            bands, valid = mosaic(items, ("red", "nir"), fill_grid, progress)
            added = normalized_difference(bands[1], bands[0], valid)
            np.copyto(values[subset], added, where=added != NODATA)
    valid = int(np.count_nonzero(values != NODATA))
    coverage = round(100 * valid / np.count_nonzero(grid["mask"]), 2)
    sources = list(dict.fromkeys([*observation.get("sourceIds", []), *(item["id"] for item in items)]))
    timestamps = sorted({*observation.get("acquisitionTimestamps", []), *(item["properties"]["datetime"] for item in items)})
    fingerprint = sha256(repr(("reuse-v1", observation["values"]["path"], sources)).encode()).hexdigest()[:14]
    raw = make_raster(grid["bounds"], values, names=["NDVI"], units=["dimensionless"])
    progress.stage(f"Rendering {captured} with {reused:,} saved pixels and {valid - reused:,} new pixels")
    return pack_raster(
        writer, f"ndvi-{captured}-{fingerprint}", raw,
        frame(captured, captured, coverage=coverage, selectionCoverage=coverage, sourceIds=sources,
              acquisitionTimestamps=timestamps, sourceUrl=observation["sourceUrl"],
              reusedFrom={"archive": "al20", "asset": observation["asset"]},
              reusedPixels=reused, newPixels=valid - reused),
        region["bounds"], 14, palette=NDVI,
    )


def restore_saved_extension(writer, observation, original, grid, extension):
    from ndvi_composite import read_values, valid_pixels

    subset, extra = extension
    patch = reuse_pixels(writer.target.parent, original, extra)
    if patch is None or not valid_pixels(patch).any():
        return observation

    identity = sha256(repr((observation["asset"], original["values"]["path"], extra["bounds"])).encode())
    identity.update(extra["mask"].tobytes())
    key = identity.hexdigest()[:14]
    asset = f"ndvi-{observation['captured']}-terque-{key}"
    if saved := writer.asset(asset):
        return saved

    values = read_values(writer.target.parent, observation["values"], grid)
    added = valid_pixels(patch) & ~valid_pixels(values[subset])
    if not added.any():
        return observation
    np.copyto(values[subset], patch, where=added)
    count = int(np.count_nonzero(added))
    coverage = round(100 * np.count_nonzero(valid_pixels(values)) / np.count_nonzero(grid["mask"]), 2)
    raster = make_raster(grid["bounds"], values, names=["NDVI"], units=["dimensionless"])
    updated = {
        **observation, "asset": asset, "coverage": coverage, "selectionCoverage": coverage,
        "values": keep_values(writer.target, asset, raster),
        "reusedPixels": observation.get("reusedPixels", 0) + count,
        "sourceIds": list(dict.fromkeys([*observation.get("sourceIds", ()), *original.get("sourceIds", ())])),
        "acquisitionTimestamps": sorted(set(observation.get("acquisitionTimestamps", ()))
                                        | set(original.get("acquisitionTimestamps", ()))),
        "boundaryReuse": {"archive": "al20", "asset": original["asset"], "pixels": count},
    }
    # Repaint the tile ranges that can touch the extension and copy the rest.
    replacements = {
        tile[:3]: tile for tile in display_tiles(lonlat_bounds(extra["bounds"]), observation["maxZoom"],
                                                  raster_painter(raster, NDVI))
    }
    with writer.write_asset(asset, updated) as write_tiles:
        previous = writer.db.execute("SELECT z,x,y,mime,data FROM tiles WHERE asset=?", (observation["asset"],))
        write_tiles(tile for tile in previous if tile[:3] not in replacements)
        write_tiles(replacements.values())
    return updated


def update_andarax_boundary(root, target):
    original = read_manifest(target)
    geometry = include_terque(root, fill_marked_gaps(original["boundary"]))
    bookmarks = local_bookmarks(original.get("bookmarks", ()))
    if geometry == original["boundary"] and bookmarks == original.get("bookmarks", ()):
        log_message("The Andarax map already includes Terque and both shortcuts.")
        return
    work = revise_boundary(root, original, geometry, "Included the remainder of Terque", sources=(TERQUE_SOURCE,))
    if work is original:
        work = {**original, "revision": uuid4().hex[:16]}
    work["bookmarks"] = bookmarks
    updated_dates = 0

    with ArchiveWriter(target, append=True) as writer:
        if geometry != original["boundary"]:
            def project(shape):
                return transform_geometry(ogr.CreateGeometryFromJson(json.dumps(shape)), 4326, ANALYSIS_CRS)

            cutline = project(geometry)
            grid = grid_for({"utm": geometry_bounds(cutline), "cutline": cutline}, CELL)
            extension = extension_grid(grid, project(original["boundary"]))
            al20 = {item["captured"]: item for item in saved_observations(root)}
            ndvi = next((layer for layer in work["layers"] if layer["id"] == "ndvi"), None)
            if ndvi and extension and al20:
                captures = []
                for item in ndvi["frames"]:
                    old_capture = al20.get(item["captured"])
                    updated = restore_saved_extension(writer, item, old_capture, grid, extension) if old_capture else item
                    captures.append(updated)
                    if updated["asset"] != item["asset"]:
                        updated_dates += 1
                        log_message(f"{updated['captured']}: reused {updated['boundaryReuse']['pixels']:,} Terque NDVI pixels.")
                ndvi["frames"] = captures
        writer.publish(work)
    log_message(f"Included Terque and published both shortcuts. Reused AL20 NDVI for {updated_dates:,} dates.")


def build_andarax(args, target):
    if args.through < START:
        raise ValueError("The end date must be on or after 1 January 2017.")
    if not target.is_file():
        approve_boundary(args.data_dir, target)
    previous = read_manifest(target)
    boundary = json.loads((args.data_dir / previous["boundaryValues"]["path"]).read_text(encoding="utf-8"))
    if previous["boundary"] != boundary["geometry"]:
        raise ValueError("The approved cutline differs from the published archive.")
    cutline = transform_geometry(ogr.CreateGeometryFromJson(json.dumps(boundary["geometry"])), 4326, ANALYSIS_CRS)
    region = {"utm": geometry_bounds(cutline), "cutline": cutline, "bounds": previous["bounds"]}
    frames = {key: {} for key in SATELLITE}
    ranges = {key: [] for key in frames}
    for spec in (layer for layer in previous["layers"] if layer["id"] in SATELLITE):
        frames[spec["id"]] = {item["captured"]: item for item in spec["frames"]}
        ranges[spec["id"]] = spec.get("coverage", [])
    issues = {entry["key"]: entry for entry in previous.get("sourceIssues", [])}
    reference_layers = {layer["id"]: layer for layer in previous["layers"] if layer["kind"] != "satellite"}

    with ArchiveWriter(target, append=True) as writer, SatelliteProgress(args.data_dir, area="andarax") as progress:
        def publish(verify):
            satellite = satellite_layers(frames, ranges)
            layers = [*reference_layers.values(), *satellite]
            coverage = merge_ranges([window for entries in ranges.values() for window in entries])
            manifest = {
                **previous, "end": max(str(args.through), previous["end"]), "revision": uuid4().hex[:16],
                "subtitle": "Approved study area · Local map archive",
                "defaultLayer": "ndvi" if frames["ndvi"] else previous["base"],
                "coverage": coverage, "sourceIssues": list(issues.values()), "layers": layers,
            }
            writer.publish(manifest, verify=verify)
            reused = sum(bool(item.get("reusedPixels")) for item in frames["ndvi"].values())
            if args.basemap_only and additions:
                log_message("Published reference maps · " + ", ".join(item["title"] for item in additions))
            elif satellite:
                captures = ", ".join(f"{key} {len(entries):,}" for key, entries in frames.items() if entries)
                log_message(f"Published satellite captures ({captures}; {reused:,} with reused NDVI pixels).")
            else:
                log_message(f"Published {len(layers)} map layers.")

        additions = prepare_reference_layers(args, writer, region, args.through, stage=progress.stage)
        reference_layers.update((layer["id"], layer) for layer in additions)
        if args.basemap_only:
            publish(verify=True)
            return
        if additions:
            publish(verify=False)

        requested = tuple(sorted(set(args.satellite_layer or ANDARAX_PRODUCTS)))

        def needs(layer, first, last):
            return not any(lo <= str(first) and str(last) <= hi for lo, hi in ranges[layer])

        windows = [window for window in weeks(START, args.through) if any(needs(key, *window) for key in requested)]
        if not windows:
            return
        grids = {size: grid_for(region, size) for size in (10, 20)}
        saved = {}
        if "ndvi" in requested:
            window_for_date = {
                str(date.fromordinal(day)): window
                for window in windows if needs("ndvi", *window)
                for day in range(window[0].toordinal(), window[1].toordinal() + 1)
            }
            for observation in sorted(saved_observations(args.data_dir), key=lambda item: item.get("coverage", 0), reverse=True):
                if window := window_for_date.get(observation["captured"]):
                    saved.setdefault(window, []).append(observation)
        extension = extension_grid(grids[CELL], region_boundary(args.data_dir)[0]) if saved else None
        if saved:
            log_message(f"Found saved AL20 NDVI in {len(saved)} of {len(windows):,} pending date windows.")

        def prepare_capture(first, last):
            needed = [key for key in requested if needs(key, first, last)]
            packed = {}
            for observation in saved.get((first, last), ()):
                restored = prepare_saved_capture(args.data_dir, writer, observation, grids[CELL], extension, region, progress)
                if restored:
                    packed["ndvi"] = restored
                    needed.remove("ndvi")
                    break
            if not needed:
                return packed
            selected = select_scene(region["bounds"], (first, last), grids[20], needed,
                                    latest=last == args.through and last.weekday() not in (0, 3),
                                    receive=progress.bytes_received)
            if selected:
                _, captured, score, items = selected
                log_message(f"{first} to {last}: {captured} · {score:.1%} clear · {len(items)} source tiles")
                packed.update(scene_assets(writer, captured, score, items, grids, region, needed, progress))
            return packed

        def work():
            cached = sorted(saved, reverse=True)
            for window in cached[:1]:
                yield window, True
            recent = [window for window in reversed(windows[-3:]) if window not in saved]
            for window in recent + cached[1:]:
                yield window, True
            yield from prioritize_years([window for window in windows if window not in saved and window not in recent],
                                        frames, requested)

        args.pause_file = None
        args.publish_every = 4
        args.continue_on_source_error = True
        prepare_windows(args, writer, progress, work(), frames, ranges, requested, issues, publish, prepare_capture)
