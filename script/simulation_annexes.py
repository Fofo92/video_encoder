#!/usr/bin/env python3
"""Simulation en lecture seule. Aucun mode de suppression."""
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys

ROOT = Path('/videos')
BASE = Path(__file__).resolve().parents[1] / 'video_encoder.db'


def inventory():
    key = Path.home() / '.config/video_encoder/annexes.pgpass'
    info = key.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Droits du fichier pgpass à vérifier")
    port = str(int(key.read_text().split(':')[1]))
    cmd = ['/usr/bin/psql', '-X', '-w', '-qAt', '-v', 'ON_ERROR_STOP=1',
           '-h', '127.0.0.1', '-p', port, '-U', 've_annexes', '-d', 'vidb_production']
    env = dict(PGPASSFILE=str(key), PGCONNECT_TIMEOUT='5', PGCLIENTENCODING='UTF8',
               PGOPTIONS='-c default_transaction_read_only=on -c statement_timeout=25000')
    sql = 'BEGIN READ ONLY; SELECT row_to_json(e) FROM ve_maintenance.exports e; COMMIT;'
    result = subprocess.run(cmd, env=env, input=sql, capture_output=True, encoding='utf8', timeout=35)
    if result.returncode:
        raise ValueError('Accès vidb impossible : ' + result.stderr[:250])
    return [json.loads(line) for line in result.stdout.splitlines()]


def load_export(output, receipt_path, retired):
    receipt = json.loads(receipt_path.read_bytes())
    if receipt.get("format") != "video_encoder.completed_export":
        raise ValueError("Format de reçu inconnu")
    stat = output.stat()
    modified = datetime.fromisoformat(receipt["modified_at"])
    micros = int(modified.timestamp()) * 1_000_000 + modified.microsecond
    if modified.tzinfo is None or stat.st_size != receipt["byte_size"] or stat.st_mtime_ns // 1000 != micros:
        raise ValueError("Taille ou date de modification du MKV différente du reçu")

    project_path = Path(receipt["project_path"])
    raw = retired.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != receipt["project_sha256"]:
        raise ValueError("Empreinte du projet différente du reçu")
    project = json.loads(raw)
    if project.get("format") != "video_encoder.trim_project" or project.get("version") != 2:
        raise ValueError("Aperçu limité aux projets de montage version 2")

    source_ids = {row["source_id"] for row in project["timeline"] if row.get("type", "segment") == "segment"}
    sources = [Path(row["path"]) for row in project["sources"] if row["id"] in source_ids]
    found_ids = {row["id"] for row in project["sources"] if row["id"] in source_ids}
    if not all(path.is_absolute() for path in sources):
        raise ValueError("Chemin de source relatif")
    if not sources or found_ids != source_ids or len(sources) != len(found_ids):
        raise ValueError("Correspondance entre segments et sources incomplète")
    return project_path, digest, receipt, list(dict.fromkeys(sources))


def references(db):
    opened = set()
    purged = defaultdict(set)
    for original, refs, deleted in db.execute("SELECT original, projects, deleted_at FROM quarantine_sources"):
        for ref in json.loads(refs):
            if deleted:
                datetime.fromisoformat(deleted)
                purged[(ref.get("project"), ref.get("output"), ref.get("sha256"))].add(original)
            else:
                for link in [ref, *ref.get("supersedes", [])]:
                    opened.update(link.get(k) for k in ("project", "output", "sha256"))
    finished = set()
    for project, output, status in db.execute("SELECT project_path, output_path, status FROM jobs"):
        if status == "done":
            finished.add((project, output))
        else:
            opened.update((project, output))
    return opened, purged, finished


