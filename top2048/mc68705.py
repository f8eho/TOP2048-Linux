"""Vérification hors ligne des sauvegardes S19 du MC68705P3."""

import hashlib
import re
from pathlib import Path


EPROM_RANGES = ((0x0080, 0x0785), (0x07F8, 0x0800))
EPROM_ADDRESSES = frozenset(address for start, end in EPROM_RANGES for address in range(start, end))
S19_RECORD = re.compile(r"S([0159])((?:[0-9A-Fa-f]{2}){4,256})", re.ASCII)


def load_p3_s19(path: Path):
    image = {}
    data_records = 0
    header_seen = False
    count_seen = False
    end_seen = False
    for line_number, raw in enumerate(path.read_text(encoding="ascii").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        location = f"{path}, ligne {line_number}"
        if end_seen:
            raise ValueError(f"{location} — données après l'enregistrement de fin S9.")
        record = S19_RECORD.fullmatch(line)
        if record is None:
            raise ValueError(f"{location} — enregistrement S19 invalide (S0, S1, S5 ou S9 attendu).")
        kind, payload_hex = record.groups()
        payload = bytes.fromhex(payload_hex)
        if payload[0] != len(payload) - 1:
            raise ValueError(f"{location} — longueur d'enregistrement incorrecte.")
        if sum(payload) & 0xFF != 0xFF:
            raise ValueError(f"{location} — somme de contrôle incorrecte.")
        address = int.from_bytes(payload[1:3], "big")
        data = payload[3:-1]
        if kind == "0":
            if header_seen or data_records or count_seen:
                raise ValueError(f"{location} — en-tête S0 hors séquence.")
            header_seen = True
        elif kind == "1":
            if count_seen or not data:
                raise ValueError(f"{location} — enregistrement S1 vide ou placé après S5.")
            for byte_address, value in enumerate(data, address):
                if byte_address not in EPROM_ADDRESSES:
                    raise ValueError(f"{location} — adresse 0x{byte_address:04X} hors image MC68705P3.")
                if byte_address in image:
                    raise ValueError(f"{location} — adresse 0x{byte_address:04X} présente deux fois.")
                image[byte_address] = value
            data_records += 1
        elif kind == "5":
            if data or count_seen or address != data_records:
                raise ValueError(f"{location} — compteur d'enregistrements S5 incorrect.")
            count_seen = True
        else:
            if data:
                raise ValueError(f"{location} — données inattendues dans l'enregistrement S9.")
            end_seen = True
    if not end_seen:
        raise ValueError(f"{path} — enregistrement de fin S9 manquant.")
    missing = EPROM_ADDRESSES.difference(image)
    if missing:
        raise ValueError(f"{path} — image incomplète à l'adresse 0x{min(missing):04X}.")
    return image


def check_p3_dump(path: Path, comparison: Path | None = None):
    image = load_p3_s19(path)
    addresses = sorted(image)
    if comparison is not None:
        other = load_p3_s19(comparison)
        for address in addresses:
            if image[address] != other[address]:
                raise ValueError(
                    f"Écart à l'adresse 0x{address:04X} entre les deux fichiers "
                    f"(0x{image[address]:02X} et 0x{other[address]:02X})."
                )
    contents = bytes(image[address] for address in addresses)
    return {
        "device": "MC68705P3",
        "input": str(path),
        "address_ranges": [{"first": f"0x{start:04X}", "last": f"0x{end - 1:04X}"} for start, end in EPROM_RANGES],
        "bytes": len(contents),
        "sha256": hashlib.sha256(contents).hexdigest(),
        "mask_option_register": f"0x{image[0x0784]:02X}",
        "reset_vector": f"0x{image[0x07FE]:02X}{image[0x07FF]:02X}",
        **({"identical_to": str(comparison)} if comparison is not None else {}),
    }
