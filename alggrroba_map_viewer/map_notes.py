"""Store one point of interest and one simple polygon in the local map directory."""

from archive import MAP_NOTES, preparation_lock, read_record, write_record

LABELS = {"marker": "Point of interest", "roi": "Region of interest"}
MAX_VERTICES = 1000
COORDINATE_SCALE = 10**7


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


def store_note(root, change):
    if not isinstance(change, dict) or len(change) != 1 or next(iter(change)) not in LABELS:
        raise ValueError("Choose one marker or region of interest.")
    note_id, positions = next(iter(change.items()))
    geometry = None
    if positions is not None:
        geometry = ({"type": "Point", "coordinates": degrees(coordinate(positions))}
                    if note_id == "marker" else polygon(positions))
    path = root / MAP_NOTES
    with preparation_lock(path):
        notes = read_notes(root)
        notes["features"] = [feature for feature in notes["features"] if feature["id"] != note_id]
        if geometry:
            notes["features"].append({
                "type": "Feature", "id": note_id, "properties": {"name": LABELS[note_id]}, "geometry": geometry,
            })
        write_record(path, notes)
    return notes
