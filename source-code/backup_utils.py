"""SQLite backup and restore helpers (FR-14, NFR-04). Standard library only."""
import os
import re
import sqlite3
from datetime import datetime

BACKUP_NAME_RE = re.compile(r'^pawcare-\d{8}-\d{6}-[a-z]+(-\d+)?\.db$')
REQUIRED_TABLES = {'user', 'owner', 'pet'}


class BackupError(Exception):
    pass


def _unique_name(backup_dir, tag):
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    name = f'pawcare-{stamp}-{tag}.db'
    counter = 1
    while os.path.exists(os.path.join(backup_dir, name)):
        name = f'pawcare-{stamp}-{tag}-{counter}.db'
        counter += 1
    return name


def _copy(src_path, dst_path):
    src = sqlite3.connect(src_path)
    dst = sqlite3.connect(dst_path)
    try:
        with dst:
            src.backup(dst)
    except sqlite3.Error as exc:
        raise BackupError(f'Database copy failed: {exc}') from exc
    finally:
        src.close()
        dst.close()


def create_backup(db_path, backup_dir, tag='manual'):
    if not db_path or not os.path.exists(db_path):
        raise BackupError('The database file was not found.')
    if not re.fullmatch(r'[a-z]+', tag):
        raise BackupError('Invalid backup tag.')
    os.makedirs(backup_dir, exist_ok=True)
    name = _unique_name(backup_dir, tag)
    _copy(db_path, os.path.join(backup_dir, name))
    return name


def resolve_backup(backup_dir, name):
    """Return the full path of a backup, refusing anything outside backup_dir."""
    if not BACKUP_NAME_RE.match(name or ''):
        raise BackupError('Invalid backup file name.')
    path = os.path.join(backup_dir, name)
    if not os.path.isfile(path):
        raise BackupError('Backup file not found.')
    return path


def list_backups(backup_dir):
    if not os.path.isdir(backup_dir):
        return []
    items = []
    for name in os.listdir(backup_dir):
        if BACKUP_NAME_RE.match(name):
            path = os.path.join(backup_dir, name)
            stat = os.stat(path)
            items.append({'name': name, 'size_kb': max(1, round(stat.st_size / 1024)),
                          'created': datetime.fromtimestamp(stat.st_mtime)})
    return sorted(items, key=lambda item: item['created'], reverse=True)


def verify_backup(path):
    try:
        conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
        try:
            if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise BackupError('Backup failed the integrity check.')
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()
    except sqlite3.Error as exc:
        raise BackupError(f'Backup could not be read: {exc}') from exc
    if not REQUIRED_TABLES.issubset(tables):
        raise BackupError('This file is not a PawCare database backup.')


def restore_backup(backup_path, db_path):
    verify_backup(backup_path)
    _copy(backup_path, db_path)


def hours_since_latest(backup_dir, tag=None):
    items = [b for b in list_backups(backup_dir) if tag is None or f'-{tag}' in b['name']]
    if not items:
        return None
    return (datetime.now() - items[0]['created']).total_seconds() / 3600


def prune(backup_dir, tag='auto', keep=14):
    items = [b for b in list_backups(backup_dir) if f'-{tag}' in b['name']]
    for old in items[keep:]:
        try:
            os.remove(os.path.join(backup_dir, old['name']))
        except OSError:
            pass
