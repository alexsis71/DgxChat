#!/bin/sh
# Устанавливает skills/*.md и skills/<имя>/SKILL.md вместе с ресурсами пакета.
# Использование: sh tools/install-skills.sh [ssh-алиас]   (по умолчанию dgx-sl)
set -e
host="${1:-dgx-sl}"
dir=".local/share/dgx-sandbox/shared/skills"
cd "$(dirname "$0")/.."
ssh "$host" "mkdir -p ~/$dir"
stage=$(ssh "$host" "mktemp -d ~/$dir/.install-XXXXXXXX")
tar -C skills -cf - . | ssh "$host" "tar -C '$stage' -xf -"
ssh "$host" "python3 - '$stage'" <<'PY'
import os
from pathlib import Path
import re
import shutil
import sys
import uuid

stage = Path(sys.argv[1]).resolve()
root = (Path.home() / '.local/share/dgx-sandbox/shared/skills').resolve()
if stage.parent != root or not stage.name.startswith('.install-'):
    raise SystemExit('Unexpected skill staging directory')
entries = []
for entry in sorted(stage.iterdir()):
    if entry.name.startswith('.'):
        continue
    name = entry.stem if entry.suffix == '.md' else entry.name
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,31}', name) or entry.is_symlink():
        raise SystemExit('Invalid skill entry: ' + entry.name)
    if entry.is_dir() and not (entry / 'SKILL.md').is_file():
        raise SystemExit('SKILL.md missing: ' + entry.name)
    if not entry.is_dir() and entry.suffix != '.md':
        raise SystemExit('Expected .md or a skill directory: ' + entry.name)
    entries.append(entry)
backup = root / ('.previous-' + uuid.uuid4().hex[:12])
for entry in entries:
    target = root / entry.name
    previous = backup / entry.name
    existed = target.exists() or target.is_symlink()
    if existed:
        backup.mkdir(exist_ok=True)
        os.replace(target, previous)
    try:
        os.replace(entry, target)
    except OSError:
        if existed:
            os.replace(previous, target)
        raise
    print('Installed', entry.name)
shutil.rmtree(stage)
if backup.exists():
    print('Previous versions:', backup)
PY
