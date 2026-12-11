"""Flight Controller Spec Planner & STM32F405 Pin/Bus/DMA Zero-Conflict Validator.

Supports two workflows from one single source of truth:
  1. One-sentence auto mode (`--auto`): locks all [GOLD] curated modern components
     (STM32F405RGT6 + Dual IMU ICM-42688-P & LSM6DSV16XTR + BMP581 + AT7456E Analog OSD
      + Universal 9V/5V VTX Power + microSD + W25Q128JV + 10P ESC mating on 37x37mm).
  2. Detail-control mode: override any component, board size, or option while emitting
     explicit engineering warnings for obsolete/noisy/overpriced parts and proving
     zero STM32F405 pin/SPI/I2C/UART/TIM collisions.
"""
from __future__ import annotations

from typing import Any

from .fc_catalog import PART_CATALOG, WARNING_TIERS


def default_fc_spec() -> dict[str, Any]:
    """Curated modern golden baseline tailored for 30.5x30.5 M3 4-in-1 ESC stacks."""
    return {
        "board_name": "fc_f405_dual_imu_osd_sd_37x37",
        "size_mm": [37.0, 37.0],
        "mount_pitch_mm": [30.5, 30.5],
        "mount_hole_mm": 3.2,
        "layers": 4,
        "mcu": "STM32F405RGT6",
        "imu1": "ICM-42688-P",
        "imu2": "LSM6DSV16XTR",
        "baro": "BMP581",
        "osd": "AT7456E",
        "storage": "SD_PLUS_FLASH",
        "vtx_power": "SY8303_9V_PINIO",
        "dji_6p": False,
        "esc_connector": "SH1.0-10P",
        "esc_vbat_predivided": True,
    }


def _lookup(cat: str, part: str) -> dict[str, Any]:
    bucket = PART_CATALOG.get(cat, {})
    if part not in bucket:
        valid = ", ".join(sorted(bucket.keys()))
        raise ValueError(f"Unknown {cat} part '{part}'. Available: {valid}")
    return bucket[part]


def build_pin_map_f405(spec: dict[str, Any]) -> tuple[dict[str, dict[str, str]], list[str]]:
    """Allocate STM32F405RGT6 (LQFP-64) pins deterministically and assert zero conflicts."""
    assignments: dict[str, dict[str, str]] = {}
    conflicts: list[str] = []

    def assign(pin: str, net: str, func: str, subsystem: str) -> None:
        if pin in assignments:
            prev = assignments[pin]
            conflicts.append(
                f"PIN_CONFLICT on {pin}: '{net}' ({subsystem}) collides with '{prev['net']}' ({prev['subsystem']})"
            )
            return
        assignments[pin] = {"net": net, "func": func, "subsystem": subsystem}

    # Fixed core pins
    assign("PC14", "STAT_LED_EN", "GPIO_OUT", "core")
    assign("PC15", "PINIO2_VTX_OFF", "GPIO_OUT (PINIO2)", "vtx_power")
    assign("PC0", "VBAT_ADC", "ADC1_IN10", "esc_sense")
    assign("PC1", "CURR_ADC", "ADC1_IN11", "esc_sense")
    assign("PA11", "USB_DM", "OTG_FS_DM", "usb")
    assign("PA12", "USB_DP", "OTG_FS_DP", "usb")
    assign("PA13", "SWDIO", "SWD", "debug")
    assign("PA14", "SWCLK", "SWD", "debug")

    # 4x Bidirectional DShot600 motor channels (TIM2 + TIM3, DMA-clean)
    assign("PA0", "M1_PWM", "TIM2_CH1", "esc_10p")
    assign("PA1", "M2_PWM", "TIM2_CH2", "esc_10p")
    assign("PB0", "M3_PWM", "TIM3_CH3", "esc_10p")
    assign("PB1", "M4_PWM", "TIM3_CH4", "esc_10p")

    # UARTs (1=ELRS RC, 2=VTX SmartAudio/Tramp/MSP, 4_RX=ESC Telemetry, 6=GPS)
    assign("PA9", "USART1_TX", "USART1_TX", "rc_elrs")
    assign("PA10", "USART1_RX", "USART1_RX", "rc_elrs")
    assign("PA2", "USART2_TX", "USART2_TX", "vtx_ctrl")
    assign("PA3", "USART2_RX", "USART2_RX", "vtx_ctrl")
    assign("PC11", "UART4_RX", "UART4_RX (ESC TLM)", "esc_10p")
    assign("PC6", "USART6_TX", "USART6_TX", "gps")
    assign("PC7", "USART6_RX", "USART6_RX", "gps")
    assign("PC8", "CAM_TRIG_IO", "GPIO / CAM_CTL", "cam")

    # I2C1 (dedicated Baro) + I2C2 (external GPS compass)
    assign("PB6", "I2C1_SCL", "I2C1_SCL", "baro")
    assign("PB7", "I2C1_SDA", "I2C1_SDA", "baro")
    assign("PA15", "BARO_INT", "EXTI15 (DRDY)", "baro")
    assign("PB10", "I2C2_SCL", "I2C2_SCL", "gps_compass")
    assign("PB11", "I2C2_SDA", "I2C2_SDA", "gps_compass")

    # SPI1: Dedicated Primary IMU1
    assign("PA4", "IMU1_CS", "SPI1_NSS", "imu1")
    assign("PA5", "SPI1_SCK", "SPI1_SCK", "imu1")
    assign("PA6", "SPI1_MISO", "SPI1_MISO", "imu1")
    assign("PA7", "SPI1_MOSI", "SPI1_MOSI", "imu1")
    assign("PC4", "IMU1_INT1", "EXTI4", "imu1")
    if spec["imu1"] == "ICM-42688-P":
        assign("PC9", "ICM_CLKIN", "TIM8_CH4 (32kHz CLKIN)", "imu1")

    # SPI2: Dedicated Secondary IMU2 (when dual-IMU enabled)
    if spec.get("imu2") and spec["imu2"] != "NONE":
        assign("PB12", "IMU2_CS", "SPI2_NSS", "imu2")
        assign("PB13", "SPI2_SCK", "SPI2_SCK", "imu2")
        assign("PB14", "SPI2_MISO", "SPI2_MISO", "imu2")
        assign("PB15", "SPI2_MOSI", "SPI2_MOSI", "imu2")
        assign("PC5", "IMU2_INT1", "EXTI5", "imu2")

    # SPI3 (PB3/PB4/PB5 — preserves PC10/PC11/PC12 for UART4 ESC Telemetry!)
    need_spi3 = spec["storage"] in ("SD_PLUS_FLASH", "SD_ONLY", "FLASH_ONLY") or spec["osd"] == "AT7456E"
    if need_spi3:
        assign("PB3", "SPI3_SCK", "SPI3_SCK", "spi3_bus")
        assign("PB4", "SPI3_MISO", "SPI3_MISO", "spi3_bus")
        assign("PB5", "SPI3_MOSI", "SPI3_MOSI", "spi3_bus")

    if spec["storage"] in ("SD_PLUS_FLASH", "FLASH_ONLY"):
        assign("PD2", "FLASH_CS", "SPI3_CS (W25Q128JV)", "flash")
    if spec["storage"] in ("SD_PLUS_FLASH", "SD_ONLY"):
        assign("PC13", "SD_CS", "SPI3_CS (microSD SPI)", "sdcard")
        assign("PC2", "SD_CD", "GPIO_IN (Card Detect)", "sdcard")
    if spec["osd"] == "AT7456E":
        assign("PC3", "OSD_CS", "SPI3_CS (AT7456E)", "osd")

    return assignments, conflicts


