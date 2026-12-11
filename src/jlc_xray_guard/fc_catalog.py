"""Curated Flight Controller Component Catalog with Engineering Tier & Pitfall Tags.

Pure Python data module (zero dependencies, trivial to edit as silicon or pricing changes).
Tier tags:
  - GOLD   : Recommended modern default (optimal noise floor, pricing, firmware support)
  - ALT    : Valid alternative for specific budgets or form factors
  - LEGACY : Obsolete or EOL architecture (high counterfeit risk or weak peripheral count)
  - NOISE  : High sensor noise floor / thermal drift warning
  - PRICEY : Technically solid but poor cost-performance for typical builds
"""
from __future__ import annotations

from typing import Any

PART_CATALOG: dict[str, dict[str, dict[str, Any]]] = {
    "mcu": {
        "STM32F405RGT6": {
            "tier": "GOLD",
            "lcsc": "C15742",
            "pkg": "LQFP-64",
            "firmware": "Betaflight / INAV / ArduPilot (full native)",
            "reason": "Best cost-performance balance; 3 independent SPI + 2 I2C + 4+ UARTs with mature DMA mapping.",
        },
        "AT32F435RGT7": {
            "tier": "ALT",
            "lcsc": "C2990910",
            "pkg": "LQFP-64",
            "firmware": "Betaflight 4.5+ / INAV 7+",
            "reason": "288 MHz high clock and lower BOM cost; check custom target availability for ArduPilot.",
        },
        "STM32H743VIT6": {
            "tier": "PRICEY",
            "lcsc": "C129534",
            "pkg": "LQFP-100",
            "firmware": "Betaflight / INAV / ArduPilot",
            "reason": "High unit price and large 100-pin footprint; only justified for heavy ArduPilot/dual-CAN payloads.",
        },
        "STM32F411CEU6": {
            "tier": "LEGACY",
            "lcsc": "C94355",
            "pkg": "UFQFPN-48",
            "firmware": "Betaflight (deprecated for new features)",
            "reason": "Only 2 hardware UARTs and tight flash ceiling; avoid for new multi-peripheral designs.",
        },
    },
    "imu": {
        "ICM-42688-P": {
            "tier": "GOLD",
            "lcsc": "C1850418",
            "pkg": "LGA-14(3x2.5)",
            "bus": "SPI",
            "firmware": "Betaflight / INAV / ArduPilot",
            "reason": "Mainstream ultra-low-noise primary gyro; pair with dedicated low-noise 3.3V LDO and 32kHz CLKIN.",
        },
        "LSM6DSV16XTR": {
            "tier": "GOLD",
            "lcsc": "C5267406",
            "pkg": "LGA-14(3x2.5)",
            "bus": "SPI",
            "firmware": "Betaflight 4.5+ / INAV 9.1+ / ArduPilot",
            "reason": "Genuine ST new-gen IMU: low cost, low power (~0.65mA), high shock immunity; ideal solo or dual-IMU partner. Note ST datasheet: Pin10(OCS_Aux)->VDDIO, Pin11(SDO_Aux)=NC.",
        },
        "BMI270": {
            "tier": "ALT",
            "lcsc": "C2655143",
            "pkg": "LGA-14(3x2.5)",
            "bus": "SPI",
            "firmware": "Betaflight / INAV / ArduPilot",
            "reason": "Rugged and inexpensive, but lower native gyro ODR ceiling (3.2kHz) than ICM-42688-P / LSM6DSV16X.",
        },
        "MPU6000": {
            "tier": "LEGACY",
            "lcsc": "",
            "pkg": "QFN-24(4x4)",
            "bus": "SPI",
            "firmware": "Legacy targets",
            "reason": "End-of-life (EOL); market flooded with remarked/fake chips at inflated prices. Do not design into new boards.",
        },
        "MPU6050": {
            "tier": "LEGACY",
            "lcsc": "C24112",
            "pkg": "QFN-24(4x4)",
            "bus": "I2C",
            "firmware": "Legacy only",
            "reason": "I2C-only bottleneck, high noise floor, poor vibration immunity. Obsolete for flight controllers.",
        },
    },
    "baro": {
        "BMP581": {
            "tier": "GOLD",
            "lcsc": "C5362283",
            "pkg": "LGA-10(2x2)",
            "bus": "I2C",
            "firmware": "Betaflight / INAV / ArduPilot",
            "reason": "Newest Bosch barometer with <2cm relative altitude noise; add 10R VDD inrush resistor per datasheet p.13.",
        },
        "DPS310": {
            "tier": "ALT",
            "lcsc": "C2682619",
            "pkg": "LGA-8",
            "bus": "I2C",
            "firmware": "Betaflight / INAV / ArduPilot",
            "reason": "Good accuracy when genuine plastic-package Infineon silicon; beware metal-can clones lacking factory calibration.",
        },
        "SPL06-001": {
            "tier": "NOISE",
            "lcsc": "C2684498",
            "pkg": "LGA-8",
            "bus": "I2C",
            "firmware": "Betaflight / INAV / ArduPilot",
            "reason": "Higher raw noise floor than BMP581; budget fallback only.",
        },
        "BMP280": {
            "tier": "LEGACY",
            "lcsc": "C83291",
            "pkg": "LGA-8",
            "bus": "I2C",
            "firmware": "Legacy",
            "reason": "High noise (~0.5m jitter), thermal drift, and heavy cloning. Prefer BMP581 for new designs.",
        },
        "MS5611": {
            "tier": "PRICEY",
            "lcsc": "C111194",
            "pkg": "LGA-8",
            "bus": "I2C/SPI",
            "firmware": "Betaflight / INAV / ArduPilot",
            "reason": "Proven precision but significantly more expensive than BMP581 with larger footprint.",
        },
    },
    "osd": {
        "AT7456E": {
            "tier": "GOLD",
            "lcsc": "C82351",
            "pkg": "HTSSOP-28-EP",
            "bus": "SPI",
            "firmware": "Betaflight / INAV / ArduPilot (MAX7456 compatible)",
            "reason": "Standard analog CVBS OSD generator; requires 5V (+-5%), 27MHz crystal (C9008), and 75R video matching (C25133).",
        },
        "NONE": {
            "tier": "ALT",
            "lcsc": "",
            "pkg": "N/A",
            "bus": "NONE",
            "firmware": "Digital/Telemetry only",
            "reason": "Omit analog OSD chip when flying strictly without analog video overlay.",
        },
    },
    "storage": {
        "SD_PLUS_FLASH": {
            "tier": "GOLD",
            "lcsc": "C91145 + C113767",
            "pkg": "TF-01A + SOIC-8",
            "bus": "SPI3",
            "firmware": "Betaflight / INAV / ArduPilot",
            "reason": "MicroSD (SPI mode, preserves UART4/5 for ESC telemetry) + W25Q128JV 16MB onboard flash with independent CS.",
        },
        "SD_ONLY": {
            "tier": "ALT",
            "lcsc": "C91145",
            "pkg": "TF-01A",
            "bus": "SPI3",
            "firmware": "Betaflight / INAV / ArduPilot",
            "reason": "Push-push microSD card slot only (long-duration logging up to 32GB in SPI mode).",
        },
        "FLASH_ONLY": {
            "tier": "ALT",
            "lcsc": "C113767",
            "pkg": "SOIC-8",
            "bus": "SPI3",
            "firmware": "Betaflight / INAV / ArduPilot",
            "reason": "Compact 16MB NOR flash (W25Q128JV); fits smaller 20x20 boards where SD slot is too large.",
        },
    },
    "vtx_power": {
        "SY8303_9V_PINIO": {
            "tier": "GOLD",
            "lcsc": "C97054 + C20917",
            "pkg": "TSOT-23-8 + SOT-23-3",
            "firmware": "Betaflight PINIO (PC15)",
            "reason": "Universal 9.0V/2A regulated VTX rail (140k/10k) + 5V/3.3V options on J_VTX 8P; works cleanly from both 12V ESC pad and 3S-6S VBAT.",
        },
        "PASSTHROUGH_5V_12V": {
            "tier": "ALT",
            "lcsc": "C20917",
            "pkg": "SOT-23-3",
            "firmware": "Betaflight PINIO (PC15)",
            "reason": "Zero-inductor FC option: routes external 12V/5V from ESC directly through LC filter and PINIO switch.",
        },
    },
}

WARNING_TIERS = {"LEGACY", "NOISE", "PRICEY"}
