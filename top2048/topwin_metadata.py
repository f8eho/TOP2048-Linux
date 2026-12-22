"""Static profile and dispatch data recovered from TopWin En 2.52."""

import json
from collections import Counter
from importlib.resources import files

from .p27 import recovered_profile as recovered_p27

EXTRACTED = json.loads(files(__package__).joinpath("topwin_profiles.json").read_text(encoding="utf-8"))
RAW_TABLES = json.loads(files(__package__).joinpath("topwin_raw_profiles.json").read_text(encoding="utf-8"))
EEPROM28_FIELDS = {
    "AT28C256": ("0x348", "0x350", "0x354", "0x356"),
    "AT28CX": ("0x348", "0x350", "0x354", "0x356"),
    "X28C": ("0x350", "0x358", "0x35C", "0x35E"),
}
# Reference tables for the Linux reader, independent of TopWin dispatch.
EEPROM28_READ_ALIASES = {"P28C256": "AT28C256", "P28CX": "AT28CX"}
# Identity, voltage, and the number of address bits documented for each part.
EEPROM28_PARTS = {
    ("NEC", "28C256", "P28C256", 2): (5000, 15),
    ("SEEQ", "28C256/A", "AT28C256", 2): (5000, 15),
    ("SEEQ", "28C010", "P28CX", 4): (5000, 17),
    ("ATMEL", "AT28C64B", "AT28C256", 1): (5000, 13),
    ("ATMEL", "AT28HC64B", "AT28C256", 1): (5000, 13),
    ("ATMEL", "AT28LV64B", "AT28C256", 1): (3300, 13),
    ("ATMEL", "AT28C256", "AT28C256", 2): (5000, 15),
    ("CATALYST", "CAT28C256", "AT28C256", 2): (5000, 15),
    ("HITACHI", "HN58C256", "AT28C256", 2): (5000, 15),
    ("HITACHI", "HN58C256A", "AT28C256", 2): (5000, 15),
    ("ATMEL", "AT28C010", "AT28CX", 4): (5000, 17),
    ("ATMEL", "AT28C040", "AT28CX", 6): (5000, 19),
    ("XICOR", "X28C256", "X28C", 1): (5000, 15),
    ("XICOR", "X28C256I", "X28C", 1): (5000, 15),
    ("XICOR", "X28HC256", "X28C", 1): (5000, 15),
    ("XICOR", "X28C010", "X28C", 4): (5000, 17),
}
PHILIPS_CODE_LIMIT = {"PHI89C51": "0x368", "PHI89NEW": "0x340", "PHI89RX2": "0x364"}
SST89_ALGORITHMS = frozenset({"SST89E554", "SST89E564"})
SST89_SMALL_RD2 = {
    f"SST89{series}{density}RD2": (number, voltage, primary)
    for series, voltage in (("E", 5000), ("V", 3300))
    for density, number, primary in ((52, 1, 0x2000), (54, 2, 0x4000), (58, 3, 0x8000))
}
SST89_PARTS = {
    "SST89E554RC": ("SST89E554", 3, 5000),
    "SST89V554RC": ("SST89E554", 5, 3300),
    "SST89E564RD": ("SST89E564", 4, 5000),
    "SST89V564RD": ("SST89E564", 6, 3300),
    "SST89E516RD": ("SST89E564", 4, 5000),
    "SST89E516RD2": ("SST89E564", 4, 5000),
    "SST89V516RD": ("SST89E564", 4, 3300),
    "SST89V516RD2": ("SST89E564", 4, 3300),
    **{reference: ("SST89E554", number, voltage)
       for reference, (number, voltage, _) in SST89_SMALL_RD2.items()},
}
ADDITIONAL_CODE_LIMIT = {
    "DS89C4X0": "0x344", "AT89S5X": "0x338", "P89C51RX2XX": "0x35C",
    "SM8951": "0x330", "SM89516": "0x330", "W7851": "0x354",
}
ADDITIONAL_CODE_PARTS = {
    "DS89C4X0": ("DALLAS", {"DS89C420": 16, "DS89C430": 16, "DS89C440": 32, "DS89C450": 64}),
    "AT89S5X": ("ATMEL", {"AT89S51": 4, "AT89S52": 8}),
    "P89C51RX2XX": ("PHILIPS", {
        f"P89C51R{size}2{suffix}": capacity
        for size, capacity in zip("ABCD", (8, 16, 32, 64)) for suffix in "BF"
    }),
    "SM8951": ("SYNCMOS", {"SM8951A": 4, "SM8952A": 8, "SM89516C": 64}),
    "SM89516": ("SYNCMOS", {"SM8954A": 16, "SM8958A": 32, "SM89516A": 64}),
    "W7851": ("WINBOND", {
        **{f"W78E{size}{suffix}": capacity
           for size, capacity in ((51, 4), (52, 8), (54, 16)) for suffix in ("", "B")},
        "W78LE51": 4, "W78LE52": 8,
    }),
}
P24_PROFILE_CORRECTIONS = {
    ("NS", "NM24C04/L", 2): 3,
    ("NS", "NM24C08", 3): 4,
    ("NS", "NM24C16", 4): 5,
}
P93_PROFILE_CONFLICTS = {" ".join(name.split()) for name in (
    "93C76 1k x8", "ST93C57 128x16", "M93C57 128x16",
)}
AMD_CAPACITY_CONFLICTS = {
    f"29F{density}{suffix}": capacity
    for density, capacity in (("010", 131072), ("020", 262144), ("040", 524288))
    for suffix in ("", "A", "B")
}


