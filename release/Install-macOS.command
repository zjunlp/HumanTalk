#!/bin/bash
set -euo pipefail

RELEASE_DIR="$(cd "$(dirname "$0")" && pwd)"
BOOTSTRAP_DIR="$HOME/.humantalk-bootstrap"
UV="$BOOTSTRAP_DIR/uv"
VERSION="0.13.12"

case "$(uname -m)" in
  arm64)
    TARGET="aarch64-apple-darwin"
    EXPECTED="d905e1a64548255c3ed1235fc933e5f7d0d5b7351d2b458c715d47577fe1412c"
    ;;
  x86_64)
    printf '%s\n' '当前 PyTorch 2.11.0 没有 Intel Mac 安装包。Apple Silicon 用户请使用原生终端运行。' >&2
    exit 2
    ;;
  *)
    printf '%s\n' '当前 CPU 架构需要单独适配。' >&2
    exit 2
    ;;
esac

if [ ! -x "$UV" ]; then
  TEMP_DIR="$(mktemp -d)"
  trap 'rm -rf "$TEMP_DIR"' EXIT
  ARCHIVE="$TEMP_DIR/uv.tar.gz"
  curl -fL --retry 2 "https://github.com/astral-sh/uv/releases/download/$VERSION/uv-$TARGET.tar.gz" -o "$ARCHIVE"
  ACTUAL="$(shasum -a 256 "$ARCHIVE" | cut -d ' ' -f 1)"
  if [ "$ACTUAL" != "$EXPECTED" ]; then
    printf '%s\n' '安装组件校验失败。' >&2
    exit 2
  fi
  tar -xzf "$ARCHIVE" -C "$TEMP_DIR"
  mkdir -p "$BOOTSTRAP_DIR"
  cp "$TEMP_DIR/uv-$TARGET/uv" "$UV"
  chmod 755 "$UV"
fi

"$UV" run --no-project --python 3.12 python "$RELEASE_DIR/install.py" --uv "$UV" "$@"
