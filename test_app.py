import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import app


class AppTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        original = app.DB
        self.addCleanup(setattr, app, "DB", original)
        app.DB = Path(directory.name) / "cards.sqlite"
        server, thread = self.start_server()
        self.addCleanup(self.stop_server, server, thread)

    def start_server(self):
        app.init()
        server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        self.base = f"http://127.0.0.1:{server.server_port}"
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        return server, thread

    def stop_server(self, server, thread):
        server.shutdown()
        thread.join()
        server.server_close()

    def call(self, suffix="", method="GET", data=None):
        body = data if isinstance(data, bytes) else json.dumps(data).encode() if data is not None else None
        req = Request(self.base + "/api/cards" + suffix, body,
                      {"Content-Type": "application/json"}, method=method)
        try:
            response = urlopen(req, timeout=3)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def add(self, *questions):
        return self.call(method="POST", data=[{"question": q, "answer": "Ответ"} for q in questions])

    def test_health_and_interface(self):
        for path, snippet in (("/api/health", '"ok"'), ("/", "Повторение конспектов")):
            with urlopen(self.base + path, timeout=3) as response:
                self.assertIn(snippet, response.read().decode())

    def test_add_and_read(self):
        self.assertEqual(self.add(" Вопрос "), (201, {"added": 1}))
        self.assertEqual(self.call()[1][0]["question"], "Вопрос")

    def test_invalid_json_and_fields(self):
        for data in (b"[", [], [{"question": "  ", "answer": "Ответ"}],
                     [{"question": "Вопрос", "answer": "а" * 801}], [{}]):
            with self.subTest(data=data):
                self.assertEqual(self.call(method="POST", data=data)[0], 400)
        self.assertEqual(self.call()[1], [])

    def test_duplicate_rolls_back_whole_batch(self):
        self.add("Existing")
        self.assertEqual(self.add("New", "existing")[0], 409)
        self.assertEqual([card["question"] for card in self.call()[1]], ["Existing"])

    def test_progress_persists_on_second_start(self):
        self.add("Вопрос")
        self.assertEqual(self.call("/1", "PATCH", {"learned": True})[0], 200)
        server, thread = self.start_server()
        self.addCleanup(self.stop_server, server, thread)
        self.assertEqual(self.call()[1][0]["learned"], 1)

    def test_restore_delete_missing(self):
        self.add("Вопрос")
        self.call("/1", "PATCH", {"learned": True})
        self.assertEqual(self.call("/1", "PATCH", {"learned": False})[0], 200)
        self.assertEqual(self.call()[1][0]["learned"], 0)
        self.assertEqual(self.call("/1", "DELETE")[0], 200)
        self.assertEqual(self.call("/1", "DELETE")[0], 404)

    def test_reject_non_boolean(self):
        self.add("Вопрос")
        self.assertEqual(self.call("/1", "PATCH", {"learned": 1})[0], 400)
        self.assertEqual(self.call()[1][0]["learned"], 0)


if __name__ == "__main__":
    unittest.main()
