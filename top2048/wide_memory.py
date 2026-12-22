"""Profils I27CX et F640 du lecteur par blocs."""

from functools import partial
import re

from .framed_read import read_framed
from .topwin_metadata import EXTRACTED

BITSTREAM_HASHES = {
    "intel48tsop16.bit": "9d0129ad9472099e8b6a3fde0a0d75743a8d0ff09d171dafe538851ab6be5802",
    "intel40ts08.bit": "7b5c4815f041c7090878552a35768ef9ff26ce7a7cb9ba11cd82e6f64a5af577",
    "p28f001bxdip32.bit": "03b6e83ce960bef1da106ecee5288a70716ec65aa5d9da3bfcf1942222eaa97f",
    "m27c160dip42.bit": "56404bc830957da934ac2481886c99f8d94b80b896577ffd63fd146d8baadebc",
    "at27c2048dip40.bit": "21227c7d9ec94a9b28be3468901e0d8fc5d18dfbb81221c6966d66b47ba50e1a",
    "at27c4096dip40.bit": "edaa8a2078e78b0b61db4de74e780f2f4f7eef9a7d72530924df2386af6da9d4",
    "m27c322dip42.bit": "c21a84882ad5c20d63f66b72c4a99e05e23890602f5f5058391fae6da74b53db",
    "m27v320sop44.bit": "058adfdb380350e2efe7eaaa07e85df9dfb70a589686c1d31d8d096fa66cde5c",
}
IDENTIFIER_BYTES = re.compile(r"[#$][0-9a-f]{1,2}(?:,[0-9a-f]{1,2}){1,3}", re.I)


def placement_wide_memory(device, parameters):
    reference = device.reference.upper()
    number = device.profile
    if device.algorithm == "I27CX":
        if number in (1, 2, 3, 6) and "*" not in reference and "@" not in reference:
            pins = 42 if number in (1, 6) else 40
            return (f"{device.label}, DIP{pins}. Caler la puce à droite, encoche tournée vers le levier. "
                    f"La broche 1 est au {25 - pins // 2}ᵉ contact du bas depuis le levier.")
        if number == 7 and reference.endswith("*44PS"):
            return f"{device.label}. Adaptateur SOP44 pour TOP2048. Suivre les repères de la broche 1."
    else:
        adapter = parameters.get("adp")
        if number in (1, 2) and adapter and reference.endswith(("@48BGA", "@48VFBGA")):
            return f"{device.label}. Adaptateur {adapter}. Suivre les repères de la broche 1."
        if number in (1, 3) and reference.endswith("*48TSOP"):
            return f"{device.label}. Adaptateur SDP-UNIV-48. Suivre les repères de la broche 1."
        if number == 4 and reference.endswith("*40TSOP"):
            return f"{device.label}. Adaptateur SDP-UNIV-40. Suivre les repères de la broche 1."
        if number == 8 and reference.endswith("*DIP32"):
            return (f"{device.label}, DIP32. Caler la puce à droite, encoche tournée vers le levier. "
                    "La broche 1 est au 9ᵉ contact du bas depuis le levier.")
    return None


def wide_memory_reader(assets, device):
    table = EXTRACTED["tables"][device.algorithm]
    profile = table["profiles"].get(str(device.profile))
    if profile is None:
        return None
    parameters = dict(device.parameters)
    if parameters.keys() - (set(table["selector_parameters"]) | {"adp", "pkg", "we0"}):
        return None
    if device.unknown and (device.algorithm != "F640" or not IDENTIFIER_BYTES.fullmatch(",".join(device.unknown))):
        return None
    last = profile["last_address_by_mem"].get(parameters.get("mem"), 0)
    filename = profile["bitstream"].casefold()
    voltage = parameters.get("vcc")
    placement = placement_wide_memory(device, parameters)
    if (not last or filename not in BITSTREAM_HASHES or filename not in assets
            or voltage not in ("3300", "5000") or not placement):
        return None
    fields = profile["raw_fields"]
    if device.algorithm == "I27CX":
        ground, vcc, window = (fields[offset] for offset in ("0x33B", "0x339", "0x334"))
        sequence = (7, 4, 0x84, 0x82, 0x84, 3, 0x85, 6)
        after_address = (0x81,)
        delay = b"\x1c"
    else:
        ground, vcc, window = (fields[offset] for offset in ("0x36E", "0x36C", "0x360"))
        sequence = (7, 4, 0x84, 0x82, 0x84, 0x83, 0x85, 6)
        after_address = (0x81, 3)
        delay = b"\x1b"
    capacity, vcc_mv = last + 1, int(voltage)
    reader = partial(read_framed, assets[filename], (filename, BITSTREAM_HASHES[filename]),
                     capacity, vcc_mv, ground, vcc, window + 1, setup=sequence,
                     after_address=after_address, power_delay=delay)
    return capacity, vcc_mv, placement, reader
