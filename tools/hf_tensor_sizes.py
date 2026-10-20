"""Размеры тензоров чекпойнта по группам: читаются только заголовки safetensors.

    python3 hf_tensor_sizes.py nvidia/Qwen3.8-Flash-Next-FP4-Local        # по сети (заголовки каждого файла)
    python3 hf_tensor_sizes.py /путь/к/снимку/модели                        # локальный каталог со скачанными файлами

Нужно, чтобы прикинуть, сколько памяти займут веса без таблицы PLE (n-gram embedding), которую можно держать на диске.
"""
import collections
import json
import os
import struct
import sys
import urllib.request

source = sys.argv[1]
local = os.path.isdir(source)
base = f"https://huggingface.co/{source}/resolve/main/"


def read(path, start, end):
    if local:
        with open(os.path.join(source, path), "rb") as handle:
            handle.seek(start)
            return handle.read(end - start + 1)
    request = urllib.request.Request(base + path)
    request.add_header("Range", f"bytes={start}-{end}")
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def read_all(path):
    if local:
        with open(os.path.join(source, path), "rb") as handle:
            return handle.read()
    with urllib.request.urlopen(base + path, timeout=120) as response:
        return response.read()


index_name = "model.safetensors.index.json"
files = sorted(set(json.loads(read_all(index_name))["weight_map"].values())) if os.path.exists(
    os.path.join(source, index_name)) or not local else sorted(
    f for f in os.listdir(source) if f.endswith(".safetensors"))
groups = collections.Counter()
biggest = []
for name in files:
    length = struct.unpack("<Q", read(name, 0, 7))[0]
    header = json.loads(read(name, 8, 8 + length - 1))
    for tensor, meta in header.items():
        if tensor == "__metadata__":
            continue
        begin, finish = meta["data_offsets"]
        size = finish - begin
        biggest.append((size, tensor, meta["dtype"], meta["shape"]))
        low = tensor.lower()
        if "ple" in low.split(".") or "ngram" in low or "n_gram" in low or "per_layer" in low or "ple_" in low:
            key = "PLE / n-gram embedding"
        elif "mtp" in low:
            key = "MTP"
        elif "visual" in low or "vision" in low:
            key = "vision"
        elif "experts" in low:
            key = "experts (MoE)"
        elif "embed_tokens" in low or "lm_head" in low:
            key = "embed_tokens / lm_head"
        else:
            key = "attention, norms, прочее"
        groups[key] += size

total = sum(groups.values())
print(f"{source}: {len(files)} файлов, {total / 2**30:.1f} GiB")
for key, size in groups.most_common():
    print(f"  {size / 2**30:7.1f} GiB  {key}")
print("\nсамые большие тензоры:")
for size, tensor, dtype, shape in sorted(biggest, reverse=True)[:10]:
    print(f"  {size / 2**30:6.2f} GiB  {dtype:8} {shape}  {tensor}")
