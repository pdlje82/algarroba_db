"""Rebuild Sierra de Gádor planting records from reviewed public documents.

Only the two Plantabosques markers use planting pins. The other markers are
named landmarks. No point, forest parcel, fire extent or reported area can
supply an intervention perimeter. This catalogue is never fetched at runtime.
"""
import argparse
from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import unquote_plus, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, urlopen

from archive import data_directory

OUTPUT = Path(__file__).parent / "data/gador-projects.geojson"
JUNTA = "https://www.juntadeandalucia.es/"
GEA = "https://barjali-gea.blogspot.com/2023/"
IGN = "https://www.cartociudad.es/geocoder/api/geocoder/find?type="
SOURCES = {
    "alhama.pdf": "https://www.elecodealhama.es/docs/ecodealhama40.pdf",
    "castala.html": JUNTA + "boja/2000/75/48",
    "castala_point.json": IGN + "toponimo&id=BTN_61",
    "gad96.pdf": JUNTA + "medioambiente/web/Bloques_Tematicos/Publicaciones_Divulgacion_Y_Noticias/"
                         "Publicaciones_Periodicas/IMA/1997/ima97.pdf",
    "norte.html": JUNTA + "boja/1996/83/97",
    "zarba.html": "https://grupoecologistaandarax.blogspot.com/2019/01/proyecto-de-reforestacion-2018-19.html",
    "aljibe_point.json": IGN + "ngbe&id=ngbe_2421420",
    "milano.html": GEA + "02/reforestacion-en-sierra-de-gador-cerro.html",
    "gatuna.html": GEA + "02/reforestacion-en-sierra-de-gador-gatuna.html",
    "rescate.html": GEA + "08/riego-de-rescate-en-las-plantaciones.html",
}
# Pin the editions with the cited printed pages. HTML pages have dynamic
# navigation and timestamps, so check the reviewed passages instead.
CHECKS = {
    "alhama.pdf": "f7141f9c148e8e2694c11000f0202076c1b1ec741b1115e008a8d263642b19db",
    "gad96.pdf": "722b08906f762ad72ef6e96a7dcfcaad625a8a6e8cedfde60ea8531615bb4679",
    "castala.html": ("repoblada desde 1941 con pino carrasco",),
    "norte.html": ("EFA950002", "417 Has.", "10 de junio de 1996"),
    "zarba.html": ("29/12/2018", "2200 bellotas", "aljibe del Marqués"),
    "milano.html": ("11 de febrero de 2023", "Cerro Milano y Umbrión", "5 Ha"),
    "gatuna.html": ("28 de febrero de 2023", "AL-30002-AY", "5’7 Ha"),
    "rescate.html": ("Gatuna-El Chaparral y en Cerro Milano", "plantaciones que hemos realizado"),
}


def plain(html):
    return " ".join(unescape(re.sub("<[^>]+>", "", html)).split())


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def planting_pin(page, code, target):
    """Match the organiser's planting link, never a parking or assembly pin."""
    link = "https://goo.gl/maps/" + code
    anchor = re.search(r'<a\b[^>]*href="' + re.escape(link) + r'"[^>]*>(.*?)</a>', page, re.S)
    parts = urlsplit(target)
    match = re.fullmatch(r"/maps/search/([0-9.]+),\s*(-[0-9.]+)", unquote_plus(parts.path))
    if (parts.scheme != "https" or parts.hostname not in ("www.google.es", "www.google.com")
            or not anchor or "zona de plantación" not in plain(anchor[1]) or not match):
        raise ValueError(f"Check the planting site at {link}")
    return [float(match[2]), float(match[1])]


def fetch(name):
    if name in SOURCES:
        with urlopen(SOURCES[name], timeout=120) as response:
            data = response.read(25_000_001)
        if len(data) > 25_000_000:
            raise ValueError(f"Unexpected download size for {name}")
        return data
    # Read only the destination named by the planting group. No maps, photos
    # or other content from the map service are downloaded.
    try:
        with build_opener(NoRedirect).open("https://goo.gl/maps/" + Path(name).stem, timeout=15):
            pass
    except HTTPError as error:
        if error.code in (301, 302) and error.headers.get("Location"):
            return error.headers["Location"].encode()
        raise
    raise ValueError(f"No map reference for {name}")


