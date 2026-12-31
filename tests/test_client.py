import io
import unittest
import urllib.error
from unittest import mock

from lift_status.client import MAX_RETRY_AFTER_S, AuthError, MessagesClient, RateLimited, TransientError


def _http_error(code, body=b"{}", headers=None):
    return urllib.error.HTTPError(
        url="https://connect.irishrail.ie/realtime/messages",
        code=code,
        msg="error",
        hdrs=headers or {},
        fp=io.BytesIO(body),
    )


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200, headers=None):
        self._body = body
        self.status = status
        self.headers = headers or {}

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestMessagesClient(unittest.TestCase):
    def test_successful_fetch_returns_status_and_body(self):
        client = MessagesClient(sleep=lambda s: None)
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse(b"[]")):
            status, body = client.get_messages_raw()
        self.assertEqual(status, 200)
        self.assertEqual(body, "[]")

    def test_401_raises_auth_error_with_status(self):
        client = MessagesClient(sleep=lambda s: None)
        with mock.patch("urllib.request.urlopen", side_effect=_http_error(401)):
            with self.assertRaises(AuthError) as caught:
                client.get_messages_raw()
        self.assertEqual(caught.exception.status, 401)

    def test_403_raises_auth_error(self):
        client = MessagesClient(sleep=lambda s: None)
        with mock.patch("urllib.request.urlopen", side_effect=_http_error(403)):
            with self.assertRaises(AuthError) as caught:
                client.get_messages_raw()
        self.assertEqual(caught.exception.status, 403)

    def test_500_raises_transient_error_with_status(self):
        client = MessagesClient(retries=1, sleep=lambda s: None)
        with mock.patch("urllib.request.urlopen", side_effect=_http_error(500)):
            with self.assertRaises(TransientError) as caught:
                client.get_messages_raw()
        self.assertEqual(caught.exception.status, 500)

    def test_network_failure_raises_transient_error_with_no_status(self):
        client = MessagesClient(retries=1, sleep=lambda s: None)
        with mock.patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")):
            with self.assertRaises(TransientError) as caught:
                client.get_messages_raw()
        self.assertIsNone(caught.exception.status)

    def test_retries_transient_before_succeeding(self):
        client = MessagesClient(retries=3, sleep=lambda s: None)
        calls = {"n": 0}

        def flaky(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] < 3:
                raise _http_error(503)
            return FakeResponse(b'[{"head": "ok"}]')

        with mock.patch("urllib.request.urlopen", side_effect=flaky):
            status, body = client.get_messages_raw()
        self.assertEqual(status, 200)
        self.assertEqual(calls["n"], 3)

    def test_masked_key_hides_the_middle(self):
        client = MessagesClient(api_key="AbCdEfGhIjKlMnOpQrStUvWxYz0123456789wxyz")
        self.assertEqual(client.masked_key, "AbCdEf...wxyz")
        self.assertNotIn("GhIjKlMnOpQrStUvWxYz0123456789", client.masked_key)

    def test_unset_key_is_reported_as_unset(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(MessagesClient().api_key, "")
            self.assertEqual(MessagesClient().masked_key, "<unset>")

    def test_env_var_supplies_the_key(self):
        with mock.patch.dict("os.environ", {"LIFT_STATUS_API_KEY": "from-the-env-file"}):
            self.assertEqual(MessagesClient().api_key, "from-the-env-file")

    def test_gzip_response_is_decoded_regardless_of_accept_encoding(self):
        import gzip

        compressed = gzip.compress(b"[]")
        resp = FakeResponse(compressed, headers={"Content-Encoding": "gzip"})
        client = MessagesClient(sleep=lambda s: None)
        with mock.patch("urllib.request.urlopen", return_value=resp):
            status, body = client.get_messages_raw()
        self.assertEqual(body, "[]")

    def test_a_truncated_or_corrupt_gzip_body_is_a_transient_error(self):
        import gzip

        whole = gzip.compress(b"[]" * 1000)
        for broken in (whole[: len(whole) // 2], whole[:10] + b"x" * 20 + whole[30:]):
            resp = FakeResponse(broken, headers={"Content-Encoding": "gzip"})
            client = MessagesClient(retries=2, sleep=lambda s: None)
            with mock.patch("urllib.request.urlopen", return_value=resp) as urlopen:
                with self.assertRaises(TransientError):
                    client.get_messages_raw()
            self.assertEqual(urlopen.call_count, 2)


def _rate_limited(retry_after=None):
    return _http_error(429, headers={} if retry_after is None else {"Retry-After": retry_after})


class TestRateLimit(unittest.TestCase):
    def setUp(self):
        self.waits = []
        self.client = MessagesClient(retries=3, sleep=self.waits.append)

    def _get(self, *responses):
        with mock.patch("urllib.request.urlopen", side_effect=responses):
            return self.client.get_messages_raw()

    def test_a_429_is_tried_again_after_the_wait_the_server_asked_for(self):
        self.assertEqual(self._get(_rate_limited("7"), FakeResponse(b"[]")), (200, "[]"))
        self.assertEqual(self.waits, [7.0])

    def test_a_429_that_names_no_wait_backs_off_like_any_transient_failure(self):
        with self.assertRaises(RateLimited) as caught:
            self._get(_rate_limited(), _rate_limited(), _rate_limited())
        self.assertEqual(caught.exception.status, 429)
        first_wait, second_wait = self.waits
        self.assertTrue(1 <= first_wait < 2 and 2 <= second_wait < 3)

    def test_a_429_that_asks_for_longer_than_a_run_can_wait_fails_at_once(self):
        with self.assertRaises(TransientError):
            self._get(_rate_limited(str(int(MAX_RETRY_AFTER_S) + 1)))
        self.assertEqual(self.waits, [])

    def test_a_retry_after_that_is_not_whole_seconds_is_read_as_no_answer(self):
        for retry_after in ("Wed, 31 Dec 2026 09:00:00 GMT", "\u00b2"):
            with self.subTest(retry_after=retry_after), self.assertRaises(RateLimited) as caught:
                self._get(*[_rate_limited(retry_after) for _ in range(3)])
            self.assertIsNone(caught.exception.retry_after_s)


if __name__ == "__main__":
    unittest.main()
