#!/bin/sh
set -e

DATA_DIR="${DATA_DIR:-/app/data}"
MODEL="${MODEL:-en_US-amy-low}"

mkdir -p "$DATA_DIR"

# The image ships the default voice in /opt/piper-voices. Copy it into the
# mounted data directory on first start so the install works without a
# separate manual download.
if [ ! -f "$DATA_DIR/$MODEL.onnx" ] && [ -f "/opt/piper-voices/$MODEL.onnx" ]; then
    cp /opt/piper-voices/"$MODEL".onnx* "$DATA_DIR/"
fi

exec "$@"
