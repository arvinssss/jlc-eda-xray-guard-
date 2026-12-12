#!/usr/bin/env python3
"""Zero-dependency build driver for the C++20 AVX-512 native PCB compute kernels.

Compiles:
  - native/pcb_turbo.cpp        -> native/build/pcb_turbo.dll
  - native/pcb_placer_turbo.cpp -> native/build/pcb_placer_turbo.dll

Usage:
  py -X utf8 native/build.py
  py -X utf8 native/build.py --arch znver4
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

NATIVE_DIR = Path(__file__).resolve().parent
BUILD_DIR = NATIVE_DIR / "build"

TARGETS = [
    ("pcb_turbo.cpp", "pcb_turbo.dll"),
    ("pcb_placer_turbo.cpp", "pcb_placer_turbo.dll"),
]


def find_compiler(override: str | None = None) -> str:
    if override:
        found = shutil.which(override) or (override if Path(override).is_file() else None)
        if not found:
            raise FileNotFoundError(f"Requested compiler not found: {override}")
        return found
    for cand in ("clang++", "g++"):
        found = shutil.which(cand)
        if found:
            return found
    raise FileNotFoundError(
        "No C++20 compiler (`clang++` or `g++`) found on PATH. "
        "Install LLVM-MinGW (Clang) or WinLibs GCC to build the optional native AVX-512 engines."
    )


def build_all(compiler: str, arch: str = "native") -> list[Path]:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    built: list[Path] = []
    for src_name, out_name in TARGETS:
        src = NATIVE_DIR / src_name
        out = BUILD_DIR / out_name
        cmd = [
            compiler,
            "-std=c++20",
            "-O3",
            f"-march={arch}",
            f"-mtune={arch}",
            "-ffp-contract=fast",
            "-fno-math-errno",
            "-fno-exceptions",
            "-fno-rtti",
            "-Wall",
            "-Wextra",
            "-Wno-unused-function",
            "-static",
            "-shared",
            "-o",
            str(out),
            str(src),
            "-lm",
        ]
        t0 = time.perf_counter()
        print(f"[build] {src_name} -> native/build/{out_name} ({Path(compiler).name}, -march={arch})")
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        dt = time.perf_counter() - t0
        if proc.returncode != 0:
            print(proc.stdout)
            print(proc.stderr, file=sys.stderr)
            raise RuntimeError(f"Compilation failed for {src_name} (rc={proc.returncode})")
        size_kb = out.stat().st_size / 1024.0
        print(f"[build] OK: {out.name} ({size_kb:.1f} KB) in {dt:.2f}s")
        built.append(out)
    return built


def main() -> int:
    ap = argparse.ArgumentParser(description="Build C++20 AVX-512 native PCB compute engines.")
    ap.add_argument("--compiler", default=None, help="Override compiler binary (default: auto clang++/g++)")
    ap.add_argument("--arch", default="native", help="Target microarchitecture for -march/-mtune (default: native)")
    args = ap.parse_args()
    cxx = find_compiler(args.compiler)
    build_all(cxx, arch=args.arch)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