def dispatch_paths(algorithm):
    return EXTRACTED["dispatch"].get(algorithm, [])


def eeprom28_geometry(device, profile):
    identity = (device.manufacturer, device.reference, device.algorithm, device.profile)
    if device.unknown or identity not in EEPROM28_PARTS:
        return None
    voltage, address_bits = EEPROM28_PARTS[identity]
    params = dict(device.parameters)
    if params.keys() - {"vcc"} or params.get("vcc", "5000") != str(voltage):
        return None
    capacity = 1 << address_bits
    algorithm = EEPROM28_READ_ALIASES.get(device.algorithm, device.algorithm)
    size_field, mask_field, vcc_field, we_field = EEPROM28_FIELDS[algorithm]
    fields = profile["raw_fields"]
    vcc, we = (34, 33) if address_bits <= 15 else (36, 35)
    if (fields.get(size_field), fields.get(mask_field), fields.get(vcc_field), fields.get(we_field)) != (
        capacity - 1, 0xFFFFFFFF ^ (capacity - 1), vcc, we,
    ):
        return None
    return {
        "capacity_bytes": capacity, "address_or_mask": fields[mask_field], "vcc_contact": vcc,
        "write_enable_contact": we, "read_vcc_mv": voltage, "address_bits": address_bits,
    }


def mcs51_package(reference):
    name = reference.upper()
    if name.endswith("*P44"):
        return "PLCC44"
    if name.endswith("*Q44"):
        return "SOP44"
    if "*" not in name and "@" not in name:
        return "DIP40"
    return None


def additional_code_bitstream(device, raw_fields):
    manufacturer, parts = ADDITIONAL_CODE_PARTS[device.algorithm]
    reference = device.reference.split("*", 1)[0]
    package = mcs51_package(device.reference)
    if device.manufacturer != manufacturer or package is None or reference not in parts:
        return None
    limit = raw_fields.get(ADDITIONAL_CODE_LIMIT[device.algorithm])
    if limit is None or limit + 1 != parts[reference] * 1024:
        return None
    if device.algorithm == "W7851":
        required_vcc = "3300" if reference.startswith("W78LE") else "5000"
        if dict(device.parameters).get("vcc", "5000") != required_vcc:
            return None
    # AT89S5X reloads the DIP40 FPGA during ReadRom. RX2XX routes EA
    # to contact 31 unconditionally. Only the DIP40 wiring is established.
    if device.algorithm in ("AT89S5X", "P89C51RX2XX") and package != "DIP40":
        return None
    if device.algorithm == "AT89S5X":
        return "p51dip40.bit"
    return "top2003.bit" if package == "DIP40" else "top2003at51plcc44.bit"


