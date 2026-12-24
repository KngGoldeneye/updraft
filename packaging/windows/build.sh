#!/bin/bash
# Builds Updraft-Setup.exe on Linux. Needs: uv, nsis, unzip, curl.
set -euo pipefail
cd "$(dirname "$0")"; ROOT=$(cd ../..; pwd); W=${1:-$ROOT/build/windows}; mkdir -p "$W/dl"
PY_URL=https://github.com/astral-sh/python-build-standalone/releases/download/20260718/cpython-3.13.14%2B20260718-x86_64-pc-windows-msvc-install_only_stripped.tar.gz
PY_SHA=91ea0cd883295458fa766eae36241df3ecc21f7029814189707d54b450e55c69
LL=llama-b13681-bin-win-vulkan-x64.zip
LL_URL=https://github.com/ggml-org/llama.cpp/releases/download/b13681/$LL
LL_SHA=72d6a5738ddfbd59f6682d13efef675646c78dc7bbb926c0a061e8a4b92b5351
get() { [ -f "$W/dl/$1" ] || curl -sfL -o "$W/dl/$1" "$2"; echo "$3  $W/dl/$1" | sha256sum -c --quiet; }
get python.tar.gz "$PY_URL" $PY_SHA
get $LL "$LL_URL" $LL_SHA

A="$W/app"; rm -rf "$A"; mkdir -p "$A/engine"
tar xzf "$W/dl/python.tar.gz" -C "$A"
SITE="$A/python/Lib/site-packages"
uv pip install -q --python-platform windows --python-version 3.13 --only-binary :all: --no-compile \
   --target "$SITE" -r <(uv pip compile -q "$ROOT/pyproject.toml" --extra voice --python-platform windows --python-version 3.13 --only-binary :all:)
cp -r "$ROOT/updraft" "$SITE/"; cp "$ROOT/LICENSE" "$A/LICENSE.txt"; cp "$ROOT/packaging/windows/THIRD-PARTY.txt" "$A/"
unzip -qo "$W/dl/$LL" -d "$W/ll"
find "$W/ll" \( -name '*.dll' -o -name 'llama-server.exe' -o -iname 'LICENSE*' \) -exec cp {} "$A/engine/" \;
cp "$SITE"/PySide6/msvcp140*.dll "$A"/python/vcruntime140*.dll "$A/engine/"    # for PCs without the VC++ runtime

# Leave out what Updraft never loads.
cd "$SITE/PySide6"
rm -rf qml translations metatypes typesystems glue include scripts support examples doc resources lib ./*.exe ./*.pyi \
   Qt6Q* Qt6Labs* Qt6Lottie* Qt6Designer* Qt6Help* Qt6Sql* Qt6Test* Qt6UiTools* opengl32sw.dll QtQ* QtDesigner* QtHelp* QtSql* QtTest* QtUiTools* QtLabs* pyside6qml* plugins/imageformats/qpdf.dll
cd plugins && ls | grep -vxE 'platforms|styles|imageformats' | xargs rm -rf; cd "$A/python"
rm -rf tcl include libs Scripts Lib/test Lib/idlelib Lib/tkinter Lib/ensurepip Lib/turtledemo Lib/site-packages/{pip*,Scripts,bin} DLLs/{tcl*,tk*,_tkinter*,_test*}
rm -f "$A/engine/"{llama-cli,llama-bench,llama-imatrix,llama-perplexity,llama-quantize,llama-completion,llama-batched,llama-fit,ggml-rpc}*
# A second copy without graphics drivers or AVX-512/AMX, used if the first cannot start.
cp -r "$A/engine" "$A/engine-safe"
rm -f "$A/engine-safe/"ggml-vulkan.dll "$A/engine-safe/"ggml-cpu-{sapphirerapids,cannonlake,skylakex,zen4,icelake,cooperlake,cascadelake}.dll
find "$A" -name __pycache__ -prune -exec rm -rf {} +

uv run -q --no-project --with pillow python "$ROOT/packaging/windows/icon.py" "$W/updraft.ico"
cp "$W/updraft.ico" "$A/"
[ -z "${NO_EXE:-}" ] || exit 0
makensis -V2 ${FAST:+-DFAST} -DAPP="$A" -DICON="$W/updraft.ico" -DOUT="$W/Updraft-Setup.exe" "$ROOT/packaging/windows/installer.nsi"
ls -la "$W/Updraft-Setup.exe"; du -sh "$A"
