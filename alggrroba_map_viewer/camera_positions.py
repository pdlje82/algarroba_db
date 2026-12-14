"""Named 3D views for Andarax, stored separately from map layers and dates."""

from archive import CAMERA_FILE, preparation_lock, read_record, write_record


class CameraConflict(RuntimeError):
    pass


def in_range(number, low, high):
    return type(number) in (int, float) and low <= number <= high


def checked_position(value):
    fields = {"name", "center", "zoom", "pitch", "bearing"}
    # Keep pre-lens views intact for exact comparisons against the saved record.
    if not isinstance(value, dict) or set(value) not in (fields, fields | {"focalLength"}):
        raise ValueError("Provide the complete camera position.")
    if "focalLength" in value and (type(value["focalLength"]) is not int or not 18 <= value["focalLength"] <= 120):
        raise ValueError("Choose a whole focal length from 18 to 120 mm.")
    name = value["name"].strip() if isinstance(value["name"], str) else ""
    if not 1 <= len(name) <= 80 or not name.isprintable() or name.casefold() == "new item":
        raise ValueError("Choose a camera name of 1 to 80 characters. “New item” is reserved.")
    center = value["center"]
    if (not isinstance(center, list) or len(center) != 2 or not in_range(center[0], -180, 180)
            or not in_range(center[1], -85.051129, 85.051129) or not in_range(value["zoom"], 7, 18)
            or not in_range(value["pitch"], 0, 75) or not in_range(value["bearing"], -180, 180)):
        raise ValueError("Check the camera centre, zoom, tilt and bearing.")
    return {**value, "name": name}


def read_positions(root):
    record = read_record(root / CAMERA_FILE)
    if record == {}:
        return []
    if not isinstance(record, dict) or not isinstance(record.get("positions"), list):
        raise ValueError("Cannot read the saved camera positions.")
    return [checked_position(item) for item in record["positions"]]


def store_position(root, change):
    if not isinstance(change, dict) or "previous" not in change:
        raise ValueError("Choose a camera position to save or delete.")
    previous = checked_position(change["previous"]) if change["previous"] is not None else None
    if change.get("action") == "save" and set(change) == {"action", "position", "previous"}:
        position = checked_position(change["position"])
    elif change.get("action") == "delete" and set(change) == {"action", "previous"} and previous is not None:
        position = None
    else:
        raise ValueError("Choose a camera position to save or delete.")
    path = root / CAMERA_FILE
    with preparation_lock(path):
        positions = read_positions(root)
        # Compare the exact view that was opened, so a second window cannot
        # silently overwrite a newer view saved under the same name.
        try:
            index = positions.index(previous) if previous is not None else None
        except ValueError:
            raise CameraConflict("This position changed in another window. Reload the camera positions and try again.") from None
        if position is None:
            del positions[index]
        elif any(i != index and item["name"].casefold() == position["name"].casefold()
                 for i, item in enumerate(positions)):
            raise ValueError("A camera position already uses that name.")
        elif index is None:
            positions.append(position)
        else:
            positions[index] = position
        write_record(path, {"positions": positions})
    return positions
