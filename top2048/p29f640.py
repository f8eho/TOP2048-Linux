"""Lecture des Flash parallèles P29F640."""

import re
from dataclasses import dataclass

from .framed_read import read_framed
from .topwin_metadata import EXTRACTED
from .usb_transport import ProgrammerError

PROFILES = EXTRACTED["tables"]["P29F640"]["profiles"]
BITSTREAM_HASHES = {
    "tsop48at49f321.bit": "16f01b665d3e66f8831dc56cbb0104fad30fa1af495992043a152c9856f9866e",
    "tsop48p29.bit": "77f6dee46fa347c89530e13f5b7ef422c13a1a3e4d738d871760179e7caa5ca2",
    "mbm29f008tsop40.bit": "ae80921796ca35d6c5919b40672a290e7a9a9aa675efd8d78051b3b91214b0ec",
    "sop44p29.bit": "782d48700b9bd9a99c86bc9b54d38ab287177a8d630dfb592e66c8a6afc29b9b",
    "mbm29f080sop44.bit": "2274f2c6cc3926be729b2bc3d17918e3d73a2d0341aa51d4c256b5f67564650d",
    "am29lv160sop44.bit": "4681c54757677da411968b7b74a65a567874ed85706a624c4ba113a9dcb3a1f4",
    "at29c040dip32.bit": "70ee2b3693abad463ff372067c887fced991c5a9e40f205747a24fc951123887",
    "mbm29f080tsop40.bit": "a21c8e4265a0c423e91c1b6b52c3a4c3e7bda857403284d611b8015ed1911a87",
    "mbm29f016tsop48.bit": "db1b8b137a5c72fbee17b1959ea4bde7ea362801cca2ed18a16d9fa436825cbb",
    "mbm29f008tsop48.bit": "085b8d0874ea5d0bec43e519a7bc8a4f43ca03d1ade27d7d8f514b39e26152b2",
}
PACKAGE_ADAPTERS = {
    1: ("*48TSOP", "TSOP48", "SDP-UNIV-48"),
    2: ("*48TSOP", "TSOP48", "SDP-UNIV-48"),
    3: ("*40TSOP", "TSOP40", "SDP-UNIV-40"),
    4: ("*44PS", "SOP44", "SOP44 pour TOP2048"),
    5: ("*44PS", "SOP44", "SOP44 pour TOP2048"),
    6: ("*44PS", "SOP44", "SOP44 pour TOP2048"),
    8: ("*40TSOP", "TSOP40", "SDP-UNIV-40"),
    9: ("*48TSOP", "TSOP48", "SDP-UNIV-48"),
    10: ("*40TSOP", "TSOP40", "SDP-UNIV-40"),
    11: ("*48TSOP", "TSOP48", "SDP-UNIV-48"),
}
ID_BYTE = re.compile(r"[0-9a-f]{1,2}", re.IGNORECASE)


@dataclass(frozen=True)
class FlashReadConfig:
    number: int
    filename: str
    capacity: int
    vcc_mv: int
    package: str
    adapter: str | None


def flash_read_config(device):
    fields = dict(device.parameters)
    profile = PROFILES.get(str(device.profile))
    if profile is None or fields.get("vcc") not in ("3300", "5000"):
        return None
    last = profile["last_address_by_mem"].get(fields.get("mem"), 0)
    if not last or profile["bitstream"].casefold() not in BITSTREAM_HASHES:
        return None
    # TopWin uses the prefixed bytes in its optional identifier check.
    # Keep other unparsed data out of the direct read-array path.
    if device.unknown:
        first, *rest = device.unknown
        if (len(rest) not in (1, 3) or first[:1] not in ("#", "$")
                or not all(ID_BYTE.fullmatch(part) for part in (first[1:], *rest))):
            return None
    reference = device.reference.upper()
    adapter = fields.get("adp")
    if device.profile == 7 and all(marker not in reference for marker in "*@") and not device.unknown:
        package = "DIP32"
    elif device.profile == 2 and reference.endswith(("@48BGA", "@48FBGA")) and adapter:
        package = reference.rsplit("@", 1)[1]
    elif device.profile in PACKAGE_ADAPTERS:
        suffix, package, default_adapter = PACKAGE_ADAPTERS[device.profile]
        if not reference.endswith(suffix):
            return None
        adapter = adapter or default_adapter
    else:
        return None
    return FlashReadConfig(device.profile, profile["bitstream"], last + 1, int(fields["vcc"]), package, adapter)


def read_p29f640(path, capacity, vcc_mv, profile_number=7):
    profile = PROFILES.get(str(profile_number))
    bitstream = profile["bitstream"] if profile else ""
    digest = BITSTREAM_HASHES.get(bitstream.casefold())
    if (digest is None or capacity <= 1 or vcc_mv not in (3300, 5000)
            or capacity - 1 not in profile["last_address_by_mem"].values()):
        raise ProgrammerError("Profil de lecture P29F640 indisponible.")
    fields = profile["raw_fields"]
    return read_framed(path, (bitstream, digest), capacity, vcc_mv,
                       fields["0x37A"], fields["0x379"], fields["0x374"] + 1)
