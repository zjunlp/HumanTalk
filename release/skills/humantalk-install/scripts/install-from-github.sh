#!/bin/bash
set -euo pipefail

if [ "$#" -lt 2 ] || [ "$1" != "--ref" ]; then
  printf '%s\n' '请先用 --ref 指定读取安装 Skill 的 40 位 GitHub 提交 SHA。' >&2
  exit 2
fi
HUMANTALK_REF="$2"
shift 2
if ! [[ "$HUMANTALK_REF" =~ ^[a-fA-F0-9]{40}$ ]]; then
  printf '%s\n' '安装必须固定到 40 位提交 SHA，不能使用 main 等可变分支名。' >&2
  exit 2
fi
HUMANTALK_STAGE="$(mktemp -d)"
trap 'rm -rf "$HUMANTALK_STAGE"' EXIT

download_humantalk_file() {
  if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
    gh api "repos/zjunlp/HumanTalk/contents/release/dist/$1?ref=$HUMANTALK_REF" --jq '.content' | base64 -D > "$2"
  else
    curl -fL --connect-timeout 15 --max-time 120 --retry 2 "https://raw.githubusercontent.com/zjunlp/HumanTalk/$HUMANTALK_REF/release/dist/$1" -o "$2"
  fi
}

download_humantalk_file humantalk-install.json "$HUMANTALK_STAGE/manifest.json"
HUMANTALK_HASH="$(plutil -extract package_sha256 raw -o - "$HUMANTALK_STAGE/manifest.json")"
HUMANTALK_ARCHIVE_NAME="$(plutil -extract archive_file raw -o - "$HUMANTALK_STAGE/manifest.json")"
if ! [[ "$HUMANTALK_HASH" =~ ^[a-f0-9]{64}$ ]] || [ "$HUMANTALK_ARCHIVE_NAME" != "humantalk-install.zip" ]; then
  printf '%s\n' '安装程序清单无效，安装已停止。' >&2
  exit 2
fi
download_humantalk_file humantalk-install.zip "$HUMANTALK_STAGE/package.zip"
HUMANTALK_ACTUAL="$(shasum -a 256 "$HUMANTALK_STAGE/package.zip" | cut -d ' ' -f 1)"
if [ "$HUMANTALK_ACTUAL" != "$HUMANTALK_HASH" ]; then
  printf '%s\n' '安装程序 SHA-256 校验失败，安装已停止。' >&2
  exit 2
fi
HUMANTALK_PACKAGE="$HOME/.humantalk-bootstrap/packages/$HUMANTALK_HASH"
if [ ! -d "$HUMANTALK_PACKAGE" ]; then
  unzip -q "$HUMANTALK_STAGE/package.zip" -d "$HUMANTALK_STAGE/source"
  mkdir -p "$HOME/.humantalk-bootstrap/packages"
  mv "$HUMANTALK_STAGE/source" "$HUMANTALK_PACKAGE"
fi
printf '%s\n' 'GitHub 安装程序下载与校验通过。'
bash "$HUMANTALK_PACKAGE/Install-macOS.command" "$@"
