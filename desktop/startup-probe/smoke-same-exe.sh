#!/bin/sh
# Drive the C ABI and embedded CPython through one local executable.
# This is a Linux canary, not a Windows PyInstaller or WebView smoke test.
set -eu
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cargo build --target-dir "$tmp/target" --locked --offline
cat >"$tmp/boot.c" <<'C'
#include <Python.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

extern int maw_startup_should_supervise(int argc);
extern int maw_startup_supervise(void);

int main(int argc, char **argv) {
    if (maw_startup_should_supervise(argc)) {
        int status = maw_startup_supervise();
        if (status >= 0) return status;
        puts("direct-bootloader-fallback");
        return 0;
    }
    const char *marker = getenv("MAW_STARTUP_PROBE_DIR");
    if (argc > 1) {
        if (marker != NULL) return 21;
        puts(argv[1]);
        return 0;
    }
    if (marker == NULL) return 22;
    if (getenv("MAW_TEST_ABORT_BEFORE_PYTHON") != NULL) return 9;
    Py_Initialize();
    int status = PyRun_SimpleString(
        "import os\n"
        "from maw.startup_probe import begin, report_launcher\n"
        "begin(gui=True)\n"
        "assert 'MAW_STARTUP_PROBE_DIR' not in os.environ\n"
        "report_launcher(ready=True)\n"
    );
    if (status != 0 || Py_FinalizeEx() < 0) return 24;
    // Keep the same-image worker alive during the parent's first poll.
    sleep(1);
    return 0;
}
C
repo=$(cd ../.. && pwd)
python_lib=$(python3-config --prefix)/lib
cc $(python3-config --embed --cflags) "$tmp/boot.c" "$tmp/target/debug/libmaw_startup_probe.a" \
    $(python3-config --embed --ldflags) -Wl,-rpath,"$python_lib" -o "$tmp/MAW"
export PYTHONPATH="$repo"
"$tmp/MAW"
# A renamed user entry is supported; updater naming is not hard-coded.
cp "$tmp/MAW" "$tmp/MAW-Starlight"
"$tmp/MAW-Starlight"
test "$(TMPDIR="$tmp/missing-temp-root" "$tmp/MAW")" = direct-bootloader-fallback
status=0
MAW_TEST_ABORT_BEFORE_PYTHON=1 "$tmp/MAW" >"$tmp/error" 2>&1 || status=$?
test "$status" -eq 1
grep -q '0x00000009' "$tmp/error"
for flag in --server --serve --serve-alignment --transcribe-local; do
    test "$("$tmp/MAW" "$flag")" = "$flag"
done
printf '%s\n' 'same-image Python fixture, renamed entry, direct fallback, early failure, and four CLI flags passed'
