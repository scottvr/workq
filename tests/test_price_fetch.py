import http.client
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from workq import price_sources
from workq.price_sources import Unrecognized


class FetchTest(unittest.TestCase):
    """Reads from a local server, over HTTP in place of HTTPS."""

    def setUp(self):
        self.paths = paths = []
        test = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                paths.append(self.path)
                status, body = test.answer
                self.send_response(status)
                self.send_header("location", "/elsewhere")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.url = f"https://127.0.0.1:{server.server_port}/pricing.md"
        patch = mock.patch.object(http.client, "HTTPSConnection", http.client.HTTPConnection)
        patch.start()
        self.addCleanup(patch.stop)

    def test_it_returns_the_page(self):
        self.answer = 200, "5 €".encode()
        self.assertEqual(price_sources.fetch(self.url), "5 €")
        self.assertEqual(self.paths, ["/pricing.md"])

    def test_anything_but_a_whole_page_is_refused(self):
        with mock.patch.object(price_sources, "_MOST_BYTES", 10):
            for answer in ((404, b"none"), (302, b""), (500, b""), (200, b"x" * 11),
                           (200, b"\xff")):
                with self.subTest(answer):
                    self.answer = answer
                    with self.assertRaises(Unrecognized):
                        price_sources.fetch(self.url)
        self.assertEqual(set(self.paths), {"/pricing.md"})  # no redirect was followed


if __name__ == "__main__":
    unittest.main()
