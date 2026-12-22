"""Lecture parallèle du code des familles 8051 de TopWin En."""

import re
import time
from functools import partial

from .p27 import BITSTREAM_SHA256, READ_SETTLE_SECONDS, controller, packet
from .serial_eeprom import pin_level, powered_session, settle_serial_supply
from .topwin_metadata import ADDITIONAL_CODE_LIMIT, PHILIPS_CODE_LIMIT, mcs51_package, recovered_profile

BITSTREAM_HASHES = {
    "top2003.bit": BITSTREAM_SHA256,
    "top2003at51plcc44.bit": "f6dda713f02edc13e993d54d2271a38a89d76941a09bb0bcf90cf7f35f07dfd1",
    "p51dip40.bit": "4709bdb75da4b67c9bb945e3159005cc7e9131bb445ae5c4b9c0910412c3ced4",
}
ID_BYTES = re.compile(r"#[0-9a-f]{1,2}(?:,[0-9a-f]{1,2}){1,2}", re.I)
ADDRESS_HIGH = (21, 22, 23, 24, 25, 26)
PHI_PINS = (*ADDRESS_HIGH, 14, 15)
WINBOND_PINS = (*ADDRESS_HIGH, 27, 28, 17)
P89_PINS = (*ADDRESS_HIGH, 10)
SYNCMOS_PINS = (*ADDRESS_HIGH, 27, 28)
SM59264_CAPACITY = 128 * 1024
CODE_ALGORITHMS = frozenset({
    "PHI8758", "P89C51", "W78E516", "SM59264", *PHILIPS_CODE_LIMIT, *ADDITIONAL_CODE_LIMIT,
})


def code_address(address, pins):
    return (bytes((0x10, address & 0xFF)), *(
        pin_level(pin, bool(address & (1 << bit)))
        for bit, pin in enumerate(pins, start=8)
    ))


def read_code_blocks(connection, capacity, pins, ldrom_start=None):
    result = bytearray()
    for offset in range(0, capacity, 256):
        commands = code_address(offset, pins)
        if offset == ldrom_start:
            commands += (pin_level(16, True),)
        connection.send(packet(*commands, b"\x20"))
        result.extend(connection.receive(256))
    return bytes(result)


def read_philips_flash(path, bitstream, algorithm, capacity, vcc_contact):
    # 0x447DA8, 0x48594C and 0x4882DC share A0–A15 and their mode pins.
    ea_contact = 31 if vcc_contact == 40 else 33
    uses_ea_supply = algorithm != "PHI89C51"
    with powered_session(path, bitstream, 5000) as connection:
        connection.send(controller(0x14))
        connection.send(controller(0x16, 20))
        connection.send(pin_level(20, False))
        if algorithm != "PHI89RX2":
            connection.send(packet(*(pin_level(pin, False) for pin in range(1, 41))))
        connection.send(controller(0x1A, 18))
        if uses_ea_supply:
            connection.send(controller(0x1A, 19))
        connection.send(controller(0x17, 19))
        if not uses_ea_supply:
            connection.send(b"\x1c")
        connection.send(controller(0x19, 7))
        connection.send(controller(0x15, vcc_contact))
        connection.send(b"\x1b" + pin_level(vcc_contact, True))
        try:
            connection.send(packet(
                *(pin_level(pin, False) for pin in (27, 17, 11, 10)),
                pin_level(9, True), pin_level(29, False), pin_level(31, True),
                *code_address(0, PHI_PINS), pin_level(30, True),
                pin_level(13, True), pin_level(28, False),
            ))
            if algorithm == "PHI89RX2":
                connection.send(pin_level(16, True))
            if uses_ea_supply:
                # The original uses the auxiliary rail for a 4.5 V EA level.
                connection.send(controller(0x12, 45))
                connection.send(b"\x1b")
            if algorithm == "PHI89NEW":
                connection.send(controller(0x14, ea_contact))
            if algorithm == "PHI89C51":
                connection.send(pin_level(ea_contact, True))
            settle_serial_supply(connection)
            connection.send(pin_level(13, False))
            if algorithm == "PHI89RX2":
                connection.send(controller(0x14, ea_contact))
            connection.send(controller(0x19, 7))
            return read_code_blocks(connection, capacity, PHI_PINS)
        finally:
            if uses_ea_supply:
                connection.send(controller(0x14))