def catalogue(folder, offline=False):
    pending = {}

    def read(name):
        path = folder / name
        if not path.exists():
            if offline:
                raise FileNotFoundError(path)
            pending[path] = fetch(name)
            return pending[path]
        return path.read_bytes()

    pages = {}
    for name, check in CHECKS.items():
        data = read(name)
        if name.endswith(".pdf"):
            valid = sha256(data).hexdigest() == check
        else:
            pages[name] = data.decode("utf8")
            content = plain(pages[name])
            valid = all(part in content for part in check)
        if not valid:
            raise ValueError(f"Recheck the source for {name} before publishing.")

    def landmark(name, address):
        place = json.loads(read(name))
        if (place["address"] != address or place["provinceCode"] != "04"
                or not SOURCES[name].endswith("&id=" + place["id"])):
            raise ValueError(f"Check the IGN record for {address}.")
        return [round(place["lng"], 6), round(place["lat"], 6)]

    def site(name, code):
        return planting_pin(pages[name], code, read(code + ".txt").decode())

    features = []

    def add(key, name, start, period, detail, source, url, coordinates=None, **extra):
        if coordinates and not (-3.1 < coordinates[0] < -2.4 and 36.7 < coordinates[1] < 37.1):
            raise ValueError(f"Unexpected location for {name}")
        properties = dict(id="gador-" + key, group="projects", name=name, start=start, period=period,
                          evidence="location" if coordinates else "record", detail=detail,
                          source=source, url=url, **extra)
        geometry = dict(type="Point", coordinates=coordinates) if coordinates else None
        features.append(dict(type="Feature", properties=properties, geometry=geometry))

    add("alhama", "Alhama pine planting", "1940-01-01", "1940–1945",
        "Alhama’s reported total includes Gatuna, Cerro de la Cruz and Moralillo. No individual stand outlines.",
        "El Eco de Alhama 40 · p. 66", SOURCES["alhama.pdf"] + "#page=66",
        areaHa=722, species="Aleppo pine", status="Municipal total")
    add("castala", "Castala · Berja", "1941-01-01", "1941",
        "The park declaration dates pine planting on most of the former nursery to 1941. The pin locates the park.",
        "Junta de Andalucía · 2000 park declaration", SOURCES["castala.html"],
        landmark("castala_point.json", "Parque Periurbano Castala"), species="Aleppo pine",
        secondarySource="IGN · CartoCiudad park location", secondaryUrl=SOURCES["castala_point.json"])
    add("range96", "Sierra de Gádor planting", "1996-01-01", "1996",
        "Reported total across the range. This may include the north slope contract. Do not add the two areas.",
        "Junta de Andalucía · 1997 environmental report, p. 117", SOURCES["gad96.pdf"] + "#page=117",
        areaHa=1369, status="Regional total")
    add("north96", "North slope contract", "1996-06-10", "10 June 1996 · award",
        "Contract EFA950002 specifies a target area. The award leaves the completed area and boundaries unverified.",
        "Junta de Andalucía · BOJA 83/1996", SOURCES["norte.html"], areaHa=417, status="Contract awarded")
    add("zarba", "La Zarba · Aljibe del Marqués", "2018-12-29", "Dec 2018 – Jan 2019",
        "Volunteers sowed about 2,200 acorns across both sites under pine cover. The pin marks the named cistern only.",
        "Grupo Ecologista Andarax · winter sowing report", SOURCES["zarba.html"],
        landmark("aljibe_point.json", "Aljibe del Marqués (Hidrónimo puntual)"),
        species="Holm oak and kermes oak", secondarySource="IGN · CartoCiudad cistern location",
        secondaryUrl=SOURCES["aljibe_point.json"])
    follow_up = dict(secondarySource="Plantabosques · 2023 follow-up", secondaryUrl=SOURCES["rescate.html"],
                     status="Planting reported")
    add("milano", "Cerro Milano–Umbrión", "2023-02-11", "11 Feb 2023 · planting day announced",
        "Organiser’s pin for the planting zone in Terque and Alhama. The area is approximate. Follow-up confirms planting.",
        "Plantabosques · Cerro Milano", SOURCES["milano.html"], site("milano.html", "6BCEJbazWfziMDuSA"),
        areaHa=5, species="Planned mix includes kermes oak, holm oak, carob and mastic", **follow_up)
    add("gatuna", "Gatuna–El Chaparral", "2023-02-25", "25 and 28 Feb 2023 · planting days announced",
        "Organiser’s 2023 planting pin in Alhama’s public forest AL-30002-AY. The area is approximate. Follow-up confirms planting.",
        "Plantabosques · Gatuna", SOURCES["gatuna.html"], site("gatuna.html", "YnYSDVr46v8RAZG27"),
        areaHa=5.7, species="Planned mix includes carob, holm oak, fig and Aleppo pine", **follow_up)
    # A provider error page or an unrecognised landmark must not poison the cache.
    if pending:
        folder.mkdir(parents=True, exist_ok=True)
        for path, data in pending.items():
            path.write_bytes(data)
    return dict(type="FeatureCollection", features=features,
                attribution="Plantabosques and Grupo Ecologista Andarax, El Eco de Alhama, Junta de Andalucía. "
                            "Park and cistern coordinates derived from CartoCiudad © IGN, CC BY 4.0.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, help="Override the local map archive directory.")
    parser.add_argument("--offline", action="store_true", help="Use cached sources only.")
    args = parser.parse_args()
    collection = catalogue((args.data_dir or data_directory()) / "sources/andarax/gador/projects", args.offline)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(collection, indent=2, ensure_ascii=False) + "\n", encoding="utf8", newline="\n")
