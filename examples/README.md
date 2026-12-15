# Public Sanitized EasyEDA Pro (`.eprj3`) Test Fixtures

All projects in this directory have been sanitized with `tools/sanitize_project.py` (personal account UUIDs and user headers removed) and can be opened directly in EasyEDA Pro `v4.1.70+` or audited offline via `jlc-xray-guard`.

| Directory | Description | Size / Layers | Components / Nets | Expected `audit` Result |
| :--- | :--- | :--- | :---: | :--- |
| `buck_40v3a_module/` | 40V/3A synchronous buck power stage reference module | 27.0 × 18.4 mm · L1 placement | 16 / 8 | `PASS` (exit `0`) |
| `esc_single_40x40/` | Legacy 40×40 mm single-channel BLDC ESC | 40.0 × 40.0 mm · 4 layers | 55 / 46 | `FAIL` (exit `2`, 221 errors / 112 warnings across clearance, narrow trace, via-in-pad, non-octilinear, unconnected net, 90° bends, acute traps & unpoured outlines) |
| `esc_4in1_6layer_65x65/` | High-density 6-layer 4-in-1 BLDC ESC (4 replicated channels) | 65.0 × 65.0 mm · 6 layers | 255 / 161 | `PASS` with `--allow-diff U_M*.9` (or `U_M1.9` / `U_M?.9`; exit `0`, 411/412 pins strictly identical) |
| `fault_injection_demo/` | Deterministically mutated copy of `esc_4in1_6layer_65x65` (CH2 `R_GH2U.2` miswired to `GND` + L1 90° bend at `[25.4, 63.5]`) | 65.0 × 65.0 mm · 6 layers | 255 / 161 | `FAIL` (exit `2`, catches both `GEOM-ORTHO-90` and `ISO-6HOP`) |

To regenerate `fault_injection_demo/` cleanly at any time:
```bash
python tools/generate_faulty_fixture.py
```