def pin_levels(high=(), low=()):
    return packet(*(pin_level(pin, True) for pin in high), *(pin_level(pin, False) for pin in low))


def prepare_dallas_read(connection, vcc_contact):
    # 0x5396C8 and 0x539B23. This path uses no auxiliary voltage.
    connection.send(pin_levels(low=range(1, 41)))
    connection.send(packet(controller(0x1A, 18), controller(0x17, 19),
                           b"\x1c", controller(0x19, 7), controller(0x15, vcc_contact),
                           b"\x1b", pin_level(vcc_contact, True)))
    connection.send(pin_levels((9, 30, 31), (29, 27, 28, 16, 17)))
    connection.send(packet(*code_address(0, PHI_PINS)))
    connection.send(pin_levels((17,), (13,)))


def prepare_atmel_read(connection, vcc_contact):
    # 0x4DB1CC and 0x4DB5D6. The read handler selects p51dip40.bit.
    connection.send(packet(b"\x1c", controller(0x15, vcc_contact), b"\x1b",
                           pin_level(vcc_contact, True), controller(0x19, 7),
                           controller(0x1A, 18), controller(0x1A, 19), controller(0x17, 19)))
    connection.send(pin_levels((9, 30, 31, 16, 17), (29, 27, 28, 13)))
    connection.send(packet(*code_address(0, PHI_PINS)))


def prepare_syncmos_read(connection, algorithm, vcc_contact):
    # 0x497470 and 0x4997AC start from the same powered mode.
    connection.send(packet(controller(0x1A, 40), controller(0x1A, 18),
                           controller(0x17, 19), controller(0x19, 7)))
    connection.send(pin_levels((30, 29, 10, 11, 12, 13, 14, 15, 31), (16, 17)))
    connection.send(packet(controller(0x15, vcc_contact), b"\x1b", pin_level(vcc_contact, True),
                           pin_level(9, False), pin_level(9, True), b"\x1b"))
    if algorithm == "SM8951":
        connection.send(pin_levels((15, 30), (29, 10, 11, 12)))
    else:
        connection.send(pin_levels((11, 12, 13), (30, 29)))


def prepare_rx2xx_read(connection, vcc_contact):
    # 0x4F4D0C and 0x4F51A0. The selector sets 4.5 V on the EA rail.
    connection.send(packet(controller(0x17, 19), controller(0x19, 7),
                           controller(0x1A, 18), controller(0x1A, 19),
                           controller(0x15, vcc_contact), b"\x1b", pin_level(vcc_contact, True)))
    connection.send(packet(*code_address(0, PHI_PINS)))
    connection.send(pin_levels((30, 13, 16, 29, 9, 31), (28, 27, 17, 11, 10)))
    connection.send(packet(controller(0x12, 45), b"\x1b", controller(0x14, 31),
                           b"\x19", pin_level(29, False)))


