import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app


class FirstRunTest(unittest.TestCase):
    def test_starts_without_existing_state(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / "test.sqlite3"
            uploads = Path(directory) / "uploads"
            with patch.object(app, "DB_PATH", str(db)), patch.object(
                app, "UPLOAD_DIR", str(uploads)
            ), patch.dict(os.environ, {"FLASK_SECRET_KEY": ""}):
                first = app.create_app()
                self.assertTrue(uploads.is_dir())
                client = first.test_client()
                self.assertEqual(client.get("/", follow_redirects=True).status_code, 200)
                self.assertEqual(client.get("/register").status_code, 200)
                with sqlite3.connect(db) as connection:
                    for table in ("users", "messages", "tasks"):
                        count = connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                        self.assertEqual(count, 0)
                self.assertNotEqual(first.secret_key, app.create_app().secret_key)
