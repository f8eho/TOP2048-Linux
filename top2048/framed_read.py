"""Lectures parallèles avec compteur d'adresse FPGA et commande USB 0x41."""

from .p27 import controller, packet
from .serial_eeprom import pin_level, powered_session, settle_serial_supply

P29_CONTROL = (7, 4, 0x84, 0x82, 0x84, 0x83, 0x85)


def address_latch(address):
    return tuple(bytes((0x0A, register, byte))
                 for register, byte in zip((0x15, 0x16, 0x17), address.to_bytes(3, "little")))


def control_latches(*values):
    return tuple(bytes((0x0A, 0x12, value)) for value in values)


def read_framed(path, bitstream, capacity, vcc_mv, ground, vcc, window, *,
                setup=P29_CONTROL, after_address=(0x81, 3), power_delay=b"\x1b"):
    with powered_session(path, bitstream, vcc_mv) as connection:
        connection.send(controller(0x16, ground))
        connection.send(pin_level(ground, False))
        connection.send(controller(0x15, vcc))
        connection.send(b"\x1b" + pin_level(vcc, True) + power_delay)
        settle_serial_supply(connection)
        connection.send(packet(*control_latches(*setup), *address_latch(0),
                               *control_latches(*after_address), controller(0x19)))
        result = bytearray()
        for offset in range(0, capacity, window):
            # TopWin exposes a bounded range. Reposition the FPGA counter
            # between ranges to read the entire device.
            connection.send(packet(*address_latch(offset), *control_latches(0x81, 3, 2)))
            for block in range(offset, min(offset + window, capacity), 8192):
                length = min(capacity - block, window - (block - offset), 8192)
                connection.send(bytes((0x41, length // 64)))
                result.extend(connection.receive(length))
        return bytes(result)
