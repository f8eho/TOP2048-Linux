"""Opérations P2816 reconstruites à partir de TopWin En 2.52."""

import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .p27 import (
    P27_ADDRESS_PINS, READ_SETTLE_SECONDS, address_commands, controller,
    packet, parallel_session, read_parallel, read_parallel_blocks,
)
from .topwin_metadata import EXTRACTED
from .usb_transport import BulkConnection, ProgrammerError


P2816_PROFILES = {
    int(number): {
        "capacity_bytes": profile["raw_fields"]["0x33C"] + 1,
        "address_or_mask": profile["raw_fields"]["0x344"],
        "vcc_contact": profile["raw_fields"]["0x348"],
        "we_contact": profile["raw_fields"]["0x34A"],
        "vpp_mv": profile["raw_fields"]["0x350"],
    }
    for number, profile in EXTRACTED["tables"]["P2816"]["profiles"].items()
}
# 0x42C6FC. Bit 14 follows bit 13 on the socket, and 0x22/0x21 stay high.
P2816_ADDRESS_PINS = (*P27_ADDRESS_PINS[:6], 7)
P2816_FIXED_HIGH = (0x22, 0x21)
BYTE_WRITE_SECONDS = 0.020


def supports_write(fields):
    return fields["vpp_mv"] == 0 and fields["we_contact"] in (29, 33)


def read_p2816(path, profile_number):
    profile = P2816_PROFILES.get(profile_number)
    if profile is None:
        raise ProgrammerError(f"Profil P2816 {profile_number} inconnu.")
    return read_parallel(path, profile, P2816_ADDRESS_PINS, fixed_high=P2816_FIXED_HIGH)


@dataclass(frozen=True)
class P2816Session:
    connection: BulkConnection
    fields: dict

    def read(self):
        return read_parallel_blocks(
            self.connection, self.fields, P2816_ADDRESS_PINS, fixed_high=P2816_FIXED_HIGH,
        )

    def write(self, data):
        if not supports_write(self.fields) or len(data) != self.fields["capacity_bytes"]:
            raise ProgrammerError("Profil d'écriture P2816 à 5 V ou taille du fichier incorrecte.")
        we = self.fields["we_contact"]
        address_tail = tuple(bytes((0x08, pin)) for pin in P2816_FIXED_HIGH)
        time.sleep(READ_SETTLE_SECONDS)
        self.connection.send(controller(0x19, 0x0F))
        for address, value in enumerate(data):
            # 0x42C830: put the byte on the bus, then pulse /WE with /CE low.
            self.connection.send(packet(
                *address_commands(address, self.fields, P2816_ADDRESS_PINS), *address_tail,
                bytes((0x12, value)), b"\x08\x1c", b"\x09\x1a",
                bytes((0x09, we)), bytes((0x08, we)), b"\x08\x1a", b"\x09\x1c",
            ))
            time.sleep(BYTE_WRITE_SECONDS)


@dataclass(frozen=True)
class P2816Driver:
    path: Path
    number: int

    @contextmanager
    def open(self, profile):
        fields = P2816_PROFILES[self.number]
        if not supports_write(fields):
            raise ProgrammerError("Profil P2816 réservé à la lecture.")
        idle = bytes((0x08, 0x1A, 0x08, 0x1C, 0x08, fields["we_contact"]))
        with parallel_session(self.path, fields, idle_pins=idle) as connection:
            yield P2816Session(connection, fields)
