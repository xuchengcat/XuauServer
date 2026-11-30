"""Exercise online SQLite snapshot and archive restore without touching services."""
import os
from pathlib import Path
import sqlite3
import subprocess
import tarfile
import tempfile
import threading
import unittest


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.services = self.root / "services"
        self.database = self.services / "frigate/frigate.db"
        self.database.parent.mkdir(parents=True)
        script = Path(__file__).with_name("backup.sh").read_text()
        script = script.replace("/mnt/SDD128G", str(self.services))
        script = script.replace("mnt/SDD128G", str(self.services).lstrip("/"))
        self.library = self.root / "backup.sh"
        self.library.write_text(script)
        self.stage = self.root / "stage"
        self.stage.mkdir()

    def run_backup(self):
        return subprocess.run(
            ["bash", "-c", 'library=$1; stage=$2; services=$3; set --; '
             'source "$library"; STAGING_DIR=$stage; '
             'snapshot_frigate_database; create_archive "$services" services',
             "test", str(self.library), str(self.stage), str(self.services)],
            capture_output=True, text=True, timeout=30,
        )

    def test_live_wal_database_restores_without_sidecars_or_cache(self):
        with sqlite3.connect(self.database) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, body TEXT)")
            db.execute("INSERT INTO events(body) VALUES ('initial')")
            db.commit()
            os.chmod(self.database, 0o640)
            cache = self.services / "chrome/config/.cache"
            cache.mkdir(parents=True)
            (cache / "temporary").write_text("cache")
            stop = threading.Event()
            errors = []

            def writer():
                try:
                    with sqlite3.connect(self.database) as live:
                        while not stop.wait(0.005):
                            live.execute("INSERT INTO events(body) VALUES ('live')")
                            live.commit()
                except Exception as exc:
                    errors.append(exc)

            thread = threading.Thread(target=writer)
            thread.start()
            try:
                result = self.run_backup()
            finally:
                stop.set()
                thread.join()
            self.assertFalse(errors, errors)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            member = str(self.database).lstrip("/")
            with tarfile.open(self.stage / "services.tgz") as archive:
                names = archive.getnames()
                self.assertEqual(names.count(member), 1)
                self.assertFalse(any(n.endswith(("-wal", "-shm", "-journal")) for n in names))
                self.assertFalse(any("chrome/config/.cache" in n for n in names))
                self.assertEqual(archive.getmember(member).mode, 0o640)
                restored = self.root / "restored.db"
                restored.write_bytes(archive.extractfile(member).read())
            with sqlite3.connect(restored) as snapshot:
                self.assertEqual(snapshot.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
                self.assertGreaterEqual(snapshot.execute("SELECT count(*) FROM events").fetchone()[0], 1)

    def test_corrupt_database_fails_without_publishing_archive(self):
        self.database.write_text("not a SQLite database")
        result = self.run_backup()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.stage / "services.tgz").exists())

    def test_running_entrypoint_exits_without_reading_updated_tail(self):
        script = self.library.read_text()
        start = script.index("\nmain() {")
        entrypoint = script.index('\nif [[ "${BASH_SOURCE[0]}" == "$0" ]]', start)
        fake_main = '\nmain() { printf "READY\\n"; read -r resume; printf "DONE\\n"; }\n'
        self.library.write_text(script[:start] + fake_main + script[entrypoint:])
        process = subprocess.Popen(
            ["bash", str(self.library)], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            self.assertEqual(process.stdout.readline(), "READY\n")
            # An in-place update changes the file beyond Bash's parsed entrypoint.
            with self.library.open("a") as script_file:
                script_file.write('\nprintf "UNEXPECTED UPDATED TAIL\\n" >&2; exit 99\n')
            output, error = process.communicate("continue\n", timeout=5)
            self.assertEqual(process.returncode, 0, error)
            self.assertEqual(output, "DONE\n")
            self.assertNotIn("UNEXPECTED", error)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()

    def test_failure_after_publish_reports_postprocessing_not_lost_backup(self):
        result = subprocess.run(
            ["bash", "-c", 'library=$1; set --; source "$library"; '
             'BACKUP_STARTED=1; BACKUP_PUBLISHED=1; '
             'notify_bark() { printf "notification=%s\\n" "$1"; }; false',
             "test", str(self.library)], capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("备份已发布，但收尾失败", result.stderr)
        self.assertNotIn("临时目录保留", result.stderr)
        self.assertIn("notification=ServerBackupPostprocessFailed", result.stdout)


if __name__ == "__main__":
    unittest.main()
