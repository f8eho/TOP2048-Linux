"""Essai destructif de SRAM 6264 DIP28, 5 V, sous top2003.bit."""
import time

from .dallas_sram import DALLAS_ADDRESS_PINS
from .p27 import address_commands, controller, parallel_session, read_parallel_blocks

SIZE = 8192
FIELDS = dict(capacity_bytes=SIZE, address_or_mask=0xFFFFE000, vcc_contact=34)
PINS = DALLAS_ADDRESS_PINS[:5]
# /CE1, /OE, /WE et CE2 au niveau haut.
IDLE = bytes((8, 26, 8, 28, 8, 33, 8, 32))


def patterns():
    for value in (0, 255, 0x55, 0xAA):
        yield f"{value:02X}", bytes([value]) * SIZE
    for bit in range(8):
        yield f"D{bit}", bytes([1 << bit]) * SIZE
    for shift in (0, 8):
        data = bytes((i >> shift) & 255 for i in range(SIZE))
        yield f"adresse >> {shift}", data
        yield f"inverse adresse >> {shift}", bytes(x ^ 255 for x in data)


def fill(bus, data):
    bus.send(IDLE + controller(0x19, 0x0F))
    frame = bytearray()
    for i, value in enumerate(data):
        frame.extend(b"".join(address_commands(i, FIELDS, PINS)))
        # /OE inactif, impulsion /WE pendant /CE1 actif.
        frame.extend((0x12, value, 9, 26, 9, 33, 8, 33, 8, 26))
        frame.extend(bytes(10))  # deux cycles complets par paquet USB de 64 octets
        if len(frame) == 1024:
            bus.send(bytes(frame))
            frame.clear()
    if frame:
        bus.send(bytes(frame))


def run_6264(directory, progress=lambda message: None):
    report = {"chip": "6264 DIP28", "vcc_mv": 5000, "passes": [], "passed": False}
    with parallel_session(directory / "Blib/top2003.bit", FIELDS, idle_pins=IDLE) as bus:
        for name, data in patterns():
            progress(f"6264 · {name}")
            fill(bus, data)
            delay = 2 if name == "inverse adresse >> 8" else 0
            if delay:
                bus.send(IDLE)
                time.sleep(delay)
            actual = read_parallel_blocks(bus, FIELDS, PINS, fixed_high=(32, 33))
            bus.send(IDLE)
            errors = [{"address": f"0x{i:04X}", "expected": a, "actual": b, "xor": a ^ b}
                      for i, (a, b) in enumerate(zip(data, actual, strict=True)) if a != b]
            report["passes"].append(dict(pattern=name, errors=len(errors), hold_seconds=delay))
            if errors:
                report["first_errors"] = errors[:16]
                return report
    report["passed"] = True
    return report