def check(copy, refs):
    output = Path(copy["mkv"])
    if output.suffix.lower() != '.mkv' or not output.is_relative_to(ROOT) or output.resolve(strict=True) != output:
        raise ValueError("Chemin MKV à examiner")
    if not output.is_file() or not copy["fiche"]:
        raise ValueError("MKV ou fiche à vérifier")
    current = output.with_suffix('.json')
    retired = current.parent / '.vidb-projets-retires' / current.name
    visible = Path(str(output) + ".video_encoder-export.json")
    hidden = output.parent / ".video_encoder" / visible.name
    for folder in (hidden.parent, retired.parent):
        if exists(folder) and not stat.S_ISDIR(folder.lstat().st_mode):
            raise ValueError("Dossier non régulier ou symbolique")
    removed = exists(retired)
    if removed == exists(current):
        raise ValueError("Projet absent ou en double")
    if not removed:
        retired = current
    if exists(visible) and exists(hidden):
        raise ValueError("Deux reçus présents")
    source = hidden if exists(hidden) else visible
    for path in (source, retired):
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 8*1024*1024:
            raise ValueError("Annexe non régulière, liée ou trop volumineuse")
    project, digest, receipt, sources = load_export(output, source, retired)
    if receipt.get('version') != 1 or (receipt.get('vidb') or {}).get('record_id') != copy['fiche']:
        raise ValueError("Liaison vidb non confirmée")
    if any(key in receipt for key in ('version_change','copy_version_replacement','previous_output_path')):
        raise ValueError("Remplacement ou déplacement à examiner")
    proof = copy['preuve']
    keys = ('format', 'version', 'project_id', 'project_path', 'project_sha256',
            'output_path', 'byte_size', 'modified_at')
    if proof['special'] or proof['record_id'] != copy['fiche']:
        raise ValueError("Liaison ou remplacement à examiner")
    if any(receipt[k] != proof[k] for k in keys) or receipt.get("output_path") != str(output):
        raise ValueError("Reçu différent")
    if project != current or project.is_symlink() or output.is_symlink():
        raise ValueError("Chemin à examiner")
    data = json.loads(retired.read_bytes())
    if not receipt.get('project_id') or data.get('project_id') != receipt['project_id']:
        raise ValueError("Identifiant de projet différent")
    names = copy["sources"]
    if sorted(names) != sorted(p.name for p in sources) or len(names) != len(set(names)):
        raise ValueError("Provenance incomplète")
    opened, purged, finished = refs
    pair = (str(project), str(output))
    if opened.intersection((*pair, digest)) or pair not in finished:
        raise ValueError("Référence ouverte ou tâche terminée introuvable")
    captures = [p for p in sources if p.suffix.lower() == ".m2t"]
    if len(captures) != len(sources):
        raise ValueError("Source complémentaire à examiner")
    if not captures or any(str(p) not in purged[(*pair, digest)] for p in captures):
        raise ValueError("Purge non confirmée pour chaque capture")
    if any(exists(p) for p in captures):
        raise ValueError("Chemin de capture à nouveau occupé")
    if removed:
        return 'Déjà rangés' if source == hidden else 'Reçu seul à ranger'
    return 'Projet seul à retirer' if source == hidden else 'Projet et reçu à ranger'


def exists(path):
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def main():
    if len(sys.argv) != 1:
        raise ValueError("Simulation uniquement, sans argument")
    if not ROOT.is_mount() or not os.access(ROOT, os.R_OK | os.X_OK):
        raise ValueError("Volume /videos non monté")
    copies = inventory()
    if not copies:
        raise ValueError("Aucune copie retournée par vidb")
    db = sqlite3.connect(BASE.resolve(strict=True).as_uri() + '?mode=ro', uri=True)
    try:
        db.execute('BEGIN')
        refs = references(db)
    finally:
        db.close()
    counts = Counter()
    paths = Counter(item['mkv'] for item in copies)
    for copy in copies:
        try:
            if paths[copy['mkv']] != 1:
                raise ValueError("Chemin MKV non unique")
            result = check(copy, refs)
        except OSError as exc:
            result = 'Accès fichier : ' + str(exc.strerror)
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, RuntimeError, OverflowError) as exc:
            result = str(exc)[:90] if type(exc) is ValueError else 'Données à vérifier'
        counts[result] += 1
    print('Annexes — simulation uniquement,', len(copies), 'copies')
    for key, count in counts.most_common():
        print(f'{count:5}  {key}')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, sqlite3.Error, subprocess.TimeoutExpired) as error:
        sys.exit(f'Simulation suspendue : {error}')
