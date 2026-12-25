"""Tests isolés, sans PostgreSQL ni vidéothèque réelle."""
import contextlib
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import maintenance_annexes as m


class MaintenanceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.enterContext(patch.object(m.audit, 'ROOT', root))
        self.video = root / "L'école.mkv"
        self.video.write_bytes(b'film')
        os.utime(self.video, (1800000000, 1800000000))
        (self.project, self.retired), (self.receipt, self.hidden) = m.locations(self.video)
        self.source = str(root / 'test.m2t')
        project = dict(format='video_encoder.trim_project', version=2, project_id='xyz',
                       sources=[dict(id='s', path=self.source)], vidb=dict(record_id=12),
                       timeline=[dict(type='segment', source_id='s')])
        self.project.write_text(json.dumps(project))
        sha = hashlib.sha256(self.project.read_bytes()).hexdigest()
        receipt = dict(output_path=str(self.video), project_path=str(self.project), project_sha256=sha,
                       vidb=dict(record_id=12), project_id='xyz', format='video_encoder.completed_export',
                       version=1, byte_size=4, modified_at='2027-01-15T08:00:00Z')
        self.receipt.write_text(json.dumps(receipt))
        self.receipt.chmod(0o644)
        self.copy = dict(id=10570, fiche=12, mkv=str(self.video),
                         preuve=dict(receipt, record_id=12, special=False), sources=['test.m2t'])
        self.db = sqlite3.connect(root / 'fixture.db')
        self.addCleanup(self.db.close)
        self.db.executescript('CREATE TABLE jobs(project_path,output_path,status);'
                              'CREATE TABLE quarantine_sources(original,projects,deleted_at);')
        self.db.execute('INSERT INTO jobs VALUES (?,?,?)', (str(self.project), str(self.video), 'done'))
        ref = dict(project=str(self.project), output=str(self.video), sha256=sha)
        self.db.execute('INSERT INTO quarantine_sources VALUES (?,?,?)',
                        (self.source, json.dumps([ref]), '2026-12-23T12:00:00Z'))
        self.db.commit()

    def execute(self, active=True):
        self.db.commit()
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
            m.run(self.db, [self.copy], active)
        return stream.getvalue()

    def row(self):
        return self.db.execute('SELECT retired_at, origin FROM annex_retirements').fetchone()

    def test_preview(self):
        self.db.execute('PRAGMA query_only=ON')
        self.assertIn('Projet et reçu à ranger', self.execute(False))
        self.assertTrue(self.project.exists())
        self.assertFalse(self.hidden.parent.exists())
        self.assertFalse(self.db.execute("SELECT 1 FROM sqlite_master WHERE name='annex_retirements'").fetchone())

    def test_move_idempotence_and_deadline(self):
        self.assertIn('Projet et reçu rangés', self.execute())
        first = self.row()
        self.assertEqual('retired', first[1])
        self.assertIn('délai en cours', self.execute())
        self.assertEqual(self.row(), first)
        start = datetime.fromisoformat(first[0])
        for delay, expected in [(timedelta(days=30, seconds=-1), 'en cours'), (timedelta(days=30), 'Échéance')]:
            result = m.process(self.db, self.copy, m.audit.references(self.db), True, True, start + delay)
            self.assertIn(expected, result)
        self.assertTrue(self.retired.exists() and self.hidden.exists())
        self.assertFalse(self.receipt.exists() or self.project.exists())
        self.assertEqual(self.video.read_bytes(), b'film')

    def test_first_observation_of_old_files(self):
        for src, dst in m.locations(self.video):
            dst.parent.mkdir()
            os.utime(src, (100, 100))
            src.rename(dst)
        start = datetime.now(timezone.utc)
        self.execute()
        date, origin = self.row()
        self.assertEqual(origin, 'observed')
        self.assertGreaterEqual(datetime.fromisoformat(date), start)

    def test_open_job_or_unpurged(self):
        self.db.execute("UPDATE jobs SET status='running'")
        self.assertIn('Référence ouverte', self.execute(False))
        self.db.execute("UPDATE jobs SET status='done'")
        self.db.execute('UPDATE quarantine_sources SET deleted_at=NULL')
        self.assertIn('Référence ouverte', self.execute())
        self.assertIsNone(self.row())
        self.assertTrue(self.project.exists())

    def test_rollback_when_second_move_fails(self):
        real = m.rename

        def fail(source, target):
            if source == self.receipt:
                raise PermissionError(13, 'Accès refusé')
            real(source, target)

        with patch.object(m, 'rename', fail):
            self.assertIn('Accès refusé', self.execute())
        self.assertTrue(self.project.exists() and self.receipt.exists())
        self.assertIsNone(self.row())

    def test_resume_partial_move(self):
        self.retired.parent.mkdir()
        self.project.rename(self.retired)
        self.assertIn('Reçu rangé', self.execute())
        self.assertEqual('observed', self.row()[1])

    def test_conflict(self):
        self.hidden.parent.mkdir()
        self.hidden.write_bytes(b'other')
        self.assertIn('en double', self.execute())
        self.assertEqual(self.hidden.read_bytes(), b'other')
        self.assertIsNone(self.row())

    def test_recheck_at_deadline(self):
        self.execute()
        self.db.execute("UPDATE annex_retirements SET retired_at='2001-01-01T00:00:00+00:00'")
        self.db.commit()
        self.assertIn('Échéance', self.execute(False))
        self.retired.write_bytes(b'changed')
        self.assertNotIn('Échéance', self.execute())
        self.assertTrue(self.retired.exists())

    def test_returned_capture(self):
        Path(self.source).write_bytes(b'other')
        self.assertIn('occupé', self.execute())
        self.assertIsNone(self.row())

    def test_two_copies_same_path(self):
        with contextlib.redirect_stdout(io.StringIO()):
            m.run(self.db, [self.copy, dict(self.copy, id=22)], True)
        self.assertTrue(self.project.exists())
        self.assertIsNone(self.row())

    def test_refuse_overwrite_even_after_precheck(self):
        with self.assertRaises(FileExistsError):
            m.rename(self.project, self.video)
        self.assertEqual(self.video.read_bytes(), b'film')

    def test_rejected_and_unchanged_files_do_not_reserve_writes(self):
        self.execute()
        calls = []
        self.db.set_trace_callback(calls.append)
        self.assertIn('délai en cours', self.execute())
        self.retired.write_bytes(b'changed')
        self.assertIn('Empreinte', self.execute())
        self.assertNotIn('BEGIN IMMEDIATE', calls)

    def test_concurrent_queue_write_defers_the_move(self):
        name = self.db.execute('PRAGMA database_list').fetchone()[2]
        other = sqlite3.connect(name, timeout=0)
        self.addCleanup(other.close)
        original = m.inspect

        def change_queue(copy, refs):
            result = original(copy, refs)
            with other:
                other.execute("UPDATE jobs SET status='running'")
            return result

        with patch.object(m, 'inspect', change_queue):
            self.assertIn('contrôle reporté', self.execute())
        self.assertTrue(self.project.exists() and self.receipt.exists())
        self.assertIsNone(self.row())

    def test_older_running_job_prevents_any_write(self):
        self.db.execute("INSERT INTO jobs VALUES ('old','old','running')")
        for i in range(10):
            self.db.execute("INSERT INTO jobs VALUES (?,?, 'queued')", (str(i), str(i)))
        self.db.commit()
        self.db.execute('PRAGMA query_only=ON')
        self.assertIn('tâche en cours', self.execute())
        self.assertFalse(self.db.execute("SELECT 1 FROM sqlite_master WHERE name='annex_retirements'").fetchone())

    def test_unrelated_waiting_job_does_not_block(self):
        self.db.execute("INSERT INTO jobs VALUES ('other','other','queued')")
        self.assertIn('Projet et reçu rangés', self.execute())

    def test_writer_gets_priority(self):
        name = self.db.execute('PRAGMA database_list').fetchone()[2]
        other = sqlite3.connect(name)
        self.addCleanup(other.close)
        other.execute('BEGIN IMMEDIATE')
        self.db.execute('PRAGMA busy_timeout=0')
        self.assertIn('SQLite occupée', self.execute())
        self.assertTrue(self.project.exists() and self.receipt.exists())

    def test_symbolic_folder(self):
        self.hidden.parent.symlink_to(self.video.parent)
        self.assertIn('symbolique', self.execute())
        self.assertIsNone(self.row())


if __name__ == '__main__':
    unittest.main()
