"""MSRC rate limits: Retry-After is read (seconds or an HTTP date), a short wait is waited out once, a long one or a
second limit raises RateLimited (bounded), other errors carry a readable message without library text."""
import unittest
from datetime import datetime, timezone
from unittest import mock

import httpx

import msrc


def client(responses):
    """An httpx client answering with `responses` in order; the requests it got in `client.seen`."""
    seen = []

    def handler(request):
        seen.append(request.url.path)
        status, headers = responses[len(seen) - 1]
        return httpx.Response(status, headers=headers, content=b'{"value": []}', request=request)
    c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    c.seen = seen
    return c


class RetryAfter(unittest.TestCase):
    def test_seconds_and_dates(self):
        now = datetime(2026, 12, 10, 22, 30, tzinfo=timezone.utc)
        self.assertEqual(msrc.retry_after_seconds("120", now), 120.0)
        self.assertEqual(msrc.retry_after_seconds("Thu, 10 Dec 2026 22:35:00 GMT", now), 300.0)
        self.assertEqual(msrc.retry_after_seconds("Thu, 10 Dec 2026 22:00:00 GMT", now), 0.0)  # past: now
        for value in (None, "", "soon", "-5"):
            self.assertIsNone(msrc.retry_after_seconds(value, now), value)

    def test_rate_limited_is_bounded(self):
        self.assertEqual(msrc.RateLimited(429, 1).seconds, msrc.RATE_LIMIT_MIN_SECONDS)
        self.assertEqual(msrc.RateLimited(429, 10 ** 9).seconds, msrc.RATE_LIMIT_MAX_SECONDS)
        self.assertEqual(str(msrc.RateLimited(429, 600)), "Microsoft's Security Update Guide is limiting requests (HTTP 429)")


class Get(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sleep = mock.patch.object(msrc.asyncio, "sleep", mock.AsyncMock())
        self.slept = self.sleep.start()

    async def asyncTearDown(self):
        self.sleep.stop()

    async def test_a_short_limit_is_waited_out_once(self):
        c = client([(429, {"Retry-After": "5"}), (200, {})])
        self.assertEqual(await msrc._get(c, f"{msrc.MSRC_API_BASE}/updates"), b'{"value": []}')
        self.assertEqual(len(c.seen), 2)
        self.slept.assert_awaited_once_with(5.0)

    async def test_a_second_limit_raises(self):
        c = client([(429, {"Retry-After": "5"}), (429, {"Retry-After": "5"})])
        with self.assertRaises(msrc.RateLimited) as caught:
            await msrc._get(c, f"{msrc.MSRC_API_BASE}/updates")
        self.assertEqual(caught.exception.seconds, msrc.RATE_LIMIT_MIN_SECONDS)
        self.assertEqual(len(c.seen), 2)

    async def test_a_long_limit_raises_at_once(self):
        c = client([(429, {"Retry-After": "3600"})])
        with self.assertRaises(msrc.RateLimited) as caught:
            await msrc._get(c, f"{msrc.MSRC_API_BASE}/updates")
        self.assertEqual((caught.exception.seconds, len(c.seen)), (3600, 1))
        self.slept.assert_not_awaited()

    async def test_a_limit_without_retry_after_uses_the_default(self):
        c = client([(429, {})])
        with self.assertRaises(msrc.RateLimited) as caught:
            await msrc._get(c, f"{msrc.MSRC_API_BASE}/updates")
        self.assertEqual(caught.exception.seconds, msrc.RATE_LIMIT_DEFAULT_SECONDS)

    async def test_other_errors_are_readable(self):
        c = client([(500, {})])
        with self.assertRaises(msrc.MsrcError) as caught:
            await msrc._get(c, f"{msrc.MSRC_API_BASE}/updates")
        self.assertNotIsInstance(caught.exception, msrc.RateLimited)
        self.assertEqual(str(caught.exception), "Microsoft's Security Update Guide answered HTTP 500 Internal Server Error")
        self.assertNotIn("mozilla", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
