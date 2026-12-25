import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[2] / "lib/video_encoder/folder_rename.py"
SPEC = importlib.util.spec_from_file_location("folder_rename", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class FolderRenameTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "Série (III)"
        self.season = self.source / "Saison 05"
        self.season.mkdir(parents=True)
        self.project = self.season / "Épisode.json"
        self.video = self.project.with_suffix(".mkv")
        self.video.write_bytes(b"video")
        capture = self.season / "capture.m2t"
        capture.touch()
        self.document = {"format": "video_encoder.trim_project", "version": 2,
                         "sources": [{"path": str(capture)}],
                         "track_selection": {"scope": {"source_paths": [str(capture)]}}}
        self.project.write_bytes(MODULE.encode(self.document))
        self.receipt = Path(str(self.video) + MODULE.RECEIPT)
        self.receipt.write_bytes(MODULE.encode({
            "format": "video_encoder.completed_export", "version": 1, "project_path": str(self.project),
            "output_path": str(self.video), "project_sha256": MODULE.hashlib.sha256(self.project.read_bytes()).hexdigest(),
            "probe": {"format": {"filename": str(self.video)}}}))
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        with self.db:
            self.db.execute("CREATE TABLE jobs (id INTEGER, project_path TEXT, output_path TEXT, status TEXT)")
            self.db.execute("INSERT INTO jobs VALUES (1, ?, ?, 'done')", (str(self.project), str(self.video)))
        self.command = MODULE.FolderRename(self.source, "Série")

    def run_command(self, apply=False):
        with self.db:
            return self.command.run(self.db, apply=apply)

    def test_preview_and_rename_update_nested_paths_and_keep_video_identity(self):
        before = self.video.stat()
        preview = self.run_command()
        self.assertTrue(self.source.is_dir())
        self.assertFalse(self.command.target.exists())
        self.assertEqual((preview["projets"], preview["recus"], preview["taches"]), (1, 1, 1))
        self.run_command(apply=True)
        moved = self.command.target / self.season.name
        project = moved / self.project.name
        video = moved / self.video.name
        receipt = json.loads((moved / self.receipt.name).read_bytes())
        data = json.loads(project.read_bytes())
        self.assertEqual(data["sources"][0]["path"], str(moved / "capture.m2t"))
        self.assertEqual(data["track_selection"]["scope"]["source_paths"], [str(moved / "capture.m2t")])
        self.assertEqual(receipt["previous_output_path"], str(self.video))
        self.assertEqual(receipt["probe"]["format"]["filename"], str(video))
        self.assertEqual(receipt["project_sha256"], MODULE.hashlib.sha256(project.read_bytes()).hexdigest())
        self.assertEqual(video.stat().st_ino, before.st_ino)
        self.assertEqual(self.db.execute("SELECT project_path, output_path, status FROM jobs").fetchone(),
                         (str(project), str(video), "done"))

    def test_active_export_is_refused(self):
        with self.db:
            self.db.execute("UPDATE jobs SET status = 'running'")
        with self.assertRaisesRegex(ValueError, "Une tâche utilise"):
            self.run_command(apply=True)
        self.assertTrue(self.project.exists())

    def test_queue_failure_restores_folder_and_json(self):
        original = self.receipt.read_bytes()
        self.db.execute("CREATE TRIGGER refuse BEFORE UPDATE ON jobs "
                        "BEGIN SELECT RAISE(ABORT, 'refused'); END")
        with self.assertRaises(sqlite3.DatabaseError):
            self.run_command(apply=True)
        self.assertEqual(self.receipt.read_bytes(), original)
        self.assertEqual(json.loads(self.project.read_bytes()), self.document)
        self.assertFalse(self.command.target.exists())
