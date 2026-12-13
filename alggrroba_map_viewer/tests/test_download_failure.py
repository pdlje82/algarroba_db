import unittest
from urllib.error import HTTPError, URLError

from download_failure import describe_download_failure


class DownloadFailureTests(unittest.TestCase):
    def test_denied_earthdata_has_a_safe_credential_hint(self):
        message = describe_download_failure(
            RuntimeError("HTTP response code: 403 https://example.com/image?sig=example-secret"),
            "NASA Earthdata",
            earthdata=True,
        )
        self.assertIn("Check that the token is current", message)
        self.assertNotIn("example-secret", message)
        self.assertNotIn("https:", message)

    def test_network_and_service_errors_have_distinct_actions(self):
        self.assertEqual(
            describe_download_failure(URLError("temporary failure in name resolution"), "the imagery provider"),
            "Could not connect to the imagery provider. Check your internet connection and retry.",
        )
        unavailable = HTTPError("https://example.com", 503, "Unavailable", None, None)
        self.assertIn("Retry when the service is available", describe_download_failure(unavailable, "NASA Earthdata"))
        bad_request = HTTPError("https://example.com", 400, "Bad request", None, None)
        self.assertIn("rejected the download", describe_download_failure(bad_request, "NASA Earthdata"))
        self.assertIsNone(describe_download_failure(RuntimeError("Disk space is low."), "NASA Earthdata"))
