"""Profils et vecteurs de test logique sur le TOP2048."""

import hashlib
import time
from dataclasses import dataclass
from pathlib import Path

from .p27 import READ_SETTLE_SECONDS, controller, fpga_frames, load_fpga, packet, stop_read_cycle
from .serial_eeprom import pin_level
from .usb_transport import ProgrammerError, open_top_usb

BITSTREAM = "ictest.bit"
BITSTREAM_SHA256 = "61407d2694264fe440f1cddc0d6936b0c849acbd3677354f48e2a1370af660c4"
LIBRARY_HASHES = {
    "Ttl74.lib": "354f09fc9fd8cf7756947f8bcec272e98cec6ac17a92bfd0007f9460228625c5",
    "Cmos40.lib": "3bb98fa3a24c9f6e685af52eeeb5bd6e89e9ddbb412922714a360cf01a79a13f",
    "Cmos45.lib": "5ab224c7e8e2d1084aaf0ad3030e2a0eaeb6810627e9a3401912e46937a6a268",
}
VCC_MV = 5000
SAMPLE_COMMAND = b"\x04\x03\x02\x07"
# 0x40F990(0x1D, 0x86) : même commande que le cycle P27 (p27.parallel_session).
IDLE_FILTER_COMMAND = b"\x0a\x1d\x86"


@dataclass(frozen=True)
class GateProfile:
    name: str
    library: str | None
    offset: int = 0
    record: bytes = b""
    outputs: tuple[int, ...] | None = None
    pins: int | None = None


GATE_PROFILES = {
    "7400": GateProfile("7400 / 74LS00", "Ttl74.lib", 0, b"0000", (3, 6, 8, 11), 14),
    "4011": GateProfile("CD4011B", "Cmos40.lib", 437, b"0011", (3, 4, 10, 11), 14),
    "4016": GateProfile("HEF4016B", "Cmos40.lib", 913, b"0016", (2, 3, 9, 10), 14),
}
NATIVE_GATE_PROFILES = {
    "74120N": GateProfile("74120N", None, outputs=(6, 7, 9, 10), pins=16),
}
GATE_ALIASES = {
    "SN7400": "7400", "SN7400N": "7400", "74LS00": "7400", "SN74LS00": "7400", "SN74LS00N": "7400",
    "CD4011B": "4011", "CD4011BE": "4011",
    "HEF4016": "4016", "HEF4016B": "4016", "HEF4016BP": "4016", "HEF4016BD": "4016",
    "74120": "74120N", "SN74120": "74120N", "SN74120N": "74120N",
}


def placement_text(pins=14):
    half = pins // 2
    return (
        "ZIF vertical, levier en haut : caler le DIP%d au fond, à l'opposé du levier, "
        "encoche vers le levier. Broche 1 sur Z%d, broche %d sur Z%d (ZIF numéroté Z1 à Z48)."
        % (pins, 25 - half, pins, 24 + half)
    )


PLACEMENT = placement_text(14)


def record_name(library, record):
    """Nom affiché par TopWin : 74xx%02d, 40%02d ou 45%02d sur le numéro décimal."""
    prefix = {"Ttl74.lib": "74xx", "Cmos40.lib": "40", "Cmos45.lib": "45"}[library]
    return "%s%02d" % (prefix, int(record))


def library_records(data):
    offset = 0
    while offset < len(data) and data[offset:offset + 1] != b"E":
        record = data[offset:offset + 4]
        count = data[offset + 5]
        yield offset, record, count
        offset += count * 9 + 7


def scan_gate_profiles(directory):
    """Recense les profils natifs et les enregistrements avec vecteurs de TopWin."""
    profiles = dict(NATIVE_GATE_PROFILES)
    base = (Path(directory) if isinstance(directory, str) else directory)
    for library, digest in LIBRARY_HASHES.items():
        data = (base / library).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ProgrammerError(f"Bibliothèque logique non reconnue. Utiliser le {library} d’origine.")
        for offset, record, count in library_records(data):
            if count == 0 or not record.isdigit():
                continue
            try:
                vcc = record_vcc_contact(data[offset + 7:offset + 16])
                pins = package_pins_for_vcc(vcc)
            except ProgrammerError:
                # L'alimentation doit correspondre au placement standard du test logique.
                continue
            name = record_name(library, record)
            profiles[name] = GateProfile(name, library, offset, record, pins=pins)
    return profiles


