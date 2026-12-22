"""Lecture seule des SRAM non volatiles Dallas au brochage DIP vérifié."""

import time
from functools import partial

from .p27 import parallel_session, read_parallel_blocks
from .topwin_metadata import recovered_profile

# Famille DSRAM. Le catalogue contient aussi des variantes dont le brochage
# ou l'identité exacte reste à vérifier.
DALLAS_PARTS = {
    "DS1220AB 2K": 1, "DS1220AD 2K": 1,
    "DS1225AB": 2, "DS1225AD": 2,
    "DS1230AB": 4, "DS1230Y": 4,
    "DS1245Y 128K": 6, "DS1250Y 512K": 8,
}
# Bits d'adresse, nombre de broches, contacts logiques de VCC et /WE.
DALLAS_GEOMETRY = {
    1: (11, 24, 32, 29),
    2: (13, 28, 34, 33),
    4: (15, 28, 34, 33),
    6: (17, 32, 36, 33),
    8: (19, 32, 36, 33),
}
# 0x4607AC sélectionne ces contacts pour A8 et les adresses supérieures.
DALLAS_ADDRESS_PINS = (31, 30, 27, 29, 8, 32, 7, 35, 6, 34, 5)


def read_dallas(path, profile, address_pins, write_enable):
    # Désactiver /CE, /OE et /WE avant l'application de VCC.
    idle_pins = bytes((0x08, 26, 0x08, 28, 0x08, write_enable))
    with parallel_session(path, profile, vcc_mv=5000, idle_pins=idle_pins) as connection:
        # Laisser le superviseur de l'alimentation sortir de la rétention.
        time.sleep(0.125)
        contents = read_parallel_blocks(connection, profile, address_pins, fixed_high=(write_enable,))
        connection.send(b"\x08\x1a\x08\x1c")
        return contents


def dallas_sram_reader(path, device):
    if device.algorithm != "DSRAM" or device.manufacturer != "DALLAS" or device.parameters or device.unknown:
        return None
    expected_profile = DALLAS_PARTS.get(" ".join(device.reference.split()))
    if expected_profile is None or device.profile != expected_profile:
        return None
    address_bits, pins, vcc, we = DALLAS_GEOMETRY[expected_profile]
    capacity = 1 << address_bits
    mask = 0xFFFFFFFF ^ (capacity - 1)
    fields = (recovered_profile(device) or {}).get("raw_fields", {})
    # 0x45F9A0 fournit la dernière adresse, le masque d'adresses, VCC et /WE.
    if tuple(fields.get(field) for field in ("0x334", "0x33C", "0x340", "0x342")) != (
        capacity - 1, mask, vcc, we,
    ):
        return None
    profile = {"capacity_bytes": capacity, "address_or_mask": mask, "vcc_contact": vcc}
    read_chip = partial(read_dallas, path, profile, DALLAS_ADDRESS_PINS[:address_bits - 8], we)
    return capacity, pins, read_chip
