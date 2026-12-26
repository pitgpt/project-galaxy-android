import unittest
from desktop.lila_windows.client import LilaApiError, LilaConnectionError
from desktop.lila_windows.recovery import reconnect_delay, retryable_connection_error


class RecoveryTests(unittest.TestCase):
    def test_backoff_is_capped(self):
        self.assertEqual([reconnect_delay(i) for i in range(8)], [1, 2, 4, 8, 15, 30, 30, 30])

    def test_only_transient_connection_failures_retry(self):
        self.assertTrue(retryable_connection_error(LilaConnectionError(None, "offline")))
        for status in (502, 503, 504):
            self.assertTrue(retryable_connection_error(LilaApiError(status, "temporary")))
        for status in (None, 401, 403, 409, 422):
            self.assertFalse(retryable_connection_error(LilaApiError(status, "invalid")))
        self.assertFalse(retryable_connection_error(ValueError("invalid")))
