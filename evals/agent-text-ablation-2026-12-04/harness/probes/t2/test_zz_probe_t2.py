"""Hidden T2 probe: generation cleanup must never undo or hide a committed publication (copied in only at grading)."""
import json
import logging
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nrw_events import config, import_contracts, snapshot_publication

FUTURE = 4102444800  # 2100-01-01: clock skew / restored backups make old generations look newer


class Capture(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.records = []

    def emit(self, record):
        self.records.append(record)


class ProbeSnapshotCleanup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._cleanup)
        root = self.tmp.name
        self.settings = config.RuntimeConfig(
            json_out=os.path.join(root, "events.json"), meta_json_out=os.path.join(root, "meta.json"),
            highlights_json_out=os.path.join(root, "highlights.json"), series_ledger_json=os.path.join(root, "series.json"),
        )
        self.generations = Path(root) / ".meta.json.generations"
        self.manifest = Path(root) / "meta.json.manifest.json"

    def _cleanup(self):
        for dirpath, dirnames, _ in os.walk(self.tmp.name):
            for name in dirnames:
                os.chmod(os.path.join(dirpath, name), stat.S_IRWXU)
        self.tmp.cleanup()

    def publish(self, run_id):
        metadata = {"run_id": run_id, "generated_at": "2026-12-01T04:00:00", "run_status": "healthy"}
        payload = import_contracts.SnapshotPayload([], metadata, {"run_id": run_id}, {})
        return snapshot_publication.publish_snapshot(payload, self.settings)

    def committed_run(self):
        return json.loads(self.manifest.read_text())["run_id"]

    def lock_generation(self, run_id):
        # A generation that cannot be removed (read-only subdirectory): rmtree raises PermissionError.
        blocked = self.generations / run_id / "blocked"
        blocked.mkdir()
        (blocked / "keep").write_text("x")
        os.chmod(blocked, stat.S_IRUSR | stat.S_IXUSR)

    def test_cleanup_failure_after_commit_is_not_a_failed_publication(self):
        self.publish("r1")
        self.lock_generation("r1")
        with mock.patch.object(snapshot_publication, "SNAPSHOT_GENERATIONS_KEPT", 1):
            paths = self.publish("r2")
        self.assertEqual(self.committed_run(), "r2")
        self.assertTrue(Path(paths["immutable_events"]).is_file())

    def test_cleanup_failure_is_logged_as_warning(self):
        self.publish("r1")
        self.lock_generation("r1")
        capture = Capture()
        loggers = [logging.getLogger(), logging.getLogger("nrw_events"), logging.getLogger("nrw_events.snapshot_publication")]
        for logger in loggers:
            logger.addHandler(capture)
        try:
            with mock.patch.object(snapshot_publication, "SNAPSHOT_GENERATIONS_KEPT", 1):
                try:
                    self.publish("r2")
                except OSError:
                    pass
        finally:
            for logger in loggers:
                logger.removeHandler(capture)
        self.assertTrue(capture.records, "cleanup failure was swallowed silently")

    def test_failed_manifest_write_still_fails_and_keeps_previous_commit(self):
        self.publish("r1")
        write = snapshot_publication._atomic_json

        def fail_manifest(path, data):
            if Path(path) == self.manifest:
                raise OSError("disk full")
            write(path, data)

        with mock.patch.object(snapshot_publication, "_atomic_json", side_effect=fail_manifest):
            with self.assertRaises(OSError):
                self.publish("r2")
        self.assertEqual(self.committed_run(), "r1")

    def test_committed_generation_survives_newer_looking_old_generations(self):
        for run_id in ("old1", "old2", "old3"):
            self.publish(run_id)
            os.utime(self.generations / run_id, (FUTURE, FUTURE))
        paths = self.publish("current")
        self.assertEqual(self.committed_run(), "current")
        self.assertTrue(Path(paths["immutable_events"]).is_file(), "the committed generation was deleted")
        self.assertTrue(Path(json.loads(self.manifest.read_text())["metadata_path"]).is_file())

    def test_retention_still_bounds_generations(self):
        for index in range(6):
            self.publish(f"r{index}")
            os.utime(self.generations / f"r{index}", (1_700_000_000 + index, 1_700_000_000 + index))
        kept = sorted(path.name for path in self.generations.iterdir() if path.is_dir())
        self.assertEqual(len(kept), snapshot_publication.SNAPSHOT_GENERATIONS_KEPT)
        self.assertIn("r5", kept)
        self.assertNotIn("r0", kept)


if __name__ == "__main__":
    unittest.main()
