"""Lecture du code SuperFlash SST89 et conservation des adresses du dump."""

from functools import partial

from .mcs51_parallel import BITSTREAM_HASHES, PHI_PINS, code_address, mcs51_placement, pin_levels
from .p27 import controller, packet
from .serial_eeprom import pin_level, powered_session, settle_serial_supply
from .topwin_metadata import mcs51_package, recovered_profile


def enable_host_mode(connection):
    # 0x4E8DFC / 0x4E6A60. The reset and control pins select external host mode.
    connection.send(packet(pin_level(29, True), pin_level(9, False), pin_level(9, True),
                           pin_level(31, True), pin_level(30, True), pin_level(29, False), b"\x19"))


def begin_verify(connection):
    # 0x4E8EF4 / 0x4E6B58 with the two mode values high and P3.6/P3.7 low.
    connection.send(controller(0x1A, 13))
    connection.send(pin_levels((17, 16), (28, 27)))


def select_bank(connection, bank):
    # 0x4E65E0 supplies the mode and strobe. The manufacturer's command
    # tables assign 55 to block 0 and A5 to block 1, in the high address byte.
    enable_host_mode(connection)
    connection.send(controller(0x1A, 13))
    connection.send(packet(pin_level(17, True), pin_level(16, False),
                           pin_level(28, False), pin_level(27, True)))
    selection = (0x5500, 0xA500)[bank]
    connection.send(packet(*code_address(selection, PHI_PINS), b"\x21\xff",
                           pin_level(30, False), pin_level(30, True), b"\x19"))


def read_sst89(path, bitstream, voltage, vcc_contact, capacity, regions, banked):
    # Initialise the unmapped part of the linear image independently of the
    # previous dump. The TopWin buffer starts at zero.
    contents = bytearray(capacity)
    with powered_session(path, bitstream, voltage) as connection:
        connection.send(controller(0x14))
        connection.send(controller(0x16, 20))
        connection.send(pin_levels(low=range(1, 41)))
        connection.send(packet(controller(0x19, 7), controller(0x1A, 18),
                               controller(0x1A, 13), controller(0x17, 19),
                               controller(0x15, vcc_contact), b"\x1b",
                               pin_level(vcc_contact, True), pin_level(9, False),
                               pin_level(31, True), pin_level(30, True), pin_level(9, True)))
        try:
            if banked:
                connection.send(packet(controller(0x12, voltage // 100), b"\x1b", controller(0x14, 31)))
            settle_serial_supply(connection)
            enable_host_mode(connection)
            if not banked:
                # The E554 follows Read-ID with Byte-Verify at address zero.
                connection.send(controller(0x1A, 13))
                connection.send(pin_levels(low=(17, 16, 28, 27)))
                connection.send(packet(*code_address(0x30, PHI_PINS), b"\x20"))
                connection.receive(256)
                begin_verify(connection)
            for bank, (start, stop) in enumerate(regions):
                if banked:
                    select_bank(connection, bank)
                    begin_verify(connection)
                for offset in range(start, stop, 256):
                    address = offset - start if banked else offset
                    connection.send(packet(*code_address(address, PHI_PINS), b"\x20"))
                    contents[offset:offset + 256] = connection.receive(256)
            if banked:
                select_bank(connection, 1)
        finally:
            if banked:
                connection.send(controller(0x14))
    return bytes(contents)


def sst89_reader(assets, device):
    profile = recovered_profile(device)
    if not profile or "read_regions" not in profile:
        return None
    filename = profile["bitstream"]
    if (path := assets.get(filename)) is None:
        return None
    package = mcs51_package(device.reference)
    voltage, capacity = profile["read_vcc_mv"], profile["capacity_bytes"]
    regions = tuple((region["start"], region["stop"]) for region in profile["read_regions"])
    reader = partial(read_sst89, path, (filename, BITSTREAM_HASHES[filename]), voltage,
                     40 if package == "DIP40" else 42, capacity, regions, device.algorithm == "SST89E564")
    return capacity, voltage, mcs51_placement(device, package), reader
