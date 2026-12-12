#!/usr/bin/env python3
"""Zero-dependency cross-platform build driver for C++20 native PCB compute kernels.

Compiles:
  - native/pcb_turbo.cpp        -> native/build/pcb_turbo.{dll|so|dylib}   (all CPUs: AVX-512 / scalar fallback)
  - native/pcb_placer_turbo.cpp -> native/build/pcb_placer_turbo.{dll|so|dylib} (x86-64 AVX-512)

Usage:
  python native/build.py              # auto-detect compiler & OS (Windows/Linux/macOS)
  python native/build.py --arch znver4
  python native/build.py --arch x86-64
"""
from __future__ import annotations

import argparse
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

NATIVE_DIR = Path(__file__).resolve().parent
BUILD_DIR = NATIVE_DIR / "build"


def shared_lib_ext() -> str:
    if sys.platform == "win32":
        return ".dll"
    if sys.platform == "darwin":
        return ".dylib"
    return ".so"


def find_compiler(override: str | None = None) -> str:
    if override:
        found = shutil.which(override) or (override if Path(override).is_file() else None)
        if not found:
            raise FileNotFoundError(f"Requested compiler not found: {override}")
        return found
    for cand in ("clang++", "g++", "c++"):
        found = shutil.which(cand)
        if found:
            return found
    raise FileNotFoundError(
        "No C++20 compiler (`clang++` or `g++`) found on PATH. "
        "Install LLVM-MinGW / GCC / Xcode CLT to build the optional native engines."
    )


def _arch_flags(compiler: str, arch: str) -> list[str]:
    if arch == "none":
        return []
    if sys.platform == "darwin" and platform.machine().lower() in ("arm64", "aarch64") and arch == "native":
        return ["-mcpu=native"]
    return [f"-march={arch}", f"-mtune={arch}"]


def build_target(compiler: str, src_name: str, stem: str, arch: str = "native") -> Path:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    ext = shared_lib_ext()
    src = NATIVE_DIR / src_name
    out = BUILD_DIR / f"{stem}{ext}"
    cmd = [
        compiler,
        "-std=c++20",
        "-O3",
        *_arch_flags(compiler, arch),
        "-ffp-contract=fast",
        "-fno-math-errno",
        "-fno-exceptions",
        "-fno-rtti",
        "-Wall",
        "-Wextra",
        "-Wno-unused-function",
    ]
    if sys.platform == "win32":
        cmd.extend(["-static", "-shared"])
    else:
        cmd.extend(["-fPIC", "-shared", "-pthread"])
    cmd.extend(["-o", str(out), str(src), "-lm"])

    t0 = time.perf_counter()
    print(f"[build] {src_name} -> native/build/{out.name} ({Path(compiler).name}, arch={arch})")
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    dt = time.perf_counter() - t0
    if proc.returncode != 0:
        raise RuntimeError(f"Compilation failed for {src_name} (rc={proc.returncode}):\n{proc.stderr[:1200]}")
    size_kb = out.stat().st_size / 1024.0
    print(f"[build] OK: {out.name} ({size_kb:.1f} KB) in {dt:.2f}s")
    return out


def build_all(compiler: str, arch: str = "native", only_turbo: bool = False) -> list[Path]:
    built: list[Path] = []
    # 1. pcb_turbo.cpp compiles on ALL OSes and ALL CPUs (AVX-512 when available, scalar fallback otherwise)
    built.append(build_target(compiler, "pcb_turbo.cpp", "pcb_turbo", arch=arch))
    if only_turbo:
        return built
    # 2. pcb_placer_turbo.cpp requires x86-64 AVX-512; skip gracefully on non-AVX512 hosts
    try:
        built.append(build_target(compiler, "pcb_placer_turbo.cpp", "pcb_placer_turbo", arch=arch))
    except RuntimeError as exc:
        print(f"[build] WARN: skipped pcb_placer_turbo (requires x86-64 AVX-512): {str(exc).splitlines()[0]}", file=sys.stderr)
    return built


def main() -> int:
    ap = argparse.ArgumentParser(description="Build C++20 cross-platform native PCB compute engines.")
    ap.add_argument("--compiler", default=None, help="Override compiler binary (default: auto clang++/g++)")
    ap.add_argument("--arch", default="native", help="Target microarchitecture (default: native; e.g. x86-64, znver4)")
    ap.add_argument("--only-turbo", action="store_true", help="Build only pcb_turbo (skip AVX-512 placer)")
    args = ap.parse_args()
    cxx = find_compiler(args.compiler)
    build_all(cxx, arch=args.arch, only_turbo=args.only_turbo)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
