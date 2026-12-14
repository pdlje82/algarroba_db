"""Persist per-fire, per-view label offsets independently of the wildfire catalogue."""

from archive import TOKEN, WILDFIRE_LABELS, preparation_lock, read_record, write_record


def checked_position(item, *, reset=False):
    fields = {"id", "mode"} if reset else {"id", "mode", "dx", "dy"}
    if not isinstance(item, dict) or set(item) != fields:
        raise ValueError("Provide the complete wildfire label position.")
    if not isinstance(item["id"], str) or not TOKEN.fullmatch(item["id"]) or item["mode"] not in ("2d", "3d"):
        raise ValueError("Choose a wildfire and either 2D or 3D.")
    if not reset:
        for value in (item["dx"], item["dy"]):
            if type(value) not in (int, float) or not -10_000_000 <= value <= 10_000_000:
                raise ValueError("Check the wildfire label offsets.")
    return item


def read_labels(root):
    record = read_record(root / WILDFIRE_LABELS)
    if record == {}:
        return []
    if not isinstance(record, dict) or not isinstance(record.get("positions"), list):
        raise ValueError("Cannot read the saved wildfire label positions.")
    return [checked_position(item) for item in record["positions"]]


def store_label(root, change):
    if not isinstance(change, dict) or change.get("action") not in ("move", "reset"):
        raise ValueError("Choose a wildfire label to move or reset.")
    reset = change["action"] == "reset"
    position = {k: v for k, v in change.items() if k != "action"}
    if position or not reset:
        checked_position(position, reset=reset)

    path = root / WILDFIRE_LABELS
    with preparation_lock(path):
        positions = []
        if position:
            key = position["id"], position["mode"]
            positions = [item for item in read_labels(root) if (item["id"], item["mode"]) != key]
            if not reset:
                positions.append(position)
        write_record(path, {"positions": positions})
    return positions
