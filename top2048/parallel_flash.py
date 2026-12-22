"""Flash et EEPROM parallèles utilisant la commande de lecture USB 0x27."""

import re
import time
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from .catalog import DIP32_FLASH_ALIASES
from .p27 import (
    P27_ADDRESS_PINS, PARALLEL_READ_IDLE_PINS, address_commands, controller, packet, parallel_session,
    read_parallel, read_parallel_blocks, summarize_parallel_read,
)
from .serial_eeprom import SERIAL_VCC_MV
from .topwin_metadata import (
    EEPROM28_READ_ALIASES, EXTRACTED, RAW_TABLES, amd_capacity_conflict, eeprom28_geometry, recovered_profile,
)
from .usb_transport import BulkConnection, ProgrammerError, WriteNotStarted

ALGORITHMS = {
    "PI28F": {"vcc"},
    "AT49F": {"vcc", "tmp", "era"},
    "AT29CX": {"vcc"},
    "AT29C256": set(),
    "AMD29f040": {"vcc", "upr"},
    "SST27SF": {"vcc"},
    "SST29XF": set(),
    "SST29EE": {"vcc"},
    "V29C51004": set(),
    "MX29F": set(),
    "PI28F001": set(),
    "SST28VF040": {"vcc"},
    "PW27": set(),
}
EXTENDED_READ_PROFILES = {
    "MX29F": {
        ("MACRONIX", "MX29F010", 1, 5000), ("MACRONIX", "MX29F001T/B", 1, 5000),
        ("MACRONIX", "MX29F020", 2, 5000), ("MACRONIX", "MX29F002T/B", 2, 5000),
        ("MACRONIX", "MX29F040", 3, 5000), ("MACRONIX", "MX29F004T/B", 3, 5000),
    },
    "PI28F001": {("INTEL", "28F001BX-T", 1, 5000), ("INTEL", "28F001BX-B", 2, 5000)},
    "SST28VF040": {("SST", "SST28SF040A", 6, 5000), ("SST", "SST28VF040A", 6, 3300)},
    # W27E512 shares /OE and VPP. The larger Winbond parts have a separate
    # VPP input with a specified read voltage close to VCC.
    "PW27": {("WINBOND", "W27E512", 1, 5000)},
}
FLASH_ADDRESS_PINS = (*P27_ADDRESS_PINS[:10], 5)
FLASH_WE = 35
FLASH_IDLE_PINS = bytes((0x08, 0x1A, 0x08, 0x1C, 0x08, FLASH_WE))
BYTE_PROGRAM = (b"\x29\xaa", b"\x2a\x55", b"\x29\xa0")
CHIP_ERASE = (b"\x29\xaa", b"\x2a\x55", b"\x29\x80", b"\x29\xaa", b"\x2a\x55", b"\x29\x10")
BYTE_PROGRAM_SECONDS = 0.001
SST39_SECTOR_SIZE = 4096
SST27_READ_PROFILES = {"SST27SF256": 1, "SST27SF512": 2, "SST27SF010": 3, "SST27SF020": 4}
# Exact DIP32 references with the short AMD byte-program command addresses.
AMD_PROGRAM_PROFILES = {
    ("AM29F010B", 3, 5000), ("AM29F020B", 4, 5000), ("AM29F040B", 5, 5000),
    ("AM29LV010B", 3, 3300), ("AM29LV020B", 4, 3300), ("AM29LV040B", 5, 3300),
}
SST39_PROGRAM_PROFILES = {
    ("SST39SF512", 2, 5000), ("SST39SF010", 3, 5000),
    ("SST39SF020", 4, 5000), ("SST39SF040", 5, 5000),
    *((f"SST39{series}{density}", profile, 3300)
      for series in ("LF", "VF")
      for profile, density in enumerate(("512", "010", "020", "040"), start=6)),
}
DIP32_FLASH_PROFILES = frozenset(DIP32_FLASH_ALIASES.values())


def has_dip32_flash_pinout(device):
    return (device.manufacturer, device.reference, device.algorithm, device.profile) in DIP32_FLASH_PROFILES


