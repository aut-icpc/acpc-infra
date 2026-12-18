#!/bin/sh
# Run inside the selected running judgehost. DOMjudge bind-mounts the chroot's
# usr tree into each judging, so install a regular file beneath that tree.
set -eu
root=/chroot/domjudge
if [ -x "$root/usr/bin/g++-14" ]; then
    compiler=g++-14
    standard=gnu++23
else
    compiler=g++
    standard=gnu++20
fi
major=$(chroot "$root" "$compiler" -dumpversion)
case "$compiler:$major" in
    g++:13|g++-14:14) ;;
    *) echo "Unsupported compiler: $compiler $major" >&2; exit 1 ;;
esac
header="/usr/include/x86_64-linux-gnu/c++/$major/bits/stdc++.h"
pch="$header.gch"
test -r "$root$header"
echo "$compiler $major $standard $pch"
if [ "$1" = check ]; then
    if ! test -s "$root$pch"; then echo needs-build; fi
    exit 0
fi
test "$1" = apply
mkdir -p "$root/tmp"
tmp=$(mktemp -d "$root/tmp/acpc-pch.XXXXXXXX")
inside=${tmp#"$root"}
cleanup() {
    rm -f "$tmp/probe.cpp" "$tmp/probe" "$tmp/trace" "$tmp/new.gch"
    rmdir "$tmp"
}
trap cleanup EXIT
printf '%s\n' '#include <bits/stdc++.h>' 'int main(){ std::cout << 42; }' > "$tmp/probe.cpp"
verify() {
    chroot "$root" "$compiler" -x c++ -g -O2 -std="$standard" -static -H -Winvalid-pch \
        -o "$inside/probe" "$inside/probe.cpp" 2>"$tmp/trace" &&
    grep -E '^! .*/bits/stdc\+\+\.h\.gch' "$tmp/trace" &&
    test "$(chroot "$root" "$inside/probe")" = 42
}
if test -s "$root$pch"; then
    verify || { head -10 "$tmp/trace" >&2; exit 1; }
    echo verified
    exit 0
fi
chroot "$root" "$compiler" -x c++-header -g -O2 -std="$standard" -static "$header" -o "$inside/new.gch"
chmod 0644 "$tmp/new.gch"
mv "$tmp/new.gch" "$root$pch"
if ! verify; then
    head -10 "$tmp/trace" >&2
    rm -f "$root$pch"
    exit 1
fi
echo built-and-verified
