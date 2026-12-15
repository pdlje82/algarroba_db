"""Rainfall periods and validation, without GIS imports in the HTTP process."""
from calendar import monthrange
from datetime import date

ANNUAL = tuple(range(1, 13))
PRESETS = {
    "annual": ("Annual rainfall", ANNUAL),
    "hydro": ("Hydrological year", (10, 11, 12, *range(1, 10))),
    "winter": ("Winter rainfall", (12, 1, 2)),
    "spring": ("Spring rainfall", (3, 4, 5)),
    "summer": ("Summer rainfall", (6, 7, 8)),
    "autumn": ("Autumn rainfall", (9, 10, 11)),
}
MIN_TREND = 10
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def validate_months(months):
    """Months follow one annual cycle. A period belongs to its final month’s year."""
    if (not isinstance(months, list) or not 1 <= len(months) <= 12
            or any(type(m) is not int or not 1 <= m <= 12 for m in months)):
        raise ValueError("Choose one or more calendar months.")
    offsets = [(m - months[0]) % 12 for m in months]
    if offsets != sorted(set(offsets)):
        raise ValueError("Choose distinct months in chronological order within one year.")
    return months


def validate_rain(value):
    if not isinstance(value, dict) or set(value) - {"months", "periodA", "periodB", "trend"}:
        raise ValueError("Choose rainfall months and two comparison periods.")
    months = validate_months(value.get("months"))

    def years(name):
        pair = value.get(name)
        if (not isinstance(pair, list) or len(pair) != 2
                or any(type(n) is not int for n in pair) or not 1961 <= pair[0] <= pair[1] <= 2199):
            raise ValueError("Choose the first and last year of each rainfall period.")
        return list(pair)

    a, b = years("periodA"), years("periodB")
    if a[1] >= b[0]:
        raise ValueError("The earlier rainfall period must end before the later period starts.")
    result = {"months": list(months), "periodA": a, "periodB": b}
    if "trend" in value:
        trend = years("trend")
        if trend[1] - trend[0] + 1 < MIN_TREND:
            raise ValueError(f"Choose at least {MIN_TREND} years to estimate a trend.")
        result["trend"] = trend
    return result


def complete_periods(available, months):
    """Return only periods with every selected calendar month in the source."""
    days = set(available)
    periods = {}
    for year in sorted(d.year for d in days if d.month == months[-1]):
        dates = [date(year - int(m > months[-1]), m, 1) for m in months]
        if all(d in days for d in dates):
            periods[year] = dates
    return periods


def end_of_month(day):
    return day.replace(day=monthrange(day.year, day.month)[1])


def month_label(months):
    names = [MONTHS[m - 1] for m in months]
    if len(months) >= 3 and all(a % 12 + 1 == b for a, b in zip(months, months[1:])):
        return names[0] + "–" + names[-1]
    return ", ".join(names)


def defaults(years):
    ordered = sorted(years)
    if len(ordered) < MIN_TREND:
        raise ValueError(f"At least {MIN_TREND} complete years of rainfall are required.")
    if set(range(1961, 2021)).issubset(ordered):
        return {"months": list(ANNUAL), "periodA": [1961, 1990], "periodB": [1991, 2020]}
    middle = len(ordered) // 2
    return {"months": list(ANNUAL), "periodA": [ordered[0], ordered[middle - 1]],
            "periodB": [ordered[middle], ordered[-1]]}


def year_range(available, pair):
    selected = list(range(pair[0], pair[1] + 1))
    missing = [y for y in selected if y not in available]
    if missing:
        raise ValueError(f"No complete rainfall period ending in {missing[0]}. Change the years or months.")
    return selected