def sst89_read_geometry(device, fields):
    reference = device.reference.split("*", 1)[0]
    part = SST89_PARTS.get(reference)
    package = mcs51_package(device.reference)
    if device.manufacturer != "SST" or part is None or package is None:
        return None
    algorithm, number, voltage = part
    if (device.algorithm, device.profile) != (algorithm, number) or device.parameters or device.unknown:
        return None
    primary = fields.get("0x354", -1) + 1
    if algorithm == "SST89E554":
        secondary = fields.get("0x358")
        if rd2 := SST89_SMALL_RD2.get(reference):
            if primary != rd2[2] or secondary not in (0xE000, 0xF000):
                return None
            # S71255 §4.1 assigns A15–A13 = 111 to the entire secondary block.
            secondary = 0xE000
        elif (primary, secondary) != (0x8000, 0xE000):
            return None
        regions = [(0, primary), (secondary, 0x10000)]
    else:
        # 0x4E5688 applies VCC to contact 40 even though the selector assigns
        # 42 for the 44-pin adapter. The DIP40 path agrees with both.
        if package != "DIP40" or primary != 0x10000:
            return None
        regions = [(0, primary), (primary, 0x12000)]
    return {
        "bitstream": "top2003.bit" if package == "DIP40" else "top2003at51plcc44.bit",
        "capacity_bytes": regions[-1][1],
        "read_vcc_mv": voltage,
        "read_regions": [{"start": start, "stop": stop} for start, stop in regions],
    }


def amd_capacity_conflict(device, profile):
    if device.algorithm == "AMD29f040" and device.manufacturer == "FUJITSU":
        capacity = AMD_CAPACITY_CONFLICTS.get(device.reference)
        if capacity is not None and capacity != profile["capacity_bytes"]:
            return capacity
    return None


