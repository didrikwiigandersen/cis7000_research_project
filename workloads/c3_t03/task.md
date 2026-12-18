This is the source of the {fmt} C++ formatting library, version 11.0.2. Center alignment is
broken: `fmt::format("[{:^7}]", "ab")` produces `[     ab]` instead of `[  ab   ]`, and
`fmt::format("[{:*^6}]", 42)` produces `[****42]` instead of `[**42**]`.

Find and fix the root cause. Build the library and its tests in a `build/` directory with
`cmake -S . -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build -j"$(nproc)"`, then run the
whole test suite with `ctest --test-dir build -j"$(nproc)" --output-on-failure` and make sure
everything passes.