def parallel_eeprom_reader(path, device):
    if algorithm := EEPROM28_READ_ALIASES.get(device.algorithm):
        reference = RAW_TABLES["tables"][algorithm]["profiles"].get(str(device.profile))
        if device.parameters or reference is None or (profile := eeprom28_geometry(device, reference)) is None:
            return None
    else:
        profile = recovered_profile(device)
        if not profile or "read_bitstream" not in profile:
            return None
    address_bits = profile["address_bits"]
    we = profile["write_enable_contact"]
    # 0x4AC768 routes DIP28 A14 to contact 7. The documented JEDEC32
    # pinout instead has A14 on contact 33. Drive only connected address pins.
    dip28 = address_bits <= 15
    address_pins = (*P27_ADDRESS_PINS[:6], 7) if dip28 else FLASH_ADDRESS_PINS
    idle_pins = bytes((0x08, 26, 0x08, 28, 0x08, we))
    voltage = profile["read_vcc_mv"]
    reader = partial(read_parallel, path, profile, address_pins[:address_bits - 8],
                     fixed_high=(we,), vcc_mv=voltage, idle_pins=idle_pins)
    return profile["capacity_bytes"], voltage, 28 if dip28 else 32, reader


def parallel_flash_reader(path, device):
    profile = EXTRACTED["tables"][device.algorithm]["profiles"].get(str(device.profile))
    if profile is None or any(marker in device.reference for marker in "*@"):
        return None
    if amd_capacity_conflict(device, profile):
        return None
    fields = dict(device.parameters)
    if fields.keys() - ALGORITHMS[device.algorithm]:
        return None
    # SST's #xx,xx suffix is the expected ID, outside the read-array path.
    if device.unknown and (device.algorithm != "SST29XF"
                           or not re.fullmatch(r"#[\da-f]{2},[\da-f]{2}", ",".join(device.unknown), re.I)):
        return None
    vcc = fields.get("vcc", str(profile["topwin_vcc_mv"]))
    if vcc not in tuple(map(str, SERIAL_VCC_MV)):
        return None
    vcc_mv = int(vcc)
    if device.algorithm in EXTENDED_READ_PROFILES:
        identity = (device.manufacturer, device.reference, device.profile, vcc_mv)
        if identity not in EXTENDED_READ_PROFILES[device.algorithm]:
            return None
    at29 = device.algorithm == "AT29CX"
    sst27 = device.algorithm == "SST27SF"
    at29c256 = device.algorithm == "AT29C256"
    if at29:
        # AT29C257 uses a different PLCC wiring. Profile 1 is DIP28.
        if device.manufacturer != "ATMEL" or device.profile not in range(3, 8):
            return None
        part = re.fullmatch(r"AT29(C|LV)(512|010|020|040)A?", device.reference)
        if part is None or vcc_mv != {"C": 5000, "LV": 3300}[part[1]]:
            return None
    if sst27 and (device.manufacturer != "SST" or vcc_mv != 5000
                  or SST27_READ_PROFILES.get(device.reference) != device.profile):
        return None
    if at29c256 and (device.manufacturer, device.reference) != ("ATMEL", "AT29C256"):
        return None
    idle_pins = FLASH_IDLE_PINS if at29 or sst27 or has_dip32_flash_pinout(device) else PARALLEL_READ_IDLE_PINS
    pins, fixed_high = FLASH_ADDRESS_PINS, (FLASH_WE,)
    if at29c256:
        # 0x462760: A0–A14, then VCC contact 34 and /WE contact 7 high.
        pins, fixed_high = FLASH_ADDRESS_PINS[:7], (34, 7)
        idle_pins = b"\x08\x1a\x08\x1c\x08\x07"
    if device.algorithm in EXTENDED_READ_PROFILES:
        idle_pins = FLASH_IDLE_PINS
    if device.algorithm == "PW27":
        # 0x41E720. The DIP28 uses address lines A0–A15 only.
        pins, fixed_high = P27_ADDRESS_PINS[:8], ()
    reader = partial(read_parallel, path, profile, pins, fixed_high=fixed_high,
                     vcc_mv=vcc_mv, select_pulse=device.algorithm == "SST29XF", idle_pins=idle_pins)
    return profile["capacity_bytes"], vcc_mv, reader


