#!/bin/sh
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
lecture=${LECTURE_ROOT:-"$HOME/repos/lecture-pipeline"}
models=${LECTURE_GIGAAM_MODEL:-"$HOME/models/lecture-pipeline/gigaam-v3"}
name=dgxchat-asr
backup=dgxchat-asr-whisper-fallback
tag=dgxchat-asr:gigaam-cuda
user=$(id -u):$(id -g)
test -f "$models/config.json"
test -f "$models/pytorch_model.bin"
test -f "$models/tokenizer.model"
context=$(mktemp -d)
trap 'rm -rf -- "$context"' EXIT
git -C "$lecture" archive HEAD lecture_pipeline | tar -x -C "$context"
cp "$root/gigaam_server.py" "$context/"
docker build -t "$tag" -f "$root/Dockerfile" "$context"

replaced=no
if docker container inspect "$name" >/dev/null 2>&1; then
    current=$(docker inspect --format '{{.Image}}' "$name")
    image=$(docker image inspect --format '{{.Id}}' "$tag")
    current_user=$(docker inspect --format '{{.Config.User}}' "$name")
    if [ "$current" = "$image" ] && [ "$current_user" = "$user" ]; then
        echo "$name already uses the current GigaAM image."
        exit 0
    fi
    [ "$(docker inspect --format '{{.State.Running}}' "$name")" = false ] || {
        echo "$name is running; wait for idle shutdown before upgrading." >&2
        exit 1
    }
    case "$(docker inspect --format '{{.Config.Image}}' "$name")" in
        dgxchat-asr:local) ;;
        "$tag")
            before=$(docker inspect --format '{{.Id}}' "$name" | cut -c1-12)
            backup=dgxchat-asr-gigaam-before-$before
            ;;
        *)
            echo "Existing container is not a known DgxChat ASR profile." >&2
            exit 1
            ;;
    esac
    if docker container inspect "$backup" >/dev/null 2>&1; then
        echo "Backup $backup already exists." >&2
        exit 1
    fi
    docker rename "$name" "$backup"
    replaced=yes
fi
if ! docker create --name "$name" --network host --restart no --gpus all --user "$user" \
    --memory 6g --cpus 6 --pids-limit 256 --cap-drop ALL \
    --security-opt no-new-privileges --read-only --tmpfs /tmp:rw,nosuid,nodev,size=160m \
    --mount "type=bind,src=$models,dst=/models/gigaam,readonly" \
    -e OMP_NUM_THREADS=6 -e PYTHONDONTWRITEBYTECODE=1 -e XDG_CACHE_HOME=/tmp \
    "$tag"; then
    if [ "$replaced" = yes ]; then docker rename "$backup" "$name"; fi
    exit 1
fi
