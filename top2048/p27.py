"""Éléments P27 reconstitués à partir de TopWin En 2.52."""

import hashlib
import json
import time
from collections import Counter
from contextlib import contextmanager
from importlib.resources import files
from pathlib import Path

from .usb_transport import ProgrammerError, open_top_usb

BITSTREAM_NAME = "top2003.bit"
BITSTREAM_SHA256 = "bc9ae01cb3e033e00c10067e74ede648e37c3a9928fb4817276ae599525a00ad"
# Back-to-back configuration packets caused USB stalls on the TOP2048 v1.02.
FPGA_TRANSFER_INTERVAL_SECONDS = 0.005
# Scope traces show the final read-mode levels by 400 ms on the TOP2048 tested.
READ_SETTLE_SECONDS = 0.5
P27_BLOCK_SIZE = 1024
P27_ADDRESS_PINS = (31, 30, 27, 29, 8, 32, 33, 7, 6, 34, 35, 5)
P27_TABLE = json.loads(files(__package__).joinpath("p27_profiles.json").read_text(encoding="utf-8"))
P27_PROFILES = {int(number): record for number, record in P27_TABLE["profiles"].items()}
P27_8 = P27_PROFILES[8]
P27_14 = P27_PROFILES[14]
P27_MEASURED_CYCLES = (8, 14)


def read_signature(profile):
    """Fields consumed by the Linux read cycle, including power-down."""
    return tuple(profile[field] for field in ("address_max", "address_or_mask", "vcc_contact", "vpp_contact"))


MEASURED_READ_SIGNATURES = {read_signature(P27_PROFILES[n]) for n in P27_MEASURED_CYCLES}
P27_BENCH_PROFILES = tuple(
    number for number, profile in P27_PROFILES.items()
    if read_signature(profile) in MEASURED_READ_SIGNATURES
)


def recovered_profile(device):
    fields = P27_PROFILES.get(device.profile) if device.algorithm == "P27" else None
    if fields is None:
        return None
    return {**fields, "bitstream": BITSTREAM_NAME, "block_size": P27_BLOCK_SIZE,
            "source": f"TopWin En 2.52, VA {fields['record_va']}"}


def profile_report(devices):
    counts = Counter(device.profile for device in devices if device.algorithm == "P27")
    groups = {}
    for number, profile in P27_PROFILES.items():
        groups.setdefault(read_signature(profile), []).append(number)
    return [
        {
            "profile": number,
            **profile,
            "catalog_entries": counts[number],
            "same_read_sequence": groups[read_signature(profile)],
            "cycles_measured_on_bench": [
                candidate for candidate in groups[read_signature(profile)]
                if candidate in P27_MEASURED_CYCLES
            ],
        }
        for number, profile in P27_PROFILES.items()
    ]


def fpga_frames(bitstream, *, name=BITSTREAM_NAME, sha256=BITSTREAM_SHA256):
    """Trames de chargement observées dans la branche Blib de 0x40F45C."""
    if hashlib.sha256(bitstream).hexdigest() != sha256:
        raise ProgrammerError(f"Configuration FPGA non reconnue. Utiliser le {name} d'origine.")
    payload = bitstream[bitstream.index(0xFF, 0, 100):]
    for offset in range(0, len(payload) + 1, 60):
        yield b"\x0e\x22\x00\x00" + payload[offset:offset + 60].ljust(60, b"\x00")


def controller(command, value=0):
    return bytes((0x0E, command, value, 0x00))


def load_fpga(connection, frames):
    try:
        connection.send(controller(0x21))
        time.sleep(FPGA_TRANSFER_INTERVAL_SECONDS)
        for frame in frames:
            connection.send(frame)
            time.sleep(FPGA_TRANSFER_INTERVAL_SECONDS)
        connection.send(controller(0x23))
        status = connection.query()
        if status[0] == 0:
            raise ProgrammerError("Le TOP2048 signale une erreur de chargement FPGA.")
        return status
    finally:
        # 0x40E9B0, called at the end of 0x40F45C.
        connection.send(controller(0x14))


def check_fpga(path: Path):
    frames = list(fpga_frames(path.read_bytes()))
    with open_top_usb() as connection:
        connection.identify()
        status = load_fpga(connection, frames)
    return {"frames": len(frames), "response_hex": status.hex(" ")}


def packet(*commands):
    """TopWin inserts NOPs so no multi-byte command crosses a 64-byte packet."""
    data = bytearray()
    for command in commands:
        remaining = 64 - (len(data) % 64)
        if len(command) > remaining:
            data.extend(bytes(remaining))
        data.extend(command)
    return bytes(data)


def address_commands(address, profile=P27_8, pins=P27_ADDRESS_PINS):
    # 0x421888. Bits beyond the chip capacity can also control other contacts.
    address |= profile["address_or_mask"]
    reversed_low = int(f"{address & 0xFF:08b}"[::-1], 2)
    return (bytes((0x11, reversed_low)), *(
        bytes((0x08 if address & (1 << bit) else 0x09, pin))
        for bit, pin in enumerate(pins, start=8)
    ))


