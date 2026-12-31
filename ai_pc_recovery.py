"""Restore a verified prior release into a NEW folder; never overwrite live code."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3

PERSONAL=('smart_voice_tv_config.json','smart_tv_voice_profiles.json','smart_tv_parent.json','G49_KIDS_LOCK.json',
          'smart_tv_kids_config.json','smart_tv_app_aliases.json','meomeo_memory.json','ai_pc_productivity_config.json','smart_tv_gold_history.json')

def restore_copy(root):
    root=Path(root).resolve()
    receipt=json.loads((root/'AI_PC_RECOVERY_POINT.json').read_text(encoding='utf-8'))
    backup=Path(receipt['backup_project']).resolve()
    manifest=json.loads((backup/'AI_PC_SOURCE_MANIFEST.json').read_text(encoding='utf-8'))
    if hashlib.sha256((backup/'AI_PC_SOURCE_MANIFEST.json').read_bytes()).hexdigest()!=receipt['manifest_sha256']:raise ValueError('BACKUP_MANIFEST_CHANGED')
    hashes=manifest['runtime_sha256']
    if not hashes or not isinstance(hashes,dict):raise ValueError('INVALID_BACKUP')
    for name,digest in hashes.items():
        if not re.fullmatch(r'[A-Za-z0-9_-]+\.(py|ps1|cs)',name):raise ValueError('INVALID_BACKUP_PATH')
        if (backup/name).resolve().parent!=backup or hashlib.sha256((backup/name).read_bytes()).hexdigest()!=digest:raise ValueError('BACKUP_SOURCE_CHANGED')
    destination=root.with_name('AI-PC-RECOVERED-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    shutil.copytree(backup,destination,symlinks=True)
    for name in PERSONAL:
        source=root/name
        if source.is_file():shutil.copy2(source,destination/name)
    db=root/'ai_pc_organizer.sqlite3'
    if db.is_file():
        with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as source,sqlite3.connect(destination/db.name) as target:source.backup(target)
    for name,digest in hashes.items():
        if hashlib.sha256((destination/name).read_bytes()).hexdigest()!=digest:raise ValueError('RESTORE_VERIFY_FAILED')
    return destination
