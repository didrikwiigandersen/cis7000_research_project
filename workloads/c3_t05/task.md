This is the source of yaml-cpp 0.8.0 (C++). Converting all-uppercase YAML booleans fails:
`YAML::Load("TRUE").as<bool>()` and `YAML::Load("NO").as<bool>()` throw
`YAML::TypedBadConversion<bool>`, although YAML 1.1 allows UPPERCASE, lowercase and Capitalized
forms (`true`, `True`, `TRUE`). Lowercase and Capitalized forms work.

Find and fix the root cause and add a regression test for the uppercase case to the existing
test suite. Build in a `build/` directory with
`cmake -S . -B build -DYAML_CPP_BUILD_TESTS=ON && cmake --build build -j"$(nproc)"`, then run the
tests with `ctest --test-dir build -j"$(nproc)" --output-on-failure` and make sure they all pass.
