#!/bin/bash
# Build only. Use an ASCII staging path for the Xtensa compiler's response files.
set -eo pipefail
cd "$(dirname "$0")"
if [ -z "${IDF_PATH:-}" ] && [ -f "$HOME/.espressif/tools/activate_idf_051e4c4.sh" ]; then
    export EIM_SKIP_REGISTRY_SYNC=1
    source "$HOME/.espressif/tools/activate_idf_051e4c4.sh"
fi
: "${IDF_PATH:?请先激活 ESP-IDF 6.1.1 环境}"
stage=$(mktemp -d /tmp/lamb-build.XXXXXXXX)
trap 'rm -rf -- "$stage"' EXIT
cp -R firmware/main firmware/CMakeLists.txt firmware/sdkconfig.defaults "$stage/"
(
    cd "$stage"
    export IDF_TARGET=esp32s3
    python "$IDF_PATH/tools/idf.py" build
    grep -qx 'CONFIG_MBEDTLS_HAVE_TIME_DATE=y' sdkconfig
    python -m esptool --chip esp32s3 image-info build/lamb_wifi.bin
)
mkdir -p release
cp "$stage/build/lamb_wifi.bin" release/lamb_v6_3_2.bin
echo '已生成 release/lamb_v6_3_2.bin（仅应用分区）'