def flash_read_cycle_empty(path, device, hold_seconds):
    if not has_dip32_flash_pinout(device) or (config := parallel_flash_reader(path, device)) is None:
        raise ProgrammerError("Diagnostic disponible pour V29C51002T et W29C020 uniquement.")
    _, vcc_mv, reader = config
    contents = reader(hold_seconds=hold_seconds)
    return {
        "device": device.label, "algorithm": device.algorithm, "profile": device.profile,
        "vcc_mv": vcc_mv, "zif_empty": True,
        **summarize_parallel_read(contents),
    }


def parallel_flash_writer(path, device, vcc_mv):
    identity = (device.reference, device.profile, vcc_mv)
    if device.algorithm == "AMD29f040" and device.manufacturer == "AMD" and identity in AMD_PROGRAM_PROFILES:
        sector_size = None
    elif device.algorithm == "SST29XF" and device.manufacturer == "SST" and identity in SST39_PROGRAM_PROFILES:
        sector_size = SST39_SECTOR_SIZE
    else:
        return None
    fields = EXTRACTED["tables"][device.algorithm]["profiles"][str(device.profile)]
    return ParallelFlashDriver(path, fields, vcc_mv, sector_size, device.algorithm == "SST29XF")


@dataclass(frozen=True)
class ParallelFlashSession:
    connection: BulkConnection
    fields: dict
    sector_size: int | None
    select_pulse: bool

    def read(self):
        return read_parallel_blocks(
            self.connection, self.fields, FLASH_ADDRESS_PINS, fixed_high=(FLASH_WE,),
            select_pulse=self.select_pulse,
        )

    def check_before_write(self, previous, data):
        if self.sector_size is not None:
            blank_sector = bytes((0xFF,)) * self.sector_size
            for start in range(0, len(previous), self.sector_size):
                end = start + self.sector_size
                sector = previous[start:end]
                if sector != data[start:end] and sector != blank_sector:
                    raise WriteNotStarted(
                        f"Le secteur à l'adresse 0x{start:X} doit être entièrement vierge. "
                        "La programmation n'a pas démarré."
                    )
            return
        for address, (old, new) in enumerate(zip(previous, data, strict=True)):
            if old & new != new:
                raise WriteNotStarted(
                    f"Effacement nécessaire à l'adresse 0x{address:X} "
                    f"(lu 0x{old:02X}, demandé 0x{new:02X}). La programmation n'a pas démarré."
                )

    def begin_command_cycle(self):
        self.connection.send(packet(b"\x08\x1c", b"\x08\x1a", bytes((0x08, FLASH_WE)),
                                    controller(0x19, 0x0F),
                                    *address_commands(0, self.fields, FLASH_ADDRESS_PINS),
                                    b"\x09\x1a"))

    def erase(self):
        self.begin_command_cycle()
        # 0x51EA1C (AMD) and 0x492F28 (SST): erase the complete array.
        if self.select_pulse:
            self.connection.send(packet(*CHIP_ERASE, b"\x1c" * 21))
            time.sleep(1)
        else:
            self.connection.send(packet(*CHIP_ERASE, b"\x1c"))
            for _ in range(29):
                self.connection.send(b"\x1c")
            # The Am29F040B maximum excludes internal preprogramming time.
            time.sleep(120)

    def write(self, data):
        if len(data) != self.fields["capacity_bytes"]:
            raise WriteNotStarted("Taille du fichier incompatible avec le profil de la Flash.")
        previous = self.read()
        self.check_before_write(previous, data)
        if previous == data:
            return

        # 0x51EC38 and 0x49314C. /OE high, /CE low, /WE idle high before the FPGA pulses.
        self.begin_command_cycle()
        for address, (old, value) in enumerate(zip(previous, data, strict=True)):
            if old == value:
                continue
            commands = address_commands(address, self.fields, FLASH_ADDRESS_PINS)
            self.connection.send(packet(
                *BYTE_PROGRAM, *commands, bytes((0x08, FLASH_WE)),
                bytes((0x12, value)), b"\x2b", bytes(3),
            ))
            time.sleep(BYTE_PROGRAM_SECONDS)


@dataclass(frozen=True)
class ParallelFlashDriver:
    path: Path
    fields: dict
    vcc_mv: int
    sector_size: int | None
    select_pulse: bool

    @contextmanager
    def open(self, profile):
        with parallel_session(self.path, self.fields, self.vcc_mv, idle_pins=FLASH_IDLE_PINS) as connection:
            yield ParallelFlashSession(connection, self.fields, self.sector_size, self.select_pulse)
