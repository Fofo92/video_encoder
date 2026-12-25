#!/usr/bin/env python3
"""Rangement réversible. L'échéance à 30 jours est purement indicative."""
import argparse
from collections import Counter
import ctypes
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import time

import simulation_annexes as audit


SCHEMA = """CREATE TABLE IF NOT EXISTS annex_retirements (
    copy_id INTEGER NOT NULL, output_path TEXT NOT NULL, project_sha256 TEXT NOT NULL,
    receipt_sha256 TEXT NOT NULL, identity TEXT NOT NULL, retired_at TEXT NOT NULL,
    origin TEXT NOT NULL, PRIMARY KEY(copy_id, output_path)
)"""
DELAY = timedelta(days=30)


def rename(source, target):
    # Linux RENAME_NOREPLACE, y compris pour un retour arrière.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renameat2(-100, os.fsencode(source), -100, os.fsencode(target), 1):
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), str(target))


def stamp(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('Fichier non régulier')
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def locations(output):
    project = output.with_suffix('.json')
    receipt = Path(str(output) + '.video_encoder-export.json')
    return ((project, output.parent / '.vidb-projets-retires' / project.name),
            (receipt, output.parent / '.video_encoder' / receipt.name))


def inspect(copy, refs):
    output = Path(copy['mkv'])
    if not output.is_absolute() or '..' in output.parts or not output.is_relative_to(audit.ROOT):
        raise ValueError('Chemin hors vidéothèque')
    if output.resolve(strict=True) != output or any(x.startswith('.') for x in output.parts[1:-1]):
        raise ValueError('Chemin caché ou symbolique')
    pairs = locations(output)
    for _, target in pairs:
        if audit.exists(target.parent) and not stat.S_ISDIR(target.parent.lstat().st_mode):
            raise ValueError('Dossier symbolique ou non régulier')
    if any(audit.exists(src) and audit.exists(dst) for src, dst in pairs):
        raise ValueError('Projet ou reçu en double')
    files = [target if audit.exists(target) else source for source, target in pairs]
    before = [stamp(path) for path in [output, *files]]
    state = audit.check(copy, refs)
    project, receipt = files
    data = json.loads(project.read_bytes())
    # Ne pas retirer un projet comportant des sources supplémentaires, même inutilisées.
    used = {s['source_id'] for s in data['timeline'] if s.get('type', 'segment') == 'segment'}
    if len(data['sources']) != len(used):
        raise ValueError('Source supplémentaire dans le projet')
    if (data.get('vidb') or {}).get('record_id') != copy['fiche']:
        raise ValueError('Fiche du projet non confirmée')
    digest = hashlib.sha256(receipt.read_bytes()).hexdigest()
    if before != [stamp(path) for path in [output, *files]]:
        raise ValueError('Fichiers modifiés pendant le contrôle')
    identity = json.dumps([copy['fiche'], copy['preuve']['project_id'], before])
    moves = [(src, dst, sig) for (src, dst), path, sig in zip(pairs, files, before[1:]) if src == path]
    return state, moves, (copy['preuve']['project_sha256'], digest, identity)


def prepare(target):
    folder = target.parent
    shared = folder.name == '.video_encoder'
    try:
        folder.mkdir(mode=0o755 if shared else 0o700)
    except FileExistsError:
        pass
    info = folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError('Répertoire de destination à vérifier')
    if shared and not info.st_mode & stat.S_IXOTH:
        raise ValueError('Accès au dossier des reçus à vérifier')


def relocate(moves, done):
    for source, target, sig in moves:
        prepare(target)
        if target.parent.name == '.video_encoder' and not source.lstat().st_mode & stat.S_IROTH:
            raise ValueError('Accès au reçu à vérifier')
        if stamp(source) != sig:
            raise ValueError('Annexe modifiée avant rangement')
        rename(source, target)
        done.append((source, target, sig))
        if stamp(target)[:4] != sig[:4]:
            raise ValueError('Identité modifiée pendant le rangement')


def process(db, copy, refs, apply, has_table, now=None):
    state, moves, fingerprint = inspect(copy, refs)
    if moves and not apply:
        return state
    key = (copy['id'], copy['mkv'])
    previous = None
    if has_table:
        previous = db.execute("""SELECT project_sha256, receipt_sha256, identity, retired_at
            FROM annex_retirements WHERE copy_id=? AND output_path=?""", key).fetchone()
    if previous and not moves and previous[:3] == fingerprint:
        age = (now or datetime.now(timezone.utc)) - datetime.fromisoformat(previous[3])
        if age >= DELAY:
            return 'Échéance atteinte (simulation, JSON conservé)'
        return 'Déjà rangés, délai en cours'
    if not apply:
        return 'Date à initialiser ou renouveler'
    origin = 'retired' if any(dst.parent.name == '.vidb-projets-retires' for _, dst, _ in moves) else 'observed'
    done = []
    try:
        relocate(moves, done)
        _, pending, final = inspect(copy, refs)
        if pending or final[:2] != fingerprint[:2]:
            raise ValueError('Contrôle final non concordant')
        date = (now or datetime.now(timezone.utc)).isoformat()
        db.execute("""INSERT OR REPLACE INTO annex_retirements
            (copy_id, output_path, project_sha256, receipt_sha256, identity, retired_at, origin)
            VALUES (?, ?, ?, ?, ?, ?, ?)""", (*key, *final, date, origin))
        db.commit()
    except BaseException:
        for source, target, signature in reversed(done):
            if stamp(target)[:2] != signature[:2]:
                raise RuntimeError('Retour manuel requis : ' + str(target))
            rename(target, source)
        raise
    if not moves:
        return 'Date initialisée ou renouvelée'
    return ('Projet et reçu rangés' if len(moves) == 2 else
            'Projet retiré' if origin == 'retired' else 'Reçu rangé')


ACTIONS = {'Projet et reçu à ranger', 'Projet seul à retirer', 'Reçu seul à ranger',
           'Date à initialiser ou renouveler'}


def busy(db):
    return db.execute("SELECT 1 FROM jobs WHERE status='running' LIMIT 1").fetchone() is not None


def postpone():
    print('Annexes — tâche en cours, contrôle reporté au prochain passage')


def run(db, copies, apply, selected=None):
    try:
        return scan(db, copies, apply, selected)
    except sqlite3.OperationalError as exc:
        if getattr(exc, 'sqlite_errorcode', 0) & 255 not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise
        print('Annexes — SQLite occupée, contrôle reporté au prochain passage')


def scan(db, copies, apply, selected):
    paths = Counter(item['mkv'] for item in copies)
    if apply and busy(db):
        return postpone()
    table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='annex_retirements'").fetchone()
    if apply and not table:
        with db:
            db.execute('BEGIN IMMEDIATE')
            if busy(db):
                return postpone()
            db.execute(SCHEMA)
        table = True
    counts = Counter()
    failures = 0
    version = None
    for copy in copies:
        if selected is not None and copy['id'] != selected:
            continue
        if paths[copy['mkv']] != 1:
            counts['Chemin non unique'] += 1
            continue
        try:
            # Lire les références dans un instantané court, puis libérer SQLite
            # avant les accès au disque. Aucun verrou réservé pour les exclusions.
            current = db.execute('PRAGMA data_version').fetchone()
            if current != version:
                with db:
                    db.execute('BEGIN')
                    if apply and busy(db):
                        return postpone()
                    refs = audit.references(db)
                version = current
            result = process(db, copy, refs, False, table)
            if apply and result in ACTIONS:
                try:
                    with db:
                        db.execute('BEGIN IMMEDIATE')
                        if busy(db):
                            return postpone()
                        if db.execute('PRAGMA data_version').fetchone() != version:
                            result = 'File modifiée, contrôle reporté'
                        else:
                            # Refaire tous les contrôles avant le moindre déplacement.
                            result = process(db, copy, refs, True, table)
                finally:
                    # Laisser passer les écritures de la file entre deux opérations.
                    time.sleep(0.02)
        except OSError as exc:
            result = 'Erreur fichier : ' + str(exc.strerror)
            failures += 1
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError) as exc:
            result = str(exc)[:90] if type(exc) is ValueError else 'Données à vérifier'
        counts[result] += 1
        if selected is not None:
            print('Copie', copy['id'], result)
    if not counts:
        raise ValueError('Aucune copie sélectionnée')
    print('Annexes —', 'rangement actif' if apply else 'simulation', '— suppression simulée uniquement')
    for key, count in counts.most_common():
        print(f'{count:5}  {key}')
    if failures:
        print('Erreurs de fichiers à examiner :', failures, file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ranger', action='store_true', help='Déplacer et dater, sans suppression')
    parser.add_argument('--copie', type=int)
    args = parser.parse_args()
    if not audit.ROOT.is_mount() or not os.access(audit.ROOT, os.R_OK | os.X_OK):
        raise ValueError('Volume vidéo indisponible')
    copies = audit.inventory()
    if not copies:
        raise ValueError('Aucune copie vidb')
    mode = 'rw' if args.ranger else 'ro'
    db = sqlite3.connect(audit.BASE.resolve(strict=True).as_uri() + '?mode=' + mode, uri=True, timeout=0.25)
    try:
        run(db, copies, args.ranger, args.copie)
    finally:
        db.close()


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, sqlite3.Error, subprocess.TimeoutExpired) as error:
        sys.exit(f'Maintenance des annexes suspendue : {error}')
