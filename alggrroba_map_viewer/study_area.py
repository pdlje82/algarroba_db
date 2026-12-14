"""Persistent display and analysis selections. Source archive boundaries stay fixed."""

import re

from andarax_boundary import boundary_key
from archive import STUDY_AREA, preparation_lock, read_manifest, read_record, write_record
from ndvi_series import MONTHLY_LAYER, ready_series


_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,31}")


def _codes(ids):
    if (not isinstance(ids, list) or len(ids) > 256
            or not all(isinstance(code, str) and _CODE.fullmatch(code) for code in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError("Provide up to 256 distinct municipality codes.")
    return ids


def _checked(record):
    if not isinstance(record, dict) or set(record) != {"selection", "saved"}:
        raise ValueError("Provide the current selection and the saved selections.")
    saved = record["saved"]
    if not isinstance(saved, list) or len(saved) > 100:
        raise ValueError("You can save up to 100 selections.")
    names = set()
    checked = []
    for item in saved:
        if not isinstance(item, dict) or set(item) != {"name", "ids"}:
            raise ValueError("Each saved selection needs a name and municipality codes.")
        name = item["name"].strip() if isinstance(item["name"], str) else ""
        if not 1 <= len(name) <= 60 or not name.isprintable():
            raise ValueError("Choose a selection name of 1 to 60 characters.")
        if name.casefold() in names:
            raise ValueError("A saved selection already uses that name.")
        names.add(name.casefold())
        checked.append({"name": name, "ids": _codes(item["ids"])})
    return {"selection": _codes(record["selection"]), "saved": checked}


def read_preview(root):
    record = read_record(root / STUDY_AREA)
    # An empty selection means the user explicitly cleared all municipalities.
    choices = {"selection": None, "saved": []} if record == {} else _checked(record)
    path = root / "andarax.sqlite"
    base = read_manifest(path) if path.is_file() else {}
    monthly = ready_series(root, "monthly", base)
    return {
        **choices,
        "boundaryKey": boundary_key(base["boundary"]) if base else None,
        "hasMonthly": bool(monthly and monthly["base"] == MONTHLY_LAYER and monthly["bounds"] == base["bounds"]),
    }


def store_preview(root, payload):
    choices = _checked(payload)
    path = root / STUDY_AREA
    with preparation_lock(path):
        write_record(path, choices)
    return choices
