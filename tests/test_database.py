"""Resource ownership applies to importers and maintenance commands as well as the app."""
import ast
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def unmanaged_opens(code):
    tree = ast.parse(code)
    modules = {"sqlite3"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.asname or alias.name for alias in node.names
                           if alias.name in {"sqlite3", "sqlite3.dbapi2", "_sqlite3"})
        elif isinstance(node, ast.ImportFrom) and node.module in {"sqlite3", "sqlite3.dbapi2", "_sqlite3"}:
            for alias in node.names:
                if alias.name in {"connect", "Connection", "*"}:
                    yield node.lineno
                elif alias.name == "dbapi2":
                    modules.add(alias.asname or alias.name)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in {"connect", "Connection"}:
            base = node.value
            if isinstance(base, ast.Attribute) and base.attr == "dbapi2":
                base = base.value
            if isinstance(base, ast.Name) and base.id in modules:
                yield node.lineno


class DatabaseOwnership(unittest.TestCase):
    def test_only_database_module_opens_sqlite(self):
        paths = [ROOT / "server.py"]
        for name in ("macro", "scripts"):
            paths.extend(sorted((ROOT / name).rglob("*.py")))
        offenders = [f"{p.relative_to(ROOT)}:{line}" for p in paths
                     if p != ROOT / "macro/database.py" and p.is_file()
                     for line in sorted(set(unmanaged_opens(p.read_text(encoding="utf-8"))))]
        self.assertFalse(offenders, "SQLite 连接离开 with 后仍可能占用文件。请用 macro.database.transaction、"
                         "connection 或 backup，检查 " + ", ".join(offenders))

    def test_backup_closes_both_handles_and_handles_uri_characters(self):
        from scripts.backfill_data import backup_database
        from macro.store import Store
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "测试 #1 %"
            store = Store(root)
            store.put("marker", 17)
            opened = []
            connect = sqlite3.connect

            def observe(*args, **kwargs):
                opened.append(connect(*args, **kwargs))
                return opened[-1]

            with patch.object(sqlite3, "connect", side_effect=observe):
                saved = backup_database(root, "test")
            try:
                self.assertTrue(opened)
                for db in opened:
                    with self.assertRaises(sqlite3.ProgrammingError):
                        db.execute("SELECT 1")
            finally:
                for db in opened:
                    db.close()
            from macro.database import connection
            with connection(saved, mode="ro") as db:
                self.assertEqual(db.execute("SELECT value FROM kv WHERE key='marker'").fetchone()[0], "17")
                with self.assertRaises(sqlite3.OperationalError):
                    db.execute("DELETE FROM kv")