def gate_profile(reference, directory=None):
    key = reference.strip().upper()
    alias = GATE_ALIASES.get(key, key)
    if alias in NATIVE_GATE_PROFILES:
        return NATIVE_GATE_PROFILES[alias]
    if alias in GATE_PROFILES:
        return GATE_PROFILES[alias]
    if directory is not None:
        digits = "".join(character for character in key if character.isdigit())
        profiles = scan_gate_profiles(directory)
        for prefix, name_prefix in (("74", "74xx"), ("40", "40"), ("45", "45")):
            if digits.startswith(prefix) and len(digits) > len(prefix):
                name = "%s%02d" % (name_prefix, int(digits[len(prefix):]))
                if name in profiles:
                    return profiles[name]
                # 74HC4053, 74HC4017... : le circuit est en fait un 40xx/45xx.
                if prefix == "74" and digits[len(prefix):] in profiles:
                    return profiles[digits[len(prefix):]]
    raise ProgrammerError(
        "Circuit absent des profils de test logique. Exemples : 7400, 74LS00, "
        "CD4011B, HEF4016B, 40194, 4511. Lister avec logic-list."
    )


def z_channel(z):
    """Canal ictest d'un contact Z13..Z23 ou Z25..Z36 (Z24 est la masse)."""
    if 13 <= z <= 23:
        return z - 13
    if 25 <= z <= 36:
        return z - 14
    return None


def pin_bit(pin, pins=14):
    """Canal ictest d'une broche DIPn calée au fond, après la conversion T."""
    half = pins // 2
    if not 1 <= pin <= pins or pin == half:
        return None
    z = 24 - half + pin if pin <= half else 24 + pin - half
    return z_channel(z)


def pin_value(value, pin, pins=14):
    bit = pin_bit(pin, pins)
    return 0 if bit is None else (value >> bit) & 1


def package_mask(pins=14):
    """Canaux comparés : toutes les broches sauf la masse (n/2) et le VCC (n).

    TopWin compare les trois octets sans masque ; cinq enregistrements DIP14
    (Ttl74 0011, 0061, 0164, 0393 et Cmos40 0069) ont un stimulus S avec le
    bit du contact VCC à 0 pour un attendu à 1, ce qui ferait échouer à tort
    une comparaison plein mot. La broche d'alimentation n'est pas un signal.
    """
    mask = 0
    for pin in range(1, pins):
        bit = pin_bit(pin, pins)
        if bit is not None:
            mask |= 1 << bit
    return mask


DIP14_SAMPLE_MASK = package_mask(14)


