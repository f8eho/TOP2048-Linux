"""Matrice de migration du catalogue TOP2048, sans accès USB."""

import hashlib
import json
from collections import Counter, defaultdict
from contextlib import closing

from .catalog import OPERATIONS
from .logic_test import LIBRARY_HASHES, library_records, record_name, scan_gate_profiles
from .programmer import Programmer
from .serial_eeprom import AK64SCI_PROFILES
from .topwin_metadata import recovered_profile


ORIGINAL_OPERATIONS = {
    "read": ("ReadClick", "ReadRom", "ReadToFileClick"),
    "blank-check": ("BlankClick",),
    "verify": ("VerifyClick",),
    "write": ("WriteClick",),
    "erase": ("EraseClick",),
    "read-id": ("IDClick", "ReadIDClick", "MFGClick", "btnMFG1Click"),
    "read-configuration": ("RdConfigClick", "ReadConfigClick"),
    "write-configuration": ("WtConfigClick", "WrConfigClick", "ConfigClick"),
    "read-data": ("RdDataClick",),
    "write-data": ("WrDataClick",),
    "read-fuses": ("ReadFuseClick",),
    "write-fuses": ("WtFuseClick",),
    "protection": ("SecrityClick", "SecurityClick", "SecuClick", "ProtectClick",
                   "UnprotectClick", "UnProtectClick", "UnProtectChipClick"),
    "read-status": ("ReadStatusClick",),
    "write-status": ("WriteStatusClick",),
    "read-calibration": ("RdCalibrateClick",),
    "write-otp": ("WrOTProwClick",),
}
HANDLER_OPERATIONS = {
    handler: operation for operation, handlers in ORIGINAL_OPERATIONS.items() for handler in handlers
}
LOGIC_BENCH = {
    "74xx00": "74LS00, puce NAND marquée 9002",
    "4016": "HEF4016B",
    "4011": "CD4011B",
    "4069": "CD4069",
    "4071": "CD4071",
    "4013": "CD4013",
    "4001": "CD4001",
    "4002": "CD4002",
    "4053": "74HC4053 après réparation de Z17",
    "74120N": "74120N",
    "74xx137": "74LS137N",
    "74xx138": "74LS138",
    "4020": "4020",
    "40194": "CD40194BE",
}


def binary_evidence(analysis, algorithm):
    """Les noms de méthodes donnent des points d'entrée à confirmer par profil."""
    branches = []
    for branch in analysis["families"].get(algorithm, ()):
        form = analysis["forms"][branch["vmt_va"]]
        handlers = defaultdict(dict)
        for name, address in form["methods"].items():
            if operation := HANDLER_OPERATIONS.get(name):
                handlers[operation][name] = address
        bitstreams = set()
        for address in branch["scanned_functions"]:
            for site in analysis["functions"][address]["transport_sites"]:
                if bitstream := site.get("bitstream"):
                    bitstreams.add(bitstream)
        branches.append({
            "selector": branch["selector_va"],
            "form": form["class"],
            "initializers": [candidate["va"] for candidate in branch["initializer_candidates"]],
            "handler_candidates": dict(handlers),
            "bitstream_candidates": sorted(bitstreams),
        })
    return branches


def file_sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def migration_report(catalog, analysis_path):
    analysis = json.loads(analysis_path.read_text(encoding="utf-8"))
    source = catalog.active_source()
    directory = source.parent
    executable_digest = file_sha256(directory / "TopWinEn.exe")
    if analysis["executable_sha256"] != executable_digest:
        raise ValueError("Le rapport de désassemblage ne correspond pas au binaire TopWin actif.")
    source_names = (source.name, "TopWinEn.exe", *LIBRARY_HASHES)
    digests = {name: file_sha256(directory / name) for name in source_names}
    bitstreams = {path.name: file_sha256(path) for path in sorted((directory / "Blib").glob("*.bit"))}
    for (filename, _), _, _ in AK64SCI_PROFILES.values():
        path = directory / "v3.50/Blib" / filename
        if path.is_file():
            bitstreams[path.relative_to(directory).as_posix()] = file_sha256(path)

    devices = catalog.entries()
    programmer = Programmer.from_catalog(catalog, devices)
    with closing(catalog.connect()) as connection:
        validation = defaultdict(lambda: defaultdict(list))
        for row in connection.execute(
            "SELECT fingerprint, operation, marked_part, evidence FROM validations "
            "ORDER BY fingerprint, operation, marked_part"
        ):
            validation[row["fingerprint"]][row["operation"]].append(
                {"marked_part": row["marked_part"], "evidence": row["evidence"]}
            )

    families = {}
    entries = []
    for device in devices:
        if device.algorithm not in families:
            families[device.algorithm] = binary_evidence(analysis, device.algorithm)
        branches = families[device.algorithm]
        metadata = recovered_profile(device) or {}
        implemented = {operation for operation in OPERATIONS if programmer.supports(device, operation)}
        operations = set(implemented)
        for branch in branches:
            operations.update(branch["handler_candidates"])
        if not operations:
            operations.add("read")
        status = {}
        for operation in sorted(operations):
            proofs = validation.get(device.fingerprint, {}).get(operation, [])
            if operation in implemented:
                status[operation] = {"state": "qualified" if proofs else "implemented"}
                if proofs:
                    status[operation]["bench_evidence"] = proofs
            else:
                if not branches:
                    reason = "unresolved_dispatch"
                elif metadata.get("unresolved_parameters"):
                    reason = "unresolved_profile_parameters"
                elif metadata.get("raw_only"):
                    reason = "raw_profile_requires_interpretation"
                elif not metadata:
                    reason = "profile_not_extracted"
                else:
                    reason = "operation_or_electrical_variant_not_reconstructed"
                status[operation] = {"state": "catalogued", "blocker": reason}
        entries.append({
            "fingerprint": device.fingerprint,
            "reference": device.reference,
            "manufacturer": device.manufacturer,
            "algorithm": device.algorithm,
            "profile": device.profile,
            "profile_address": metadata.get("record_va"),
            "line": device.line,
            "operations": status,
        })

    logical_profiles = scan_gate_profiles(directory)
    logic = {}
    for library in LIBRARY_HASHES:
        for _, record, count in library_records((directory / library).read_bytes()):
            if not record.isdigit():
                continue
            name = record_name(library, record)
            if name in logical_profiles:
                logic[name] = {"state": "implemented"}
            else:
                reason = "no_original_vectors" if not count else "unresolved_power_or_placement"
                logic[name] = {"state": "catalogued", "blocker": reason}
    for name, profile in logical_profiles.items():
        if profile.library is None:
            logic[name] = {"state": "implemented", "source": "native"}
    if (directory.parent / "ROADMAP.md").is_file():
        for name, marked_part in LOGIC_BENCH.items():
            if name in logical_profiles:
                logic[name].update(state="qualified", marked_part=marked_part,
                                   bench_evidence="ROADMAP.md#priorité-actuelle--test-des-circuits-logiques-ttl-et-cmos")

    return {
        "sha256": {"sources": digests, "bitstreams": bitstreams, "analysis": file_sha256(analysis_path)},
        "summary": {
            "references": len(entries),
            "operation_states": dict(Counter(item["state"] for entry in entries for item in entry["operations"].values())),
            "logic_states": dict(Counter(item["state"] for item in logic.values())),
        },
        "families": families,
        "references": entries,
        "logic": logic,
    }
