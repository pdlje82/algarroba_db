"""Store named probes and simple polygons in the local map directory."""

from archive import MAP_NOTES, TOKEN, preparation_lock, read_record, write_record

MAX_NAME_LENGTH = 120
MAX_VERTICES = 1000
COORDINATE_SCALE = 10**7
VISIBILITY_OPTIONS = {"showSymbol", "showValue", "showLabel"}


class NoteConflict(RuntimeError):
    pass


def coordinate(position):
    if (not isinstance(position, list) or len(position) != 2
            or any(type(value) not in (int, float) for value in position)
            or not -180 <= position[0] <= 180 or not -90 <= position[1] <= 90):
        raise ValueError("Map notes need valid longitude and latitude coordinates.")
    return tuple(round(value * COORDINATE_SCALE) for value in position)


def degrees(position):
    return [value / COORDINATE_SCALE for value in position]


def cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def segments_intersect(a, b, c, d):
    if (max(a[0], b[0]) < min(c[0], d[0]) or max(c[0], d[0]) < min(a[0], b[0])
            or max(a[1], b[1]) < min(c[1], d[1]) or max(c[1], d[1]) < min(a[1], b[1])):
        return False
    return cross(a, b, c) * cross(a, b, d) <= 0 and cross(c, d, a) * cross(c, d, b) <= 0


def polygon(vertices):
    if not isinstance(vertices, list) or not 3 <= len(vertices) <= MAX_VERTICES:
        raise ValueError("Draw between 3 and 1,000 corners for the region.")
    corners = [coordinate(vertex) for vertex in vertices]
    if len(set(corners)) != len(corners):
        raise ValueError("Each corner must be at a different location. The region closes when you save it.")
    segments = list(zip(corners, corners[1:] + corners[:1]))
    for index, (start, end) in enumerate(segments):
        previous = corners[index - 1]
        if cross(previous, start, end) == 0 and (
            (previous[0] - start[0]) * (end[0] - start[0]) + (previous[1] - start[1]) * (end[1] - start[1]) > 0
        ):
            raise ValueError("The region edges must not overlap.")
        # Adjacent edges share an endpoint by construction, including the first and last edges.
        for other in range(index + 2, len(segments) - (index == 0)):
            if segments_intersect(start, end, *segments[other]):
                raise ValueError("The region edges must not cross.")
    area = sum(cross(corners[0], start, end) for start, end in segments)
    if area == 0:
        raise ValueError("Draw a region that encloses an area.")
    if area < 0:
        corners = corners[:1] + corners[:0:-1]
    return {"type": "Polygon", "coordinates": [[degrees(point) for point in corners + corners[:1]]]}


def read_notes(root):
    return read_record(root / MAP_NOTES) or {"type": "FeatureCollection", "features": []}


def note_geometry(payload):
    if not isinstance(payload, dict) or set(payload) != {"type", "coordinates"}:
        raise ValueError("Provide a point or polygon for the map note.")
    geometry_type = payload["type"]
    positions = payload["coordinates"]
    if geometry_type == "Point":
        return {"type": geometry_type, "coordinates": degrees(coordinate(positions))}
    if geometry_type != "Polygon" or not isinstance(positions, list) or len(positions) != 1:
        raise ValueError("Draw a single polygon for the region of interest.")
    ring = positions[0]
    if not isinstance(ring, list) or not 4 <= len(ring) <= MAX_VERTICES + 1 or ring[0] != ring[-1]:
        raise ValueError("Draw a closed region with 3 to 1,000 corners.")
    return polygon(ring[:-1])


def store_note(root, change):
    if not isinstance(change, dict) or change.keys() - ({"action", "id", "name", "geometry"} | VISIBILITY_OPTIONS):
        raise ValueError("Choose a map note to save or remove.")
    action, note_id = change.get("action"), change.get("id")
    if action not in ("add", "edit", "remove") or not isinstance(note_id, str) or not TOKEN.fullmatch(note_id):
        raise ValueError("Choose a map note to save or remove.")
    edits = change.keys() - {"action", "id"}
    if ((action == "add" and not {"name", "geometry"}.issubset(edits))
            or (action == "edit" and not edits) or (action == "remove" and edits)):
        raise ValueError("Provide the details for this map note action.")

    # Missing options mean visible. Keep old notes intact until the user edits them.
    options = {key: change[key] for key in edits & VISIBILITY_OPTIONS}
    if any(type(value) is not bool for value in options.values()):
        raise ValueError("Visibility settings must be on or off.")
    name = None
    if "name" in edits:
        name = change["name"]
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= MAX_NAME_LENGTH:
            raise ValueError(f"Enter a name between 1 and {MAX_NAME_LENGTH} characters.")
        name = name.strip()
    geometry = note_geometry(change["geometry"]) if "geometry" in edits else None

    path = root / MAP_NOTES
    with preparation_lock(path):
        notes = read_notes(root)
        features = notes["features"]
        index = next((i for i, feature in enumerate(features) if feature["id"] == note_id), None)
        if action == "edit" and index is None:
            raise NoteConflict("This note was removed in another window. Reopen the viewer to load the current notes.")
        if options:
            kind = (geometry or features[index]["geometry"])["type"]
            if kind == "Point" and "showLabel" in options:
                raise ValueError("Use the measurement setting for a probe's name and value.")
            if kind == "Polygon" and "showValue" in options:
                raise ValueError("Regions have a label instead of a point measurement.")
        if action == "add":
            feature = {"type": "Feature", "id": note_id, "properties": {"name": name, **options}, "geometry": geometry}
            if index is not None:
                if features[index] != feature:
                    raise NoteConflict("A note with this ID already exists. Reopen the viewer to see the saved note.")
                return notes
            features.append(feature)
        elif action == "remove":
            if index is None:
                return notes
            del features[index]
        else:
            feature = features[index]
            if geometry is not None:
                if feature["geometry"]["type"] != geometry["type"]:
                    raise ValueError("Keep the original geometry type for this note.")
                feature["geometry"] = geometry
            if name is not None:
                feature["properties"]["name"] = name
            feature["properties"].update(options)
        write_record(path, notes)
    return notes
