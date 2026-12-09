---
name: perf-measure
description: Measure performance honestly — before/after tables, median of N runs, simulate the reference machine, report against the project's target. Use for any performance-sensitive change or claim.
---
# perf-measure

- **Median of N** (N ≥ 5), not a single run; report median + spread, discard the first (warm-up).
- **Before vs after** table for the exact same workload; change ONE thing at a time.
- **Reference machine.** Pin CPU affinity / disable turbo where possible to simulate the target;
  note the machine. Target: `{{PERF_TARGET}}`.
- **Report** absolute numbers + % change, the command used, and whether it meets the target.
  Never claim a speedup without the before number.