def recovered_profile(device):
    if device.algorithm == "P27":
        return recovered_p27(device)
    number = str(device.profile)
    table = EXTRACTED["tables"].get(device.algorithm, {})
    profile = table.get("profiles", {}).get(number)
    if profile is None:
        raw_table = RAW_TABLES["tables"].get(device.algorithm, {})
        raw_profile = raw_table.get("profiles", {}).get(number)
        if raw_profile is None:
            return None
        recovered = {
            **raw_profile, "source": f"TopWin En 2.52, VA {raw_profile['record_va']}",
            "initializer_va": raw_table["initializer_va"], "raw_only": True,
        }
        if bitstreams := raw_table.get("bitstream_candidates"):
            recovered["bitstream_candidates"] = bitstreams
        if (offset := PHILIPS_CODE_LIMIT.get(device.algorithm)) and offset in recovered["raw_fields"]:
            recovered["capacity_bytes"] = recovered["raw_fields"][offset] + 1
            if package := mcs51_package(device.reference):
                recovered["bitstream"] = "top2003.bit" if package == "DIP40" else "top2003at51plcc44.bit"
                recovered.pop("bitstream_candidates", None)
            recovered.pop("raw_only")
        if device.algorithm == "ACTRANS25":
            recovered["bitstream"] = "at25spi.bit"
            supplied = dict(device.parameters)
            if (capacity := supplied.get("len", "")).isdecimal():
                recovered["capacity_bytes"] = int(capacity)
            recovered.pop("raw_only")
        if device.algorithm in ADDITIONAL_CODE_LIMIT:
            if bitstream := additional_code_bitstream(device, recovered["raw_fields"]):
                recovered["bitstream"] = bitstream
                recovered["capacity_bytes"] = recovered["raw_fields"][ADDITIONAL_CODE_LIMIT[device.algorithm]] + 1
                recovered.pop("bitstream_candidates", None)
                recovered.pop("raw_only")
        if device.algorithm in SST89_ALGORITHMS:
            if geometry := sst89_read_geometry(device, recovered["raw_fields"]):
                recovered.update(geometry)
                recovered.pop("bitstream_candidates", None)
                recovered.pop("raw_only")
        if geometry := eeprom28_geometry(device, recovered):
            recovered.update(geometry)
            recovered["read_bitstream"] = "top2003.bit"
            recovered.pop("raw_only")
        return recovered
    recovered = {**profile, "source": f"TopWin En 2.52, VA {profile['record_va']}"}
    if geometry := eeprom28_geometry(device, recovered):
        recovered.update(geometry)
        recovered["read_bitstream"] = "top2003.bit"
    if device.algorithm == "P24" and (corrected_number := P24_PROFILE_CORRECTIONS.get(
        (device.manufacturer, device.reference, device.profile),
    )):
        corrected = table["profiles"][str(corrected_number)]
        recovered["profile_correction"] = {
            "catalog_profile": device.profile,
            "catalog_capacity_bytes": profile["capacity_bytes"],
            "effective_profile": corrected_number,
            "effective_record_va": corrected["record_va"],
            "effective_vcc_mv": 5000,
        }
        recovered["capacity_bytes"] = corrected["capacity_bytes"]
    if device.algorithm == "P93" and " ".join(device.reference.split()) in P93_PROFILE_CONFLICTS:
        recovered["unresolved_parameters"] = {"organisation": "largeur de mot incohérente avec le profil TopWin"}
    if capacity := amd_capacity_conflict(device, profile):
        recovered["unresolved_parameters"] = {
            "capacité": f"{profile['capacity_bytes']} octets dans le profil TopWin, {capacity} selon la référence",
        }
    if device.algorithm in ("PHI8758", "P89C51", "W78E516") and (package := mcs51_package(device.reference)):
        recovered["bitstream"] = "top2003.bit" if package == "DIP40" else "top2003at51plcc44.bit"
        recovered.pop("bitstream_candidates", None)
        if device.algorithm == "W78E516":
            recovered["capacity_bytes"] = profile["raw_fields"]["0x35C"] + 1
    supplied = dict(device.parameters)
    if "selector_parameters" in table:
        recovered["selector_parameters"] = {
            name: supplied[name] for name in table["selector_parameters"] if name in supplied
        }
    if "last_address_by_mem" in profile:
        memory = supplied.get("mem")
        if memory in profile["last_address_by_mem"]:
            recovered["selected_address_max"] = profile["last_address_by_mem"][memory]
        elif memory is not None:
            recovered["unresolved_parameters"] = {"mem": memory}
    return recovered


def coverage_report(devices):
    entries = Counter(device.algorithm for device in devices)
    tables = Counter()
    raw_only = Counter()
    unresolved_parameters = Counter()
    for device in devices:
        if profile := recovered_profile(device):
            tables[device.algorithm] += 1
            if profile.get("raw_only"):
                raw_only[device.algorithm] += 1
            if profile.get("unresolved_parameters"):
                unresolved_parameters[device.algorithm] += 1
    return {
        "executable_sha256": EXTRACTED["executable_sha256"],
        "catalog_algorithms": len(entries),
        "catalog_entries": sum(entries.values()),
        "indexed_algorithms": sum(bool(dispatch_paths(algorithm)) for algorithm in entries),
        "indexed_entries": sum(count for algorithm, count in entries.items() if dispatch_paths(algorithm)),
        "entries_with_extracted_profile": sum(tables.values()),
        "entries_with_raw_profile_only": sum(raw_only.values()),
        "entries_with_unresolved_profile_parameters": sum(unresolved_parameters.values()),
        "unresolved_dispatch": {name: entries[name] for name in sorted(entries) if not dispatch_paths(name)},
        "algorithms": [
            {
                "algorithm": algorithm,
                "catalog_entries": entries[algorithm],
                "entries_with_extracted_profile": tables[algorithm],
                "entries_with_raw_profile_only": raw_only[algorithm],
                "entries_with_unresolved_profile_parameters": unresolved_parameters[algorithm],
                "dispatch": dispatch_paths(algorithm),
            }
            for algorithm in sorted(entries)
        ],
    }
