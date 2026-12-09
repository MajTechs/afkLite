---
language: cpp
title: C / C++
---
## Review
C / C++-specific checks (only on the changed C / C++ code):
- Memory: raw `new`/`delete`, owning raw pointers, use-after-free, double free, leaks on error paths.
- Bounds: unchecked indexing, `strcpy`/`sprintf`/`gets`, off-by-one in buffer sizes, signed/unsigned comparisons.
- UB: uninitialised variables, signed overflow, strict aliasing, dangling references to temporaries.
- RAII: resources not wrapped (files, locks, sockets); exceptions leaking resources.
- Concurrency: data races, lock ordering, condition variables without predicate loops.
- API: headers without include guards/pragma once, `using namespace std` in headers.
- Tests: sanitizers (ASan/UBSan) not run on new code paths.

## Coder rules
- RAII and smart pointers (`unique_ptr` first); no raw owning pointers.
- Bounds-checked access and `std::string`/`std::span`; no unsafe C string functions.
- Build warning-clean (-Wall -Wextra) and run the project's sanitizer/test targets.