@dataclass(frozen=True)
class GateVector:
    stimulus: bytes
    expected: bytes
    flags: int = 0

    def levels(self, outputs=None, pins=14):
        stimulus = int.from_bytes(self.stimulus, "big")
        expected = int.from_bytes(self.expected, "big")
        if outputs is None:
            return {"levels": {pin: pin_value(expected, pin, pins)
                               for pin in range(1, pins + 1) if pin != pins // 2}}
        return {
            "inputs": {pin: pin_value(stimulus, pin, pins) for pin in range(1, pins + 1)
                       if pin not in (pins // 2, pins, *outputs)},
            "outputs": {pin: pin_value(expected, pin, pins) for pin in outputs},
        }

    def drive_commands(self):
        high, middle, low = self.stimulus
        # 0x444150 queues and latches the 3 drive bytes before the read commands.
        return bytes((0x12, middle, 0x11, low, 0x13, high, 0x0A, 0x15, 0xFF))


@dataclass(frozen=True)
class GateRecord:
    """Enregistrement .lib : contact VCC puis vecteurs, ou répétitions de vecteurs."""

    vcc_contact: int
    entries: tuple
    sequential: bool = False
    settle_seconds: float = 0


def sn74120_record():
    # Les sorties complémentaires restent relâchées dans le stimulus.
    # Pour chaque phase, Y1 et Y2 déterminent les quatre bits de sortie attendus.
    sequence = (
        # Train : inhibition, horloges indépendantes, puis inhibition.
        ("fd9e6f", 0, 0), ("fdbf6f", 0, 0), ("fd9e6f", 0, 0),
        ("fd1e4f", 0, 0), ("fd1f4f", 1, 0), ("fd3f4f", 1, 1),
        ("fd3e4f", 0, 1), ("fd1e4f", 0, 0), ("fd9e6f", 0, 0),
        ("fdbf6f", 0, 0),
        # Impulsion unique : reset, armement, deux cycles d'horloge.
        ("ff9e7f", 0, 0), ("ffdeff", 0, 0), ("fedebf", 0, 0),
        ("ffdeff", 0, 0), ("ffffff", 1, 1), ("ffdeff", 0, 0),
        ("ffffff", 0, 0), ("ffdeff", 0, 0),
    )
    entries = []
    for drive, y1, y2 in sequence:
        stimulus = bytes.fromhex(drive)
        low_outputs = (7 if y1 else 6, 9 if y2 else 10)
        expected = int.from_bytes(stimulus, "big")
        for pin in low_outputs:
            expected &= ~(1 << pin_bit(pin, 16))
        entries.append(GateVector(stimulus, expected.to_bytes(3, "big")))
    return GateRecord(28, tuple(entries), sequential=True, settle_seconds=0.02)


def topwin_layout(raw):
    """Conversion 0x443BE0 des vecteurs de la bibliothèque vers les canaux ictest.

    Les broches 1 à 6 gardent les bits 5 à 10. Le décalage d'un rang porte sur
    les bits 11 à 23 : le nouveau bit 11 reçoit l'ancien bit 12 (broche 8), le
    nouveau bit 12 l'ancien 13 (broche 9), etc. Mesuré sur le boîtier : le bit
    11 pilote Z25 (broche 8), le bit 12 Z26 (broche 9), ... le bit 17 Z31
    (broche 14). La broche 7 (masse) est hors vecteur.
    """
    data = bytearray(raw)
    for high, low in ((3, 4), (6, 7)):
        data[low] = (data[low] & 7) | ((data[low] >> 1) & 0x78)
        if data[high] & 1:
            data[low] |= 0x80
        data[high] >>= 1
    return bytes(data)


def record_vcc_contact(first):
    """0x443BE0 : contact VCC lu dans les bits du premier vecteur (raw[1] bits 0-3, raw[2] bits 6-7)."""
    contact = None
    if first[2] & 0x40:
        contact = 0x1B
    if first[2] & 0x80:
        contact = 0x1C
    if first[1] & 0x01:
        contact = 0x1D
    if first[1] & 0x02:
        contact = 0x1E
    if first[1] & 0x04:
        contact = 0x20
    if first[1] & 0x08:
        contact = 0x22
    if contact is None:
        raise ProgrammerError("Contact VCC du profil logique introuvable.")
    return contact


def package_pins_for_vcc(vcc_contact):
    pins = 2 * (vcc_contact - 20)
    if not 8 <= pins <= 24:
        raise ProgrammerError(
            f"Contact VCC {vcc_contact} hors gabarit pour le placement du test logique."
        )
    return pins


def parse_record(raws):
    """Décode les vecteurs de 9 octets d'un enregistrement (0x443BE0 et 0x443FA4)."""
    if not raws:
        raise ProgrammerError("Enregistrement de test logique vide.")
    entries = []
    for index, raw in enumerate(raws):
        if raw[0] & 0x40:
            # 0x443FA4 : entrée de temporisation, répète les deux vecteurs précédents.
            if index < 2 or isinstance(entries[-1], int) or isinstance(entries[-2], int):
                raise ProgrammerError("Répétition de vecteurs sans vecteur précédent.")
            entries.append((raw[4] << 8) | raw[5])
            continue
        raw = topwin_layout(raw)
        entries.append(GateVector(raw[3:6], bytes((raw[6] | 0xC0, *raw[7:])), raw[0]))
    if not any(isinstance(entry, GateVector) for entry in entries):
        raise ProgrammerError("Enregistrement de test logique sans vecteur.")
    return GateRecord(record_vcc_contact(raws[0]), tuple(entries))


def load_gate_record(directory, profile):
    if profile == NATIVE_GATE_PROFILES["74120N"]:
        return sn74120_record()
    data = ((Path(directory) if isinstance(directory, str) else directory) / profile.library).read_bytes()
    if hashlib.sha256(data).hexdigest() != LIBRARY_HASHES[profile.library]:
        raise ProgrammerError(f"Bibliothèque logique non reconnue. Utiliser le {profile.library} d’origine.")
    # 0x443BE0: ID terminated by NUL, vector count at +5, 9 bytes per vector after the 7-byte header.
    offset = profile.offset
    if data[offset:offset + 5] != profile.record + b"\x00":
        raise ProgrammerError("Enregistrement de test logique introuvable.")
    count = data[offset + 5]
    raws = []
    for start in range(offset + 7, offset + 7 + count * 9, 9):
        raw = data[start:start + 9]
        if len(raw) != 9:
            raise ProgrammerError("Vecteur de test logique tronqué.")
        raws.append(raw)
    record = parse_record(raws)
    pins = package_pins_for_vcc(record.vcc_contact)
    if profile.pins is not None and profile.pins != pins:
        raise ProgrammerError(
            f"Boîtier DIP{profile.pins} incompatible avec le contact VCC {record.vcc_contact}."
        )
    return record


def load_gate_vectors(directory, profile):
    record = load_gate_record(directory, profile)
    return [entry for entry in record.entries if isinstance(entry, GateVector)]


def form_init_commands():
    """0x443794 (0x40E78C) : octets émis à l'ouverture du formulaire ictest, avant le FPGA."""
    return (controller(0x19, 0x0F), controller(0x17), IDLE_FILTER_COMMAND, controller(0x16))


def form_setup_commands(vcc_mv=VCC_MV):
    """0x443794 puis 0x40E7AC : réglages émis après le téléchargement FPGA."""
    return (
        controller(0x12), b"\x1b", controller(0x12), b"\x1b",        # 0x40E860(0)
        controller(0x13, vcc_mv // 100), b"\x1b",                    # 0x40EB1C(5000)
        controller(0x15), b"\x1b", controller(0x17),                 # 0x40E9DC(0), 0x40EABC(0)
        IDLE_FILTER_COMMAND, controller(0x16),                       # 0x40EA5C(0)
        controller(0x12), b"\x1b", controller(0x12), b"\x1b",        # 0x40E860(0)
        controller(0x19, 0x0F),                                      # 0x40EC18(0x0F)
    )


def test_entry_commands(vcc_contact, vcc_mv=VCC_MV):
    """0x4438B0 : octets émis par le bouton de test avant la boucle 0x443FA4."""
    vcc_high = (controller(0x15, vcc_contact), b"\x1b", pin_level(vcc_contact, True))
    return (
        controller(0x13, vcc_mv // 100), b"\x1b",                    # 0x40EB1C(5000)
        packet(*(pin_level(pin, True) for pin in range(1, 41))),     # 0x40EAE0(0xFF)
        controller(0x16, 20), pin_level(20, False),                  # 0x40EA5C(0x14)
        controller(0x14),                                            # 0x40E9B0(0)
        controller(0x15), b"\x1b",                                   # 0x40E9DC(0)
        *vcc_high,                                                   # 0x40E9DC(vcc)
        b"\x11\x00", b"\x12\x00", b"\x13\x00",                       # 0x40E82C(1..3, 0)
        *vcc_high,                                                   # 0x40E9DC(vcc)
        b"\x1b",                                                     # 0x40DD8C(0x1B)
    )


def test_exit_commands():
    """Fin de 0x4438B0 : VCC retiré, puis les 40 contacts remis hauts."""
    return (controller(0x15), b"\x1b", packet(*(pin_level(pin, True) for pin in range(1, 41))))


def test_gates(directory, profile, *, plan=False, zif_empty=False, vector_number=None, hold_seconds=0):
    record = load_gate_record(directory, profile)
    pins = package_pins_for_vcc(record.vcc_contact)
    mask = package_mask(pins)
    numbered = [(index + 1, entry) for index, entry in enumerate(record.entries) if isinstance(entry, GateVector)]
    if not 0 <= hold_seconds <= 60:
        raise ProgrammerError("La durée de maintien doit être comprise entre 0 et 60 secondes.")
    if vector_number is not None:
        selected = [(number, entry) for number, entry in numbered if number == vector_number]
        if not selected:
            raise ProgrammerError(f"Numéro de vecteur attendu entre 1 et {numbered[-1][0]}.")
        numbered = selected
    report = {
        "chip": profile.name, "vcc_mv": VCC_MV, "vcc_contact": record.vcc_contact, "pins": pins,
        "placement": placement_text(pins),
        "vectors": [
            {"number": number, "stimulus_hex": vector.stimulus.hex(" "),
             "expected_hex": vector.expected.hex(" "), **vector.levels(profile.outputs, pins)}
            for number, vector in numbered
        ],
    }
    if hold_seconds:
        report["hold_seconds"] = hold_seconds
    if plan:
        return report
    rows = {row["number"]: row for row in report["vectors"]}
    if vector_number is None:
        steps = enumerate(record.entries, 1)
    elif record.sequential:
        steps = enumerate(record.entries[:vector_number], 1)
    else:
        steps = ((vector_number, record.entries[vector_number - 1]),)
    settle_seconds = max(hold_seconds, record.settle_seconds)
    bitstream = (Path(directory) if isinstance(directory, str) else directory) / "Blib" / BITSTREAM
    frames = list(fpga_frames(bitstream.read_bytes(), name=BITSTREAM, sha256=BITSTREAM_SHA256))
    failures = []
    with open_top_usb() as connection:
        connection.identify()
        try:
            for command in form_init_commands():
                connection.send(command)
            report["fpga_status_hex"] = load_fpga(connection, frames).hex(" ")
            for command in (*form_setup_commands(), *test_entry_commands(record.vcc_contact)):
                connection.send(command)
            time.sleep(READ_SETTLE_SECONDS)

            def sample(vector):
                drive = vector.drive_commands()
                if settle_seconds:
                    connection.send(drive)
                    time.sleep(settle_seconds)
                    connection.send(SAMPLE_COMMAND)
                else:
                    connection.send(drive + SAMPLE_COMMAND)
                return connection.receive(64)[:3]

            for number, entry in steps:
                if isinstance(entry, int):
                    # 0x443FA4 : répète les deux vecteurs précédents sans comparer.
                    for _ in range(entry):
                        for previous in (number - 2, number - 1):
                            sample(record.entries[previous - 1])
                    continue
                raw_sample = sample(entry)
                if number not in rows:
                    continue
                measured = bytes((raw_sample[0] | 0xC0, *raw_sample[1:]))
                row = rows[number]
                row["sample_raw_hex"] = raw_sample.hex(" ")
                row["sample_hex"] = measured.hex(" ")
                if entry.flags & 0x80:  # 0x444150 ne compare pas ces vecteurs.
                    continue
                actual = int.from_bytes(measured, "big")
                expected = int.from_bytes(entry.expected, "big")
                if differences := (actual ^ expected) & mask:
                    failures.append({
                        "vector": number,
                        "pins": {pin: {"expected": pin_value(expected, pin, pins),
                                       "actual": pin_value(actual, pin, pins)}
                                 for pin in range(1, pins + 1) if pin_value(differences, pin, pins)},
                        "expected_hex": entry.expected.hex(" "),
                        "actual_hex": measured.hex(" "),
                    })
            for command in test_exit_commands():
                connection.send(command)
        finally:
            stop_read_cycle(connection, None)
    report.update(zif_empty=zif_empty, passed=None if zif_empty else not failures, mismatches=failures)
    return report
