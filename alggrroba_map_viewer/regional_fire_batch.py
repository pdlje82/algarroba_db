"""Resume observed fire pairs by perimeter, independent of monthly NDVI reconstruction."""

from collections import namedtuple
from datetime import date
from functools import lru_cache
from http.client import HTTPException
from time import monotonic

from archive import preparation_lock, read_manifest
from download_failure import describe_download_failure
from regional_fire_data import EVENTS, REGIONAL_FIRES, _catalog, event_key
from wildfire_data import COMPARISONS

JOB = "fireComparisons"
_WORKING = 2_000_000_000
_Event = namedtuple("_Event", "id name start")


@lru_cache(maxsize=256)
def _published(path, stamp):
    comparisons = read_manifest(path).get("comparisons", {})
    return {key: (item.get("eventRevision"), item.get("checkedYear"))
            for key, item in comparisons.items() if item.get("complete") and item.get("options")}


def _records(path):
    try:
        info = path.stat()
        return _published(path, (info.st_mtime_ns, info.st_size))
    except FileNotFoundError:
        return {}


def inventory(root):
    original = _records(root / COMPARISONS)
    year = date.today().year
    pending = []
    reused = ready = 0
    for event in _catalog(root).get("features", []):
        props = event["properties"]
        if event["geometry"]["type"] not in ("Polygon", "MultiPolygon") or not props.get("start"):
            continue
        key = event["id"]
        revision = props["eventRevision"]
        # A partial original perimeter and a full regional perimeter may
        # share a fire ID. Only the exact footprint and date can be reused.
        if original.get(key, (None,))[0] == revision:
            reused += 1
            ready += 1
        elif _records(root / EVENTS / event_key(key) / "pair.sqlite").get(key) == (revision, year):
            ready += 1
        else:
            pending.append(_Event(key, props["name"], props["start"]))
    return dict(total=ready + len(pending), ready=ready, remaining=len(pending), reused=reused), pending


def preview(root):
    from regional_jobs import space
    counts, pending = inventory(root)
    # Allow for local Landsat catalogue extracts, cropped scene bands,
    # before/after/change rasters and several follow-up dates per perimeter.
    retained = len(pending) * 90_000_000
    budget = space(root, retained + _WORKING)
    plan = dict(steps=[
        f'{counts["total"]} dated perimeters across all approved municipalities. '
        f'{counts["ready"]} matching comparisons available.',
        f'Check {len(pending)} remaining fires. Reuse matching saved images and request missing Landsat crops.',
        "Compare clear observations within 45 days of each fire. Check one, three and five years later where possible."],
        fireBatch=counts, downloadBytes=len(pending) * 250_000_000, workingBytes=_WORKING,
        retainedBytes=retained, usedBytes=budget["used"], limitBytes=budget["limit"])
    if not counts["total"]:
        plan["blocked"] = "Prepare the regional wildfire catalogue first."
    elif not pending:
        plan["blocked"] = "All dated perimeters already have matching comparisons."
    elif budget["blocked"]:
        plan["blocked"] = budget["blocked"]
    return plan


def _issue(error):
    # Provider exceptions may contain a signed URL. Keep only known messages.
    if isinstance(error, ValueError):
        if str(error).startswith("No matching clear observations"):
            return "No suitable clear image pair within 45 days."
        if str(error).startswith("This perimeter contains no 30 m"):
            return "No 30 m pixel centres inside the perimeter."
    return describe_download_failure(error, "Landsat") or "Image preparation failed. Retry this batch."


def run(root, progress):
    from regional_fire_comparison import build
    from regional_jobs import space
    import provider_status as providers

    with preparation_lock(root / REGIONAL_FIRES), providers.tracking():
        counts, pending = inventory(root)
        ready, total = counts["ready"], counts["total"]
        issues = []
        last_check = None

        def check_space():
            nonlocal last_check
            if last_check is None or monotonic() - last_check > 30:
                budget = space(root, _WORKING)
                if budget["blocked"]:
                    raise StorageLimit(budget["blocked"])
                last_check = monotonic()

        for index, event in enumerate(pending, start=ready):
            def report(**fields):
                check_space()
                detail = fields.get("detail", "")
                progress(stage=fields["stage"], done=index, total=total,
                         detail=f"{event.start} · {event.name}" + (f" · {detail}" if detail else ""),
                         fireIssues=issues)

            report(stage="Preparing regional fire comparison")
            try:
                build(root, event.id, report)
            except StorageLimit:
                raise
            except (OSError, RuntimeError, HTTPException, ValueError) as error:
                providers.check_storage(error)
                issues.append(dict(id=event.id, name=f"{event.start} · {event.name}", detail=_issue(error)))
        current, _ = inventory(root)
        ready = current["ready"]
        return dict(state="partial" if ready < total else "complete", jobs=[JOB],
                    stage="Fire comparisons ready" if ready == total else "Some fire comparisons remain unavailable",
                    detail=f"{ready} of {total} perimeters have observed comparisons. Load results and choose Browse fires.",
                    done=total, total=total, fireIssues=issues)


class StorageLimit(ValueError):
    """Local capacity must stop the batch instead of counting as a failed scene."""
