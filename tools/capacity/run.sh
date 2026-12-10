#!/bin/bash
# Wall times of the judge's exact compile and run commands (best to worst of N), on any Ubuntu 24.04 with the
# WF 2026 toolchain (the contestant image's build VM was used). Inputs: python3 -c in docs/capacity.md makes big.in.
cd "$(dirname "$0")"; export LC_ALL=C
t(){ local s=$(date +%s.%N); "$@" >/dev/null 2>&1; local e=$(date +%s.%N); echo "$e - $s" | bc; }
rep(){ local name=$1 n=$2; shift 2; local v=(); for i in $(seq $n); do v+=($(t "$@")); done; printf "%-22s %s\n" "$name" "$(printf '%s\n' "${v[@]}" | sort -n | tr '\n' ' ')"; }
rep cold_gpp_first 1 g++-14 -x c++ -g -O2 -std=gnu++23 -static a.cpp -o a_cpp
rep gpp 5 g++-14 -x c++ -g -O2 -std=gnu++23 -static a.cpp -o a_cpp
rep gcc 5 gcc-14 -x c -g -O2 -std=gnu23 -static a.c -o a_c -lm
rep javac 5 javac -encoding UTF-8 -sourcepath . -d . Main.java
rep kotlinc 3 kotlinc -d . a.kt
rep pypy_compile 5 pypy3 -m py_compile a.py
rep run_cpp_small 10 sh -c './a_cpp < small.in'
rep run_cpp_big 5 sh -c './a_cpp < big.in'
rep run_c_small 10 sh -c './a_c < small.in'
rep run_java_small 5 sh -c 'java -Dfile.encoding=UTF-8 -XX:+UseSerialGC -Xss64m -Xms1920m -Xmx1920m Main < small.in'
rep run_java_big 5 sh -c 'java -Dfile.encoding=UTF-8 -XX:+UseSerialGC -Xss64m -Xms1920m -Xmx1920m Main < big.in'
rep run_kt_small 5 sh -c 'kotlin -Dfile.encoding=UTF-8 -J-XX:+UseSerialGC -J-Xss64m -J-Xms1920m -J-Xmx1920m AKt < small.in'
rep run_kt_big 5 sh -c 'kotlin -Dfile.encoding=UTF-8 -J-XX:+UseSerialGC -J-Xss64m -J-Xms1920m -J-Xmx1920m AKt < big.in'
rep run_py_small 5 sh -c 'pypy3 a.py < small.in'
rep run_py_big 5 sh -c 'pypy3 a.py < big.in'
echo "probe $(python3 probe.py)"; echo "cpu $(grep -m1 'model name' /proc/cpuinfo)"; g++-14 --version | head -1; java -version 2>&1 | head -1; pypy3 --version 2>&1 | tail -1
