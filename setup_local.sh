#!/bin/sh
# 在项目目录内安装 Apple 芯片版 llama.cpp 和千问权重。可重复运行。
set -eu
cd "$(dirname "$0")"
if [ "$(uname -sm)" != "Darwin arm64" ]; then
    echo "这个安装脚本仅用于 Apple 芯片的 Mac。其他平台请参看 README。" >&2
    exit 1
fi
mkdir -p .local

download_verified() {
    url=$1
    file=$2
    digest=$3
    if [ ! -f "$file" ]; then
        curl -fL --retry 3 --connect-timeout 20 -C - "$url" -o "$file.part"
        printf '%s  %s\n' "$digest" "$file.part" | shasum -a 256 -c -
        mv "$file.part" "$file"
    else
        printf '%s  %s\n' "$digest" "$file" | shasum -a 256 -c -
    fi
}

download_verified \
    https://github.com/ggml-org/llama.cpp/releases/download/b13681/llama-b13681-bin-macos-arm64.tar.gz \
    .local/llama.tar.gz \
    7394369cf68fb72757fe7308c6a0546b1f764e6f152010f68e0888e8ee02f1fd
if [ ! -x .local/llama-b13681/llama-server ]; then
    tar -xzf .local/llama.tar.gz -C .local
fi
download_verified \
    https://www.modelscope.cn/models/Qwen/Qwen3-1.7B-GGUF/resolve/master/Qwen3-1.7B-Q8_0.gguf \
    .local/Qwen3-1.7B-Q8_0.gguf \
    061b54daade076b5d3362dac252678d17da8c68f07560be70818cace6590cb1a
echo "已就绪。运行 python3 main.py 开始对话。"
