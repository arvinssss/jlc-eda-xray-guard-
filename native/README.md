# C++20 Cross-Platform Native PCB Compute Engines (`native/`)

While `jlc-eda-xray-guard` runs **100% pure Python with zero third-party dependencies** out of the box, continuous clearance audits, morphological copper pour neck-down checks, octilinear push-and-shove routing, and routability-aware placement benefit enormously from cache-tuned C++20 + SIMD vectorization.

This directory contains **7,207 lines of specialized C++20 compute kernels** exposed through a flat zero-overhead `extern "C"` ABI (called from Python via stdlib `ctypes` — no Cython, no pybind11, no heavy build frameworks):

## 1. `pcb_turbo.cpp` (~5,040 lines) — Cross-Platform Routing, Push-and-Shove & Continuous Verification Engine
- **Cross-OS & Cross-CPU Portable**: Uses standard C++20 `std::thread` and `std::atomic` (zero `<windows.h>` dependency) with `#ifdef __AVX512F__` SIMD acceleration and automatic scalar fallback — compiles cleanly on **Windows (`.dll`), Linux (`.so`), and macOS (`.dylib`)** across x86-64 (AVX-512, AVX2, or baseline `x86-64`) and ARM64.
- **8-Wide AVX-512 (`__m512d`) Continuous Clearance & Spatial Audit (`tb_audit_board`)**: Contiguous bucket-packed SoA spatial grid checking continuous double-precision clearances across all nets in milliseconds (`~3.5 ms` on a 6-layer 255-part ESC).
- **4-Thread 0.10 mm Morphological Pour & Neck-Down Pre-Audit (`tb_audit_pours`)**: Evaluates copper planes using dynamic board dimensions (`board_w × board_h`) for disconnected vias and etchable copper neck-down hazards.
- **Branch-Free C++20 `template<int NL, bool DIL, bool PEN, bool HARD>` A\* + `RadixHeap32` + Off-Grid Octilinear Push-and-Shove Relaxer**: Deterministic geometry-first routing with zero black-box autorouters.

## 2. `pcb_placer_turbo.cpp` (~2,175 lines) — Routability-Aware AVX-512 Placement Engine
- **16-Wide AVX-512 Liang-Barsky Power-Barrier Vectorization** + **50 ns Bit-Exact Geometry-First Early-Reject Gate**.
- **Multi-Threaded Simulated Annealing + 96 µs Pocket Legalizer (`pl_optimize`)** using standard C++20 `std::thread` & `std::chrono::steady_clock`.
- Automatically skipped with a non-fatal warning on non-AVX-512 CPUs while `pcb_turbo` still builds cleanly.

## 3. Building Locally (Windows / Linux / macOS · Clang or GCC)

Zero external build tools required — run the bundled Python build driver:

```bash
python3 native/build.py                   # Linux / macOS (.so / .dylib)
py -X utf8 native/build.py                # Windows PowerShell (.dll)
python3 native/build.py --arch x86-64 --only-turbo   # Baseline x86-64 without AVX-512
```

Or compile via CMake:

```bash
cmake -S native -B native/build -DTURBO_ARCH=native
cmake --build native/build --config Release
```

Compiled shared libraries are written to `native/build/` (gitignored) and automatically discovered by `jlc-xray-guard doctor` and `jlc-xray-guard native-audit`.

## 4. CLI & Python Integration

```bash
jlc-xray-guard doctor
jlc-xray-guard native-audit examples/esc_4in1_6layer_65x65 --json
```

```python
from jlc_xray_guard import extract_from_path
from jlc_xray_guard.native import native_status, run_native_board_audit

print(native_status())
board = extract_from_path("examples/esc_4in1_6layer_65x65")
res = run_native_board_audit(board)
print(res["audit_board_ms"], res["min_wall_mm"], len(res["pour_planes"]))
```