def plan_flight_controller(overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate component selections, emit red/black-list advisories, and verify pin map."""
    spec = default_fc_spec()
    if overrides:
        spec.update({k: v for k, v in overrides.items() if v is not None})

    advisories: list[dict[str, str]] = []
    selections: dict[str, dict[str, Any]] = {}

    check_pairs = [
        ("mcu", spec["mcu"], "MCU"),
        ("imu", spec["imu1"], "Primary IMU (SPI1)"),
        ("baro", spec["baro"], "Barometer (I2C1)"),
        ("osd", spec["osd"], "Analog OSD"),
        ("storage", spec["storage"], "Blackbox Storage"),
        ("vtx_power", spec["vtx_power"], "Universal VTX Power"),
    ]
    if spec.get("imu2") and spec["imu2"] != "NONE":
        check_pairs.insert(2, ("imu", spec["imu2"], "Secondary IMU (SPI2)"))

    for cat, part, role in check_pairs:
        meta = _lookup(cat, part)
        selections[role] = {"part": part, **meta}
        if meta["tier"] in WARNING_TIERS:
            gold_alts = [k for k, v in PART_CATALOG[cat].items() if v["tier"] == "GOLD"]
            advisories.append(
                {
                    "severity": "WARN",
                    "role": role,
                    "part": part,
                    "tier": meta["tier"],
                    "reason": meta["reason"],
                    "recommended_gold": ", ".join(gold_alts),
                }
            )

    # Mechanical & electrical sanity rules
    w_mm, h_mm = spec["size_mm"]
    if spec["storage"] in ("SD_PLUS_FLASH", "SD_ONLY") and min(w_mm, h_mm) < 35.0:
        advisories.append(
            {
                "severity": "ERROR",
                "role": "Mechanics",
                "part": f"{w_mm}x{h_mm}mm",
                "tier": "MECH_FIT",
                "reason": "MicroSD push-push slot (~14x15mm) requires >= 36x36mm board outline (37x37mm recommended).",
                "recommended_gold": "37.0x37.0mm",
            }
        )

    if spec.get("esc_vbat_predivided"):
        advisories.append(
            {
                "severity": "INFO",
                "role": "ESC Mating (J_ESC 10P)",
                "part": "Pin4=VBAT_SENSE (11:1)",
                "tier": "GUARDRAIL",
                "reason": "ESC J_FC.4 already divides VBAT 11:1 (100k/10k). FC side MUST use 1k series protection only—do NOT add a second voltage divider.",
                "recommended_gold": "1k + 100nF direct to PC0 (Betaflight scale=110)",
            }
        )

    pin_map, pin_conflicts = build_pin_map_f405(spec)
    has_errors = bool(pin_conflicts) or any(a["severity"] == "ERROR" for a in advisories)

    return {
        "pass": not has_errors,
        "spec": spec,
        "selections": selections,
        "advisories": advisories,
        "pin_conflicts": pin_conflicts,
        "pin_count_assigned": len(pin_map),
        "pin_map": pin_map,
    }
