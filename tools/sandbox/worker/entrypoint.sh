#!/bin/sh
set -eu
# /tmp shares /work's bounded tmpfs. LibreOffice IPC and browser temp files need it.
mkdir -p /work/.tmp
exec "$@"
