"""Read the local Earthdata Login token for map preparation."""

import os
import re

from archive import profile_directory


TOKEN_FILE = "earthdata-token.txt"
TOKEN_REQUIRED = "NASA Earthdata requires an Earthdata Login token in the local earthdata-token.txt file for HLS before 2020."
_BEARER = re.compile(r"[A-Za-z0-9._~+/-]+=*")


def earthdata_token():
    """Prefer the profile file and accept the environment variable as a fallback."""
    try:
        saved = profile_directory().with_name(TOKEN_FILE).read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError):
        saved = ""
    if _BEARER.fullmatch(saved):
        return saved
    configured = os.environ.get("EARTHDATA_TOKEN", "").strip()
    return configured if _BEARER.fullmatch(configured) else ""