def read_winbond_code(path, bitstream, capacity, vcc_contact, vcc_mv):
    # 0x413FA4 clocks 64 bytes with a GPIO strobe and 0x22 per byte.
    sample = (pin_level(13, True), pin_level(17, False), pin_level(13, False),
              b"\x22", pin_level(17, True))
    with powered_session(path, bitstream, vcc_mv) as connection:
        connection.send(controller(0x14))
        connection.send(controller(0x16, 20))
        connection.send(pin_level(20, False))
        connection.send(packet(b"\x1c", controller(0x1A, 40), controller(0x15, vcc_contact),
                               b"\x1b", pin_level(vcc_contact, True), controller(0x1A, 18),
                               controller(0x1B, 19), controller(0x19, 7)))
        connection.send(pin_levels((9, 29, 31), (19, 30, 10, 11, 12, 13, 16, 17)))
        connection.send(b"\x1c")
        settle_serial_supply(connection)
        result = bytearray()
        for offset in range(0, capacity, 64):
            samples = (command for step in range(1, 65)
                       for command in (*sample, bytes((0x10, (offset + step) & 0xFF))))
            connection.send(packet(*code_address(offset, SYNCMOS_PINS), *samples, b"\x07"))
            result.extend(connection.receive(64))
        return bytes(result)


def read_additional_code(path, bitstream, algorithm, capacity, vcc_contact):
    with powered_session(path, bitstream, 5000) as connection:
        connection.send(controller(0x14))
        connection.send(controller(0x16, 20))
        connection.send(pin_level(20, False))
        try:
            pins = PHI_PINS
            if algorithm == "DS89C4X0":
                prepare_dallas_read(connection, vcc_contact)
            elif algorithm == "AT89S5X":
                prepare_atmel_read(connection, vcc_contact)
            elif algorithm == "P89C51RX2XX":
                prepare_rx2xx_read(connection, vcc_contact)
            else:
                prepare_syncmos_read(connection, algorithm, vcc_contact)
                pins = SYNCMOS_PINS
            settle_serial_supply(connection)
            if algorithm == "P89C51RX2XX":
                connection.send(pin_levels((30,), (27, 17, 11, 10, 28, 13)))
            if algorithm == "DS89C4X0":
                connection.send(controller(0x19, 7))
            return read_code_blocks(connection, capacity, pins)
        finally:
            if algorithm == "P89C51RX2XX":
                connection.send(controller(0x14))


def read_sm59264(path):
    # TopWin 3.50, 0x5703E4 and 0x571C18. Set VCC to the datasheet's nominal 5 V.
    bitstream = ("top2003.bit", BITSTREAM_HASHES["top2003.bit"])
    with powered_session(path, bitstream, 5000) as connection:
        connection.send(controller(0x14))
        connection.send(controller(0x16, 20))
        connection.send(pin_level(20, False))
        connection.send(packet(controller(0x1A, 40), controller(0x1A, 18),
                               controller(0x17, 19), controller(0x19, 7)))
        connection.send(pin_levels((31, 29, 17, 14, 15), (10, 11, 12, 13, 9)))
        connection.send(controller(0x15, 40))
        connection.send(packet(b"\x1b", pin_level(40, True), b"\x1b", pin_level(9, True), b"\x1b"))
        connection.send(pin_levels(low=(31, 29)))
        connection.send(controller(0x14))
        connection.send(pin_levels(low=(14, 15)))
        try:
            settle_serial_supply(connection)
            return read_code_blocks(connection, SM59264_CAPACITY, (*SYNCMOS_PINS, 30))
        finally:
            connection.send(pin_level(31, True))


