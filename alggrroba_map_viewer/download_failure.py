"""Translate known network and provider errors into safe download status text."""

import re
from urllib.error import HTTPError, URLError


_HTTP_STATUS = re.compile(r"\bHTTP(?:[ /][\d.]+)?(?:\s+(?:error|response|status|code))*[ :=]+([45]\d\d)\b", re.I)
_NETWORK = re.compile(
    r"timed? out|timeout|could not (?:resolve|connect)|failed to connect|connection (?:reset|refused|aborted)"
    r"|network is unreachable|host is unreachable|name resolution|getaddrinfo"
    r"|incomplete (?:read|response)|certificate verify failed",
    re.I,
)


class DownloadFailed(RuntimeError):
    """A download failure with a message safe to display."""


class InvalidSourceFile(DownloadFailed):
    """The provider successfully served an object with the wrong contents."""


def describe_download_failure(error, provider, *, earthdata=False):
    """Use known failure types and return fixed text without URLs or credentials."""
    if isinstance(error, DownloadFailed):
        return str(error)
    text = str(error)
    if isinstance(error, HTTPError):
        code = error.code
    else:
        status = _HTTP_STATUS.search(text)
        code = int(status[1]) if status else None
    if code in (401, 403):
        if earthdata:
            return ("NASA Earthdata denied access. Check that the token is current and the account can access LP DAAC, "
                    "then retry the build.")
        return f"{provider} denied the download (HTTP {code}). Check your access and retry."
    if code == 404:
        return f"{provider} could not find a requested file (HTTP 404). Retry if the provider restores it."
    if code == 429:
        return f"{provider} limited download requests (HTTP 429). Wait a few minutes, then retry."
    if code is not None and 500 <= code < 600:
        return f"{provider} reported a server error (HTTP {code}). Retry when the service is available."
    if code not in (None, 408):
        return f"{provider} rejected the download (HTTP {code}). Retry the download."
    if code == 408 or isinstance(error, (URLError, TimeoutError, ConnectionError)) or _NETWORK.search(text):
        return f"Could not connect to {provider}. Check your internet connection and retry."
    return None
