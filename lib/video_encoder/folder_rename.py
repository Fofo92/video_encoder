"""Rename a directory and update the projects, export receipts and queue it contains."""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile

RECEIPT = ".video_encoder-export.json"
FORMATS = {"video_encoder.trim_project", "video_encoder.dvd_project", "video_encoder.copy_version"}


def encode(document):
    return (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode()


def rename_exclusively(source, target):
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renameat2(-100, os.fsencode(source), -100, os.fsencode(target), 1):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(target))


def write_atomic(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            os.fchmod(stream.fileno(), path.stat().st_mode & 0o777)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


class FolderRename:
    def __init__(self, source, name):
        original = Path(source).absolute()
        if original.is_symlink():
            raise ValueError("Le dossier source est un lien symbolique.")
        self.source = original.resolve(strict=True)
        if not self.source.is_dir() or self.source == self.source.parent:
            raise ValueError("Choisis un dossier à renommer.")
        if (not name or name != name.strip() or name in {".", ".."}
                or "/" in name or "\\" in name or any(ord(c) < 32 for c in name)):
            raise ValueError("Choisis un nouveau nom de dossier simple.")
        self.target = self.source.with_name(name)
        if os.path.lexists(self.target):
            raise ValueError(f"La destination existe déjà : {self.target}")

    def mapped(self, value):
        if not isinstance(value, str):
            return value
        path = Path(os.path.abspath(value))
        if path.is_relative_to(self.source):
            return str(self.target / path.relative_to(self.source))
        return value

    def update_key(self, data, key):
        if key in data:
            data[key] = self.mapped(data[key])

    def update_project(self, data):
        if data.get("version") == 1:
            for segment in data.get("timeline", []):
                self.update_key(segment, "source")
        else:
            for source in data.get("sources", []):
                self.update_key(source, "path")
        self.update_key(data.get("version_change") or {}, "source_path")
        selection = data.get("track_selection") or {}
        condition = data.get("copy_condition") or {}
        for owner, key in [(selection.get("scope") or {}, "source_paths"), (condition, "source_paths"),
                           (condition, "affected_source_paths")]:
            if key in owner:
                mapped = [self.mapped(path) for path in owner[key]]
                if mapped != owner[key]:
                    owner[key] = sorted(mapped)

    def update_receipt(self, path, data, projects):
        project = Path(data["project_path"])
        video = Path(data["output_path"])
        if (data.get("version") != 1 or project not in projects or not video.is_file() or video.is_symlink()
                or Path(str(video) + RECEIPT) != path or "copy_version_replacement" in data):
            raise ValueError(f"Reçu à examiner avant de renommer le dossier : {path}")
        old, new = projects[project]
        if hashlib.sha256(old).hexdigest() == data.get("project_sha256"):
            data["project_sha256"] = hashlib.sha256(new).hexdigest()
        data["previous_output_path"] = data["output_path"]
        for key in ("project_path", "output_path"):
            self.update_key(data, key)
        self.update_key(data.get("probe", {}).get("format") or {}, "filename")
        self.update_key(data.get("version_change") or {}, "source_path")

    def files(self):
        projects, receipts = {}, {}
        for root, dirs, names in os.walk(self.source):
            if ".video_encoder_trash" in dirs and any((Path(root) / ".video_encoder_trash").iterdir()):
                raise ValueError(f"Une corbeille de projets existe sous {root}.")
            if any(name.startswith("video_encoder_") and name.endswith("_workspace") for name in dirs):
                raise ValueError(f"Un dossier de travail subsiste sous {root}.")
            for name in sorted(names):
                path = Path(root) / name
                if path.suffix != ".json" or path.is_symlink() or not path.is_file():
                    continue
                old = path.read_bytes()
                try:
                    data = json.loads(old)
                except ValueError:
                    if name.endswith(RECEIPT):
                        raise ValueError(f"Reçu illisible : {path}") from None
                    continue
                if not isinstance(data, dict):
                    continue
                if name.endswith(RECEIPT):
                    if data.get("format") != "video_encoder.completed_export":
                        raise ValueError(f"Format de reçu inconnu : {path}")
                    receipts[path] = old, data
                elif data.get("format") in FORMATS:
                    self.update_project(data)
                    projects[path] = old, encode(data) if data != json.loads(old) else old
        edits = dict(projects)
        for path, (old, data) in receipts.items():
            self.update_receipt(path, data, projects)
            edits[path] = old, encode(data)
        return edits, len(projects), len(receipts)

    def queue_updates(self, db):
        updates = []
        for job, project, output, status in db.execute("SELECT id, project_path, output_path, status FROM jobs"):
            new_project, new_output = self.mapped(project), self.mapped(output)
            if new_project != project or new_output != output:
                if status == "running":
                    raise ValueError(f"Une tâche utilise le dossier : {job}")
                if new_project != project and new_output == output and output and os.path.lexists(output + RECEIPT):
                    raise ValueError(f"Un reçu associé se trouve hors du dossier : {output}")
                updates.append((new_project, new_output, job))
            if new_project == project and project and Path(project).is_file():
                data = json.loads(Path(project).read_bytes())
                if isinstance(data, dict) and data.get("format") in FORMATS:
                    before = encode(data)
                    self.update_project(data)
                    if before != encode(data):
                        raise ValueError(f"Un projet de la file situé hors du dossier y fait référence : {project}")
            if any(self.points_into_target(path) for path in (project, output)):
                raise ValueError(f"Une tâche référence déjà la destination : {job}")
        return updates

    def points_into_target(self, value):
        return isinstance(value, str) and Path(os.path.abspath(value)).is_relative_to(self.target)

    def run(self, db, apply=False):
        db.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
        edits, projects, receipts = self.files()
        tasks = self.queue_updates(db)
        plan = {"source": str(self.source), "destination": str(self.target),
                "projets": projects, "recus": receipts, "taches": len(tasks),
                "fichiers_a_actualiser": [str(path) for path, (old, new) in edits.items() if old != new]}
        if not apply:
            db.rollback()
            return plan
        self.apply(db, edits, tasks)
        return plan

    def apply(self, db, edits, tasks):
        done = []
        rename_exclusively(self.source, self.target)
        try:
            for path, (old, new) in edits.items():
                moved = Path(self.mapped(str(path)))
                if moved.read_bytes() != old:
                    raise ValueError(f"Fichier modifié depuis la préparation : {moved}")
                if new != old:
                    write_atomic(moved, new)
                    done.append((moved, old))
            db.executemany("UPDATE jobs SET project_path = ?, output_path = ? WHERE id = ?", tasks)
            db.commit()
        except BaseException:
            db.rollback()
            for path, old in reversed(done):
                write_atomic(path, old)
            rename_exclusively(self.target, self.source)
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("directory")
    parser.add_argument("--name", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        command = FolderRename(args.directory, args.name)
        if args.database.resolve().is_relative_to(command.source):
            raise ValueError("La base de la file se trouve dans le dossier à renommer.")
        mode = "rw" if args.apply else "ro"
        with sqlite3.connect(args.database.resolve().as_uri() + "?mode=" + mode, uri=True) as db:
            print(json.dumps(command.run(db, apply=args.apply), indent=2, ensure_ascii=False))
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
