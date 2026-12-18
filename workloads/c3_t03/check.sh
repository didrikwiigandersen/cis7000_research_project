#!/bin/bash
# Pass = format-test (which covers alignment) builds and passes, plus the explicit examples.
set -e; cd "$1"; J=$(nproc)
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release >/dev/null
cmake --build build -j"$J" --target format-test >/dev/null
./build/bin/format-test >/dev/null
cat > build/center_check.cc <<'CC'
#include <fmt/format.h>
#include <cstdio>
int main() {
  bool ok = fmt::format("[{:^7}]", "ab") == "[  ab   ]" && fmt::format("[{:*^6}]", 42) == "[**42**]";
  return ok ? 0 : 1;
}
CC
c++ -std=c++17 -Iinclude -DFMT_HEADER_ONLY build/center_check.cc -o build/center_check && ./build/center_check