def read_code(path, bitstream, algorithm, capacity, vcc_contact, vcc_mv, ldrom_start):
    if algorithm in PHILIPS_CODE_LIMIT:
        return read_philips_flash(path, bitstream, algorithm, capacity, vcc_contact)
    if algorithm == "W7851":
        return read_winbond_code(path, bitstream, capacity, vcc_contact, vcc_mv)
    if algorithm in ADDITIONAL_CODE_LIMIT:
        return read_additional_code(path, bitstream, algorithm, capacity, vcc_contact)
    pins = {"PHI8758": PHI_PINS, "P89C51": P89_PINS, "W78E516": WINBOND_PINS}[algorithm]
    with powered_session(path, bitstream, vcc_mv) as connection:
        if algorithm == "P89C51":
            connection.send(controller(0x19, 0x0F))
            connection.send(controller(0x1A, 14))
        connection.send(controller(0x16, 20))
        connection.send(pin_level(20, False))
        connection.send(controller(0x15, vcc_contact))
        connection.send(b"\x1b" + pin_level(vcc_contact, True))
        time.sleep(READ_SETTLE_SECONDS)
        if algorithm != "W78E516":
            # 0x45C718 and 0x411120. Enable the clock contact and select code read.
            connection.send(controller(0x1A, 18))
            connection.send(controller(0x1A, 19))
            connection.send(controller(0x17, 19))
            high = (9, 30, 31, 16, 17)
            low = (29, 27, 28)
            if algorithm == "PHI8758":
                high += (11,)
                low += (13,)
            connection.send(packet(
                controller(0x19, 7), *(pin_level(pin, True) for pin in high),
                *(pin_level(pin, False) for pin in low), *code_address(0, pins),
            ))
        else:
            # 0x46F9F0 and 0x46E23F. Select APROM with the read-mode pins.
            connection.send(controller(0x1A, 18))
            connection.send(controller(0x1A, 19))
            connection.send(packet(
                controller(0x19, 7), *(pin_level(pin, False) for pin in (29, 30, 31)),
                *(pin_level(pin, True) for pin in (28, 27, 16, 17)),
                b"\x08\x09", b"\x1a", b"\x09\x09", b"\x1a", b"\x08\x0e",
                *(pin_level(pin, False) for pin in (10, 11, 12, 13, 16, 14, 15)),
            ))
        settle_serial_supply(connection)
        return read_code_blocks(connection, capacity, pins, ldrom_start)


def mcs51_reader(assets, device):
    if device.algorithm == "SM59264":
        # The active catalogue keeps the 2.52 identity. The read uses the 3.50 map.
        asset = assets.get("top2003.bit")
        if (asset and device.manufacturer == "SYNCMOS" and device.reference == "SM59264"
                and device.profile == 6 and not device.parameters and not device.unknown):
            return SM59264_CAPACITY, 5000, mcs51_placement(device, "DIP40"), partial(read_sm59264, asset)
        return None
    profile = recovered_profile(device)
    package = mcs51_package(device.reference)
    if profile is None or package is None:
        return None
    if device.unknown and not ID_BYTES.fullmatch(",".join(device.unknown)):
        return None
    parameters = dict(device.parameters)
    winbond = device.algorithm == "W78E516"
    allowed = {"W78E516": {"cfg", "vcc", "bla"}, "PHI8758": {"vcc", "clk"}, "W7851": {"vcc"}}
    if parameters.keys() - allowed.get(device.algorithm, set()):
        return None
    vcc = "3300" if winbond else parameters.get("vcc", "5000")
    if vcc not in ("3300", "5000"):
        return None
    capacity = profile.get("capacity_bytes", 0)
    if capacity <= 0 or capacity % 256:
        return None
    filename = profile.get("bitstream")
    asset = assets.get(filename)
    if asset is None:
        return None
    ldrom_start = profile["raw_fields"]["0x358"] + 1 if winbond else None
    if ldrom_start is not None and (ldrom_start % 256 or ldrom_start > capacity):
        return None
    volts = int(vcc)
    reader = partial(read_code, asset, (filename, BITSTREAM_HASHES[filename]), device.algorithm,
                     capacity, 40 if package == "DIP40" else 42, volts, ldrom_start)
    return capacity, volts, mcs51_placement(device, package), reader


def mcs51_placement(device, package):
    if package == "DIP40":
        return (
            f"{device.label}, DIP40. Caler la puce à droite, encoche tournée vers le levier. "
            "La broche 1 est au 5ᵉ contact du bas depuis le levier."
        )
    return (
        f"{device.label}, {package}. Adaptateur SDP-UNIV-44 pour {package}. "
        "Suivre les repères de la broche 1 du circuit et de l’adaptateur."
    )
