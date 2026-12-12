# C++20 AVX-512 Native PCB Compute Engines (`native/`)

While `jlc-eda-xray-guard` runs **100% pure Python with zero third-party dependencies** out of the box, continuous clearance audits, morphological copper pour neck-down checks, octilinear push-and-shove routing, and routability-aware placement benefit enormously from cache-tuned C++20 + SIMD vectorization.

This directory contains **7,207 lines of specialized C++20 SIMD compute kernels** exposed through a flat zero-overhead `extern "C"` ABI (called from Python via stdlib `ctypes` — no Cython, no pybind11, no heavy build frameworks):

## 1. `pcb_turbo.cpp` (5,040 lines) — Routing, Push-and-Shove & Continuous Verification Engine
- **8-Wide AVX-512 (`__m512d`) Continuous Clearance & Spatial Audit (`tb_audit_board`)**: Contiguous bucket-packed SoA spatial grid checking `WALL_VV`, `VV`, `VP`, `VL`, `VF`, `LL`, `LP`, `LF`, `FP`, `FV` continuous double-precision clearances across 161 nets in milliseconds.
- **4-Thread 0.10 mm Morphological Pour & Neck-Down Pre-Audit (`tb_audit_pours`)**: Evaluates L2/L3/L5/L6 copper planes for disconnected vias and etchable copper neck-down hazards.
- **Branch-Free C++20 `template<int NL, bool DIL, bool PEN, bool HARD>` A\* + BMI1 `RadixHeap32`**: O(1) `lzcnt/tzcnt` monotone priority queue, 3.2× smaller L2-resident wavefront, multi-seed parallel McMurchie-Ebeling PathFinder (`tb_pf_solve_parallel`).
- **Continuous Off-Grid Octilinear Push-and-Shove Relaxer**: Micro-shifts 45° corners along exact diagonals (`±0.045 mm`) to maximize manufacturing clearance without ever delegating to black-box autorouters (strictly no Freerouting).

## 2. `pcb_placer_turbo.cpp` (2,167 lines) — Routability-Aware Placement Engine
- **16-Wide AVX-512 Liang-Barsky Power-Barrier Vectorization**: Evaluates power-stage MOSFET barrier crossings in 2 SIMD passes.
- **50 ns Bit-Exact Geometry-First Early-Reject Gate**: Rejects cold boundary/hole collisions before running energy evaluation.
- **Multi-Threaded Simulated Annealing + 96 µs Pocket Legalizer (`pl_optimize`)**: Supports atomic pairwise swaps, active Top↔Bottom layer flips, hard-enforceable QFN via-shelf constraints, true incremental per-net MST, and 32×32 RUDY congestion maps.

## 3. Building Locally (Windows x86-64 AVX-512 · Clang / MinGW GCC)

Zero external build tools required — run the bundled Python build driver:

```powershell
py -X utf8 native/build.py
```

Or compile via CMake:

```powershell
cmake -S native -B native/build -DTURBO_ARCH=native
cmake --build native/build --config Release
```

Compiled `.dll` outputs are written to `native/build/` (gitignored) and automatically discovered by `jlc_xray_guard.native`.

## 4. Python Integration Example

```python
from jlc_xray_guard import extract_from_path
from jlc_xray_guard.native import native_status, run_native_board_audit

print(native_status())
board = extract_from_path("examples/esc_4in1_6layer_65x65")
res = run_native_board_audit(board)
print(res["elapsed_ms"], res["min_wall_mm"], res["pour_planes"])
```
