#!/bin/bash
# Pass = library + test suite build and pass, and all three bool casings convert.
set -e; cd "$1"; J=$(nproc)
cmake -S . -B build -DYAML_CPP_BUILD_TESTS=ON >/dev/null
cmake --build build -j"$J" >/dev/null
ctest --test-dir build -j"$J" >/dev/null
cat > build/bool_check.cpp <<'CC'
#include <yaml-cpp/yaml.h>
int main() {
  const char* t[] = {"true", "True", "TRUE", "YES", "ON", "Y"};
  const char* f[] = {"false", "False", "FALSE", "NO", "OFF", "N"};
  for (auto s : t) if (!YAML::Load(s).as<bool>()) return 1;
  for (auto s : f) if (YAML::Load(s).as<bool>()) return 1;
  try { YAML::Load("TrUe").as<bool>(); return 1; } catch (const YAML::BadConversion&) {}
  return 0;
}
CC
lib=$(find build -maxdepth 2 -name 'libyaml-cpp*.a' | head -1)
c++ -std=c++17 -Iinclude build/bool_check.cpp "$lib" -o build/bool_check && ./build/bool_check
