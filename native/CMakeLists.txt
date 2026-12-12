cmake_minimum_required(VERSION 3.20)
project(jlc_xray_guard_native LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

set(TURBO_ARCH "native" CACHE STRING "Target CPU microarchitecture for -march/-mtune (e.g. native, znver4, x86-64-v4)")

set(TURBO_FLAGS
    -O3
    -march=${TURBO_ARCH}
    -mtune=${TURBO_ARCH}
    -ffp-contract=fast
    -fno-math-errno
    -fno-exceptions
    -fno-rtti
    -Wall
    -Wextra
)

add_library(pcb_turbo SHARED pcb_turbo.cpp)
target_compile_options(pcb_turbo PRIVATE ${TURBO_FLAGS})
if(MINGW)
    target_link_options(pcb_turbo PRIVATE -static)
endif()
set_target_properties(pcb_turbo PROPERTIES PREFIX "" OUTPUT_NAME "pcb_turbo")

add_library(pcb_placer_turbo SHARED pcb_placer_turbo.cpp)
target_compile_options(pcb_placer_turbo PRIVATE ${TURBO_FLAGS})
if(MINGW)
    target_link_options(pcb_placer_turbo PRIVATE -static)
endif()
set_target_properties(pcb_placer_turbo PROPERTIES PREFIX "" OUTPUT_NAME "pcb_placer_turbo")
