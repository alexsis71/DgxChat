"""Fix dealignai Inkling-2-Mini-UNCENSORED-NVFP4 safetensors header dtypes.

The repack declares E4M3-coded tensors as U8: NVFP4 block scales (layers 0-19)
and MXFP8 expert weights (layers 20-23). The bundle's own hf_quant_config.json
declares scale_dtype float8_e4m3fn (NVFP4) and output_dtype float8_e4m3fn
(MXFP8), and vLLM's inkling2 loader requires those dtypes. Both dtypes are
1 byte, so only the header dtype strings change; tensor data bytes are copied
verbatim and verified by sha256. The original file is kept as *.orig-u8.
"""
import hashlib
import json
import struct
import sys
import time
from pathlib import Path

BASE = Path.home() / "models" / "Inkling-2-Mini-UNCENSORED-NVFP4"
SHARD = BASE / "model-00001-of-00001.safetensors"
PATCHED = BASE / "model-00001-of-00001.safetensors.patched"
BACKUP = BASE / "model-00001-of-00001.safetensors.orig-u8"
META = Path.home() / "inkling2-mini-test" / "dtype-patch.json"
CHUNK = 64 * 1024 * 1024

NVFP4_LAYERS = range(0, 20)
MXFP8_LAYERS = range(20, 24)
targets = set()
for layer in NVFP4_LAYERS:
    for w in ("w13", "w2"):
        targets.add(f"model.llm.layers.{layer}.mlp.experts.{w}_weight_scale")
for layer in MXFP8_LAYERS:
    for w in ("w13", "w2"):
        targets.add(f"model.llm.layers.{layer}.mlp.experts.{w}_weight")
assert len(targets) == 48

with open(SHARD, "rb") as f:
    n = struct.unpack("<Q", f.read(8))[0]
    header = json.loads(f.read(n))
    data_start = 8 + n

changed = []
for name in sorted(targets):
    entry = header[name]
    if entry["dtype"] != "U8":
        sys.exit(f"unexpected dtype for {name}: {entry['dtype']}")
    entry["dtype"] = "F8_E4M3"
    changed.append(name)

new_header = json.dumps(header, separators=(",", ":")).encode("utf-8")
pad = (-len(new_header)) % 8
new_header += b" " * pad
new_n = len(new_header)

data_hash = hashlib.sha256()
copied = 0
with open(SHARD, "rb") as src, open(PATCHED, "wb") as dst:
    src.seek(data_start)
    dst.write(struct.pack("<Q", new_n))
    dst.write(new_header)
    while True:
        chunk = src.read(CHUNK)
        if not chunk:
            break
        dst.write(chunk)
        data_hash.update(chunk)
        copied += len(chunk)
expected_data_sha = data_hash.hexdigest()

with open(PATCHED, "rb") as f:
    pn = struct.unpack("<Q", f.read(8))[0]
    ph = json.loads(f.read(pn))
    assert pn == new_n
    for name in changed:
        assert ph[name]["dtype"] == "F8_E4M3", name
        assert ph[name]["data_offsets"] == header[name]["data_offsets"], name
    untouched = [k for k in header if k != "__metadata__" and k not in targets]
    for name in untouched:
        assert ph[name] == header[name], name
    f.seek(8 + pn)
    check = hashlib.sha256()
    total = 0
    while True:
        chunk = f.read(CHUNK)
        if not chunk:
            break
        check.update(chunk)
        total += len(chunk)
    assert total == copied, (total, copied)
    assert check.hexdigest() == expected_data_sha, "data section differs"

full_sha = hashlib.sha256()
with open(PATCHED, "rb") as f:
    while True:
        chunk = f.read(CHUNK)
        if not chunk:
            break
        full_sha.update(chunk)

SHARD.rename(BACKUP)
PATCHED.rename(SHARD)

meta = {
    "repo": "dealignai/Inkling-2-Mini-UNCENSORED-NVFP4",
    "revision": "53730988b868970243032f1a8ba8e45de297ffc4",
    "file": str(SHARD),
    "backup": str(BACKUP),
    "reason": "repack declared E4M3 tensors as U8; vLLM inkling2 requires float8_e4m3fn per hf_quant_config.json",
    "changed_tensors": changed,
    "data_bytes": copied,
    "data_sha256": expected_data_sha,
    "patched_full_sha256": full_sha.hexdigest(),
    "header_bytes_old": n,
    "header_bytes_new": new_n,
    "patched_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
}
META.write_text(json.dumps(meta, indent=2))
print(json.dumps({k: v for k, v in meta.items() if k != "changed_tensors"}, indent=2))
print("changed:", len(changed), "OK")
