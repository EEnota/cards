"""HTTP-сервер учебного приложения."""
import json
import logging
import os
import sqlite3
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

WEB = Path(__file__).with_name("web")
DB = Path(os.environ.get("CARDS_DB", "data/cards.sqlite"))
STATIC = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
          "/app.js": ("app.js", "text/javascript")}


@contextmanager
def database():
    connection = sqlite3.connect(DB)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def init():
    DB.parent.mkdir(parents=True, exist_ok=True)
    with database() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS cards (
            id INTEGER PRIMARY KEY,
            question TEXT NOT NULL COLLATE NOCASE UNIQUE,
            answer TEXT NOT NULL,
            learned INTEGER NOT NULL DEFAULT 0 CHECK (learned IN (0, 1))
        )""")


def validate(cards):
    if not isinstance(cards, list) or not 1 <= len(cards) <= 30:
        raise ValueError("Ожидается массив из 1–30 карточек.")
    cleaned = []
    for i, card in enumerate(cards, 1):
        if not isinstance(card, dict) or set(card) != {"question", "answer"}:
            raise ValueError(f"Карточка {i} должна содержать question и answer.")
        fields = []
        for field, limit in (("question", 200), ("answer", 800)):
            value = card[field]
            if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
                raise ValueError(f"Карточка {i}: поле {field} должно содержать 1–{limit} символов.")
            value = value.strip()
            value.encode("utf-8")
            fields.append(value)
        cleaned.append(tuple(fields))
    return cleaned


class Handler(BaseHTTPRequestHandler):
    def send_data(self, status, data, typ):
        self.send_response(status)
        self.send_header("Content-Type", typ + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def json(self, status, response):
        self.send_data(status, json.dumps(response, ensure_ascii=False).encode(), "application/json")

    def payload(self):
        if self.headers.get_content_type() != "application/json":
            raise ValueError("Ожидается application/json.")
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= 128_000:
            raise ValueError("Недопустимый размер запроса.")
        return json.loads(self.rfile.read(length))

    def do_GET(self):
        self.execute("GET")

    def do_POST(self):
        self.execute("POST")

    def do_PATCH(self):
        self.execute("PATCH")

    def do_DELETE(self):
        self.execute("DELETE")

    def execute(self, method):
        try:
            self.route(method, urlsplit(self.path).path)
        except (ValueError, RecursionError) as error:
            message = "Проверьте синтаксис JSON." if isinstance(
                error, (json.JSONDecodeError, UnicodeError, RecursionError)
            ) else str(error)
            self.json(400, {"error": message})
        except sqlite3.IntegrityError:
            self.json(409, {"error": "Такой вопрос уже есть. Пакет не сохранён."})
        except sqlite3.Error:
            logging.exception("Ошибка SQLite")
            self.json(503, {"error": "Хранилище недоступно. Повторите попытку."})

    def route(self, method, path):
        if method == "GET" and path in STATIC:
            name, typ = STATIC[path]
            self.send_data(200, (WEB / name).read_bytes(), typ)
            return
        if path == "/api/health" and method == "GET":
            with database() as db:
                db.execute("SELECT id FROM cards LIMIT 1").fetchone()
            self.json(200, {"status": "ok"})
            return
        if path == "/api/cards" and method == "GET":
            with database() as db:
                cards = [dict(row) for row in db.execute("SELECT * FROM cards ORDER BY id")]
            self.json(200, cards)
            return
        if path == "/api/cards" and method == "POST":
            cards = validate(self.payload())
            with database() as db:
                db.executemany("INSERT INTO cards(question, answer) VALUES (?, ?)", cards)
            self.json(201, {"added": len(cards)})
            return
        prefix = "/api/cards/"
        if path.startswith(prefix) and method in ("PATCH", "DELETE"):
            raw_id = path.removeprefix(prefix)
            if raw_id.isascii() and raw_id.isdecimal() and len(raw_id) <= 18:
                self.change_card(method, int(raw_id))
                return
        self.json(404, {"error": "Маршрут не найден."})

    def change_card(self, method, card_id):
        if method == "PATCH":
            payload = self.payload()
            if not isinstance(payload, dict) or type(payload.get("learned")) is not bool:
                raise ValueError("Поле learned должно иметь значение true или false.")
        with database() as db:
            if method == "PATCH":
                result = db.execute("UPDATE cards SET learned = ? WHERE id = ?",
                                    (payload["learned"], card_id))
            else:
                result = db.execute("DELETE FROM cards WHERE id = ?", (card_id,))
        if result.rowcount:
            self.json(200, {"id": card_id})
        else:
            self.json(404, {"error": "Карточка не найдена."})


if __name__ == "__main__":
    init()
    address = os.environ.get("CARDS_HOST", "127.0.0.1")
    port = int(os.environ.get("CARDS_PORT", "8000"))
    print(f"Карточки · http://{address}:{port}", flush=True)
    with ThreadingHTTPServer((address, port), Handler) as server:
        server.serve_forever()