def stop_read_cycle(connection, vpp_contact):
    try:
        if vpp_contact is not None:
            connection.send(bytes((0x09, vpp_contact)))
        connection.send(controller(0x15))  # Remove VCC from the selected pin.
        connection.send(b"\x1b" + controller(0x12))
        connection.send(b"\x1b" + controller(0x13))
        connection.send(b"\x1b" + controller(0x17))
        connection.send(packet(*(bytes((0x09, pin)) for pin in range(1, 41))))
        connection.send(controller(0x19, 0x0F))
    except (OSError, ProgrammerError) as error:
        raise ProgrammerError(
            "Remise au repos non confirmée. Débrancher le TOP2048 avant de toucher au ZIF."
        ) from error


def read_p27(path: Path, hold_seconds=0, profile_number=8):
    """Lit entièrement un profil P27 avec la configuration FPGA d'origine."""
    profile = P27_PROFILES.get(profile_number)
    if profile is None:
        raise ProgrammerError(f"Profil P27 {profile_number} inconnu.")
    return read_parallel(path, profile, P27_ADDRESS_PINS, hold_seconds)


PARALLEL_READ_IDLE_PINS = b"\x09\x1a\x09\x1c"


@contextmanager
def parallel_session(path, profile, vcc_mv=5000, idle_pins=PARALLEL_READ_IDLE_PINS):
    vcc_contact = profile["vcc_contact"]
    frames = list(fpga_frames(path.read_bytes()))
    with open_top_usb() as connection:
        connection.identify()
        try:
            load_fpga(connection, frames)
        except ProgrammerError as error:
            raise ProgrammerError(f"Configuration FPGA : {error}") from error
        try:
            connection.send(controller(0x15))
            connection.send(b"\x1b" + controller(0x17))
            connection.send(b"\x0a\x1d\x86" + controller(0x16))
            connection.send(controller(0x12))  # Keep the programming supply disabled.
            connection.send(b"\x1b" + controller(0x13, vcc_mv // 100))
            connection.send(b"\x1b" + controller(0x16, 0x14))
            connection.send(b"\x09\x14" + idle_pins + controller(0x15, vcc_contact))
            connection.send(bytes((0x1B, 0x08, vcc_contact, 0x1A)))
            connection.send(controller(0x1F))
            status = connection.query()
            if not status[0] & 1:
                raise ProgrammerError(f"Alimentation refusée par le TOP2048 (statut 0x{status[0]:02X}).")
        except ProgrammerError as error:
            raise ProgrammerError(f"Préparation du cycle parallèle : {error}") from error
        else:
            yield connection
        finally:
            stop_read_cycle(connection, profile.get("vpp_contact"))


def read_parallel_blocks(connection, profile, pins, hold_seconds=0, fixed_high=(), *, select_pulse=False):
    address_tail = tuple(bytes((0x08, pin)) for pin in fixed_high)
    start_address = (*address_commands(0, profile, pins), *address_tail)
    select_chip = (b"\x09\x1a", b"\x08\x1a", b"\x09\x1a") if select_pulse else (b"\x09\x1a",)
    stage = "Préparation du mode lecture"
    try:
        connection.send(packet(b"\x1b", controller(0x19, 0x0C), *start_address,
                               b"\x08\x23", b"\x09\x1c", *select_chip))
        time.sleep(max(READ_SETTLE_SECONDS, hold_seconds))
        blocks = []
        for address in range(0, profile["capacity_bytes"], P27_BLOCK_SIZE):
            stage = f"Lecture du bloc à 0x{address:04X}"
            connection.send(packet(*address_commands(address, profile, pins), *address_tail, b"\x27"))
            blocks.append(connection.receive(P27_BLOCK_SIZE))
    except ProgrammerError as error:
        raise ProgrammerError(f"{stage} : {error}") from error
    return b"".join(blocks)


def read_parallel(path, profile, pins, hold_seconds=0, fixed_high=(), *,
                  vcc_mv=5000, select_pulse=False, idle_pins=PARALLEL_READ_IDLE_PINS):
    if not 0 <= hold_seconds <= 5:
        raise ProgrammerError("La pause de mesure doit être comprise entre 0 et 5 secondes.")
    with parallel_session(path, profile, vcc_mv, idle_pins=idle_pins) as connection:
        return read_parallel_blocks(connection, profile, pins, hold_seconds, fixed_high, select_pulse=select_pulse)


def summarize_parallel_read(contents):
    return {"size": len(contents), "blocks": len(contents) // P27_BLOCK_SIZE,
            "sha256": hashlib.sha256(contents).hexdigest(),
            "byte_counts": {f"{byte:02x}": count for byte, count in Counter(contents).items()}}


def read_cycle_empty(path: Path, hold_seconds=0, profile_number=8):
    """Exerce les transferts de lecture avec un ZIF vide, sans créer de dump."""
    return summarize_parallel_read(read_p27(path, hold_seconds, profile_number))
