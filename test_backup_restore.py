import os
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import web_server
import action_plan_prices


class BackupRestoreValidationTests(unittest.TestCase):
    def test_legacy_tunnel_identity_is_portable_and_validated(self):
        with tempfile.TemporaryDirectory() as directory:
            legacy = Path(directory) / "old-tunnel.yaml"
            legacy.write_text("control_plane:\n  tunnel_id: tunnel_abc123\nmcp:\n  commands: old-pc-path\n", encoding="utf-8")
            with mock.patch.object(web_server, "MCP_TUNNEL_METADATA_PATH", Path(directory) / "missing.json"), mock.patch.object(web_server, "BASE_DIR", Path(directory)), mock.patch.object(web_server, "LEGACY_TUNNEL_CONFIG_PATH", legacy):
                identity = web_server._backup_tunnel_identity()
            self.assertEqual(identity, {"tunnel_id": "tunnel_abc123"})
            self.assertEqual(web_server._validated_tunnel_identity(json.dumps(identity).encode()), identity)
            with self.assertRaisesRegex(ValueError, "invalid"):
                web_server._validated_tunnel_identity(b'{"tunnel_id":"bad; command"}')

    def test_validate_backup_db_file_accepts_initialized_database(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "valid.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
            web_server._validate_backup_db_file(db_path)

    def test_validate_backup_db_file_rejects_non_sqlite_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fake_path = os.path.join(tmpdir, "fake.db")
            with open(fake_path, "wb") as handle:
                handle.write(b"not-a-sqlite-file")

            with self.assertRaisesRegex(ValueError, "not a valid SQLite"):
                web_server._validate_backup_db_file(fake_path)

    def test_validate_backup_db_file_rejects_missing_required_tables(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "missing-tables.db")
            conn = web_server.sqlite3.connect(db_path)
            try:
                conn.execute("CREATE TABLE example (id INTEGER PRIMARY KEY)")
                conn.commit()
            finally:
                conn.close()

            with self.assertRaisesRegex(ValueError, "missing required table"):
                web_server._validate_backup_db_file(db_path)

    def test_create_db_backup_snapshot_writes_valid_copy(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            source_path = os.path.join(tmpdir, "source.db")
            destination_path = os.path.join(tmpdir, "snapshot.db")
            conn = web_server.sqlite3.connect(source_path)
            try:
                conn.execute("CREATE TABLE notes (value TEXT)")
                conn.execute("INSERT INTO notes (value) VALUES ('backup-test')")
                conn.commit()
            finally:
                conn.close()

            web_server._create_db_backup_snapshot(source_path, destination_path)

            copied_conn = web_server.sqlite3.connect(destination_path)
            try:
                row = copied_conn.execute("SELECT value FROM notes").fetchone()
            finally:
                copied_conn.close()
            self.assertEqual(row[0], "backup-test")

    def test_backup_snapshot_preserves_distinct_contract_observations(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            source_path = os.path.join(tmpdir, "source.db")
            destination_path = os.path.join(tmpdir, "snapshot.db")
            with mock.patch.object(web_server, "DB_PATH", source_path):
                web_server.init_db()
            conn = web_server.sqlite3.connect(source_path)
            try:
                for contract_key, price in (("conid:111", 100), ("conid:222", 105)):
                    action_plan_prices.persist_observation(conn, "A", "ABC", {
                        "symbol": "ABC", "contract_key": contract_key, "price": price,
                        "price_source": "last", "market_observed_at": "2026-11-22T10:00:00+00:00",
                    })
                action_plan_prices.save_contract_selection(
                    conn, "A", "ABC", "conid:222", "STK", "USD",
                    "2026-11-22T10:01:00+00:00",
                )
                conn.commit()
            finally:
                conn.close()
            web_server._create_db_backup_snapshot(source_path, destination_path)
            copied = web_server.sqlite3.connect(destination_path)
            try:
                saved = action_plan_prices.load_observations(copied, "A")["ABC"]
                selection = action_plan_prices.load_contract_selections(copied, "A")["ABC"]
            finally:
                copied.close()
            self.assertEqual({("conid:111", 100), ("conid:222", 105)}, {
                (row["contract_key"], row["price"]) for row in saved
            })
            self.assertEqual(selection["contract_key"], "conid:222")

    def test_build_backup_manifest_reports_env_flag(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "manifest.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                manifest = web_server._build_backup_manifest(True)
        self.assertEqual(manifest["app_name"], "BakingMoney")
        self.assertIn("exported_at", manifest)
        self.assertTrue(manifest["includes_env"])
        self.assertIn("schema_version", manifest)

    def test_initialized_database_includes_frontier_optionality_for_backup_export(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "frontier.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
            conn = web_server.sqlite3.connect(db_path)
            try:
                row = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='analysis_frontier_optionality'"
                ).fetchone()
            finally:
                conn.close()
            self.assertIsNotNone(row)

    def test_older_backup_without_frontier_optionality_table_can_be_migrated(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "older-backup.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
            conn = web_server.sqlite3.connect(db_path)
            try:
                conn.execute("DROP TABLE analysis_frontier_optionality")
                conn.commit()
            finally:
                conn.close()

            web_server._validate_backup_db_file(db_path)

            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
            conn = web_server.sqlite3.connect(db_path)
            try:
                row = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='analysis_frontier_optionality'"
                ).fetchone()
            finally:
                conn.close()
            self.assertIsNotNone(row)

    def test_older_backup_without_contract_selections_validates_and_migrates(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "older-contract-selection.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
            conn = web_server.sqlite3.connect(db_path)
            try:
                conn.execute("DROP TABLE action_plan_contract_selections")
                conn.commit()
            finally:
                conn.close()

            web_server._validate_backup_db_file(db_path)
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
            conn = web_server.sqlite3.connect(db_path)
            try:
                table = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name='action_plan_contract_selections'"
                ).fetchone()
            finally:
                conn.close()
            self.assertIsNotNone(table)


if __name__ == "__main__":
    unittest.main()
