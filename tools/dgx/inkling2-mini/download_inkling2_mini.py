import hashlib
import json
import sys
from pathlib import Path

from huggingface_hub import HfApi, snapshot_download

REPO = "dealignai/Inkling-2-Mini-UNCENSORED-NVFP4"
REV = "53730988b868970243032f1a8ba8e45de297ffc4"
DEST = Path.home() / "models" / "Inkling-2-Mini-UNCENSORED-NVFP4"
WORK = Path.home() / "inkling2-mini-test"

snapshot_download(REPO, revision=REV, local_dir=str(DEST), max_workers=8)

api = HfApi()
info = api.repo_info(REPO, revision=REV, files_metadata=True)
bad = []
checked = 0
for sib in info.siblings:
    f = DEST / sib.rfilename
    if not f.exists():
        bad.append(sib.rfilename + ":missing")
        continue
    if sib.size is not None and f.stat().st_size != sib.size:
        bad.append(sib.rfilename + ":size")
        continue
    lfs = getattr(sib, "lfs", None)
    sha = lfs.get("sha256") if isinstance(lfs, dict) else getattr(lfs, "sha256", None)
    if sha:
        h = hashlib.sha256()
        with open(f, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 24), b""):
                h.update(chunk)
        if h.hexdigest() != sha:
            bad.append(sib.rfilename + ":sha256")
            continue
    checked += 1

result = {"repo": REPO, "revision": REV, "dest": str(DEST),
          "files_expected": len(info.siblings), "files_verified": checked, "mismatch": bad}
WORK.mkdir(parents=True, exist_ok=True)
(WORK / "download-verification.json").write_text(json.dumps(result, indent=2))
print(json.dumps(result))
sys.exit(1 if bad else 0)
