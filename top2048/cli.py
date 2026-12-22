"""Interface en ligne de commande de top2048."""

import argparse
import json
import sqlite3
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from .catalog import OPERATIONS, Catalog, default_database
from .logic_test import gate_profile, scan_gate_profiles, test_gates
from .mc68705 import check_p3_dump
from .migration import migration_report
from .p27 import BITSTREAM_NAME, P27_PROFILES, check_fpga, profile_report, read_cycle_empty
from .parallel_flash import flash_read_cycle_empty
from .programmer import READ_OPERATIONS, Programmer, write_buffer
from .serial_eeprom import SERIAL_VCC_MV
from .topwin_metadata import coverage_report, dispatch_paths, recovered_profile
from .usb_transport import ProgrammerError, identify, probe


def parser():
    cli = argparse.ArgumentParser(prog="top2048", description="Catalogue et pilotage du TOP2048.")
    cli.add_argument("--db", type=Path, default=default_database(), help="Base SQLite locale")
    sub = cli.add_subparsers(dest="command", required=True)
    importer = sub.add_parser("import-catalog", help="Importer les listes TopWin")
    importer.add_argument("source", type=Path)
    importer.add_argument("--backup", type=Path)
    sub.add_parser("catalog-report", help="Afficher le bilan détaillé de l'import")
    sub.add_parser("p27-profiles", help="Afficher les profils P27 extraits et leur couverture")
    sub.add_parser("topwin-profiles", help="Afficher la couverture de l'extraction TopWin")
    migration = sub.add_parser("migration-report", help="Afficher la matrice des opérations TopWin et Linux")
    migration.add_argument("--analysis", type=Path, required=True, help="Rapport de désassemblage TopWin En 2.52")
    p3_dump = sub.add_parser("mc68705-check-dump", help="Vérifier hors ligne un dump S19 de MC68705P3")
    p3_dump.add_argument("input", type=Path)
    p3_dump.add_argument("--compare", type=Path, help="Comparer à un second dump S19")
    sub.add_parser("probe", help="Inspecter les descripteurs du périphérique USB")
    sub.add_parser("identify", help="Lire le nom envoyé par le programmateur, support ZIF vide")
    ram = sub.add_parser("test-6264", help="Test destructif SRAM 6264 DIP28 à 5 V")
    ram.add_argument("--confirm", required=True, action="store_true", help="Accepter la perte du contenu")
    sub.add_parser("logic-list", help="Lister les circuits des bibliothèques logiques TopWin")
    logic = sub.add_parser("logic-test", help="Tester un circuit logique 74xx/40xx/45xx des bibliothèques TopWin")
    logic.add_argument("--chip", required=True, help="Référence du circuit (ex. 74LS00, CD4011B, HEF4016B, 40194, 4511)")
    logic.add_argument("--vector", type=int, help="Tester uniquement le vecteur numéroté indiqué")
    logic.add_argument("--hold-seconds", type=float, default=0,
                       help="Maintenir le vecteur avant la lecture (de 0 à 60 s)")
    mode = logic.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true", help="Afficher les vecteurs et le placement sans USB")
    mode.add_argument("--zif-empty", dest="logic_zif_empty", action="store_true",
                      help="Exécuter le cycle à vide pour une mesure, sans verdict sur une puce")
    for name, description in (
        ("fpga-check", "Tester le chargement de la configuration FPGA au banc"),
        ("p27-read-cycle", "Tester les transferts d'un profil P27 sans composant"),
        ("flash-read-cycle", "Tester les transferts des Flash DIP32 V29C51002T/W29C020 sans composant"),
    ):
        bench = sub.add_parser(name, help=description)
        if name == "flash-read-cycle":
            bench.add_argument("--chip", required=True, help="Référence ou marquage de la Flash")
        else:
            bench.add_argument("--bitstream", type=Path, required=True)
        bench.add_argument("--zif-empty", action="store_true", help="Confirmer que le support ZIF est vide")
        if name == "p27-read-cycle":
            bench.add_argument("--profile", type=int, default=8, choices=P27_PROFILES,
                               help="Numéro du profil TopWin (8 par défaut)")
        if name != "fpga-check":
            bench.add_argument("--hold-seconds", type=float, default=0,
                               help="Pause de mesure à adresse zéro, de 0 à 5 s")
    listing = sub.add_parser("list", help="Chercher dans le catalogue de circuits")
    listing.add_argument("query", nargs="?", default="")
    listing.add_argument("--source", choices=("active", "backup"), default="active")
    listing.add_argument("--readable", action="store_true", help="Limiter aux lectures USB disponibles")
    info = sub.add_parser("info", help="Afficher une référence, ses paramètres et sa validation")
    info.add_argument("chip")
    validation = sub.add_parser("record-validation", help="Consigner le résultat positif d'un essai")
    validation.add_argument("chip")
    validation.add_argument("operation", choices=OPERATIONS)
    validation.add_argument("--marked-part", required=True, help="Marquage exact du circuit testé")
    validation.add_argument("--evidence", required=True, help="Référence du relevé, de la capture ou du dump")
    for operation in OPERATIONS:
        command = sub.add_parser(operation)
        command.add_argument("--chip", required=True)
        if operation == "read":
            command.add_argument("--output", type=Path, required=True)
        if operation in READ_OPERATIONS or operation in ("write", "erase"):
            command.add_argument("--vcc-mv", type=int, choices=SERIAL_VCC_MV,
                                 help="Tension d'alimentation pour les profils à VCC réglable")
        if operation in ("write", "verify"):
            command.add_argument("--input", type=Path, required=True)
        if operation in ("write", "erase"):
            command.add_argument("--confirm", action="store_true", help="Confirmer la modification de la puce")
    sub.add_parser("gui", help="Ouvrir l'interface Qt")
    return cli


def dump(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def main(argv=None):
    cli = parser()
    args = cli.parse_args(argv)
    catalog = Catalog(args.db)
    try:
        if args.command == "mc68705-check-dump":
            dump(check_p3_dump(args.input, args.compare))
            return 0
        if args.command == "probe":
            devices = probe()
            if not devices:
                raise ProgrammerError("Aucun périphérique USB 2471:0853 détecté.")
            dump([asdict(device) for device in devices])
            return 0
        if args.command == "identify":
            response = identify()
            dump({"model": "TOP2048", "reported_name": response[:16].decode("ascii", "replace").strip(),
                  "response_hex": response.hex(" ")})
            return 0
        if hasattr(args, "zif_empty") and not args.zif_empty:
            cli.error("Confirmer que le support est vide avec --zif-empty.")
        if args.command in ("fpga-check", "p27-read-cycle"):
            if args.command == "fpga-check":
                dump(check_fpga(args.bitstream))
            else:
                dump(read_cycle_empty(args.bitstream, args.hold_seconds, args.profile))
            return 0
        if args.command == "import-catalog":
            from .assets import import_bundle
            if args.backup or args.source.suffix.lower() == ".lst":
                dump(catalog.import_files(args.source, args.backup))
            else:
                dump(import_bundle(catalog, args.source))
            return 0
        if args.command == "gui":
            from .gui import launch
            return launch(catalog)
        catalog.initialize()
        if args.command == "test-6264":
            from .sram6264 import run_6264
            report = run_6264(catalog.resource_directory())
            dump(report)
            return int(not report["passed"])
        if args.command == "logic-list":
            profiles = scan_gate_profiles(catalog.resource_directory())
            dump([{"name": profile.name, "library": profile.library, "pins": profile.pins}
                  for profile in sorted(profiles.values(), key=lambda item: (item.library or "", item.name))])
            return 0
        if args.command == "logic-test":
            directory = catalog.resource_directory()
            report = test_gates(directory, gate_profile(args.chip, directory),
                                plan=args.plan, zif_empty=args.logic_zif_empty,
                                vector_number=args.vector, hold_seconds=args.hold_seconds)
            dump(report)
            return int(report.get("passed") is False)
        if args.command == "catalog-report":
            dump(catalog.report())
            return 0
        if args.command == "p27-profiles":
            dump(profile_report(catalog.entries()))
            return 0
        if args.command == "migration-report":
            dump(migration_report(catalog, args.analysis))
            return 0
        if args.command == "topwin-profiles":
            devices = catalog.entries(include_additions=False)
            programmer = Programmer.from_catalog(catalog, devices)
            report = coverage_report(devices)
            read_counts = Counter(device.algorithm for device in devices if programmer.supports(device, "read"))
            write_counts = Counter(device.algorithm for device in devices if programmer.supports(device, "write"))
            erase_counts = Counter(device.algorithm for device in devices if programmer.supports(device, "erase"))
            report["entries_with_usb_read"] = read_counts.total()
            report["entries_with_usb_write"] = write_counts.total()
            report["entries_with_usb_erase"] = erase_counts.total()
            for row in report["algorithms"]:
                row["entries_with_usb_read"] = read_counts[row["algorithm"]]
                row["entries_with_usb_write"] = write_counts[row["algorithm"]]
                row["entries_with_usb_erase"] = erase_counts[row["algorithm"]]
            dump(report)
            return 0
        if args.command == "list":
            devices = catalog.entries(args.source)
            if args.readable:
                programmer = Programmer.from_catalog(catalog, devices)
                devices = [device for device in devices if programmer.supports(device, "read")]
            for device in devices:
                if device.matches(args.query):
                    print(f"{device.fingerprint[:12]}  {device.category:21} "
                          f"{device.label:38} {device.algorithm} {device.profile}")
            return 0
        device = catalog.resolve(args.chip)
        if args.command == "flash-read-cycle":
            bitstream = catalog.resource_directory() / "Blib" / BITSTREAM_NAME
            dump(flash_read_cycle_empty(bitstream, device, args.hold_seconds))
            return 0
        vcc_mv = getattr(args, "vcc_mv", None)
        programmer = Programmer.from_catalog(catalog, [device], serial_vcc_mv=vcc_mv)
        profile = programmer.profile(device)
        if args.command == "info":
            dump({**asdict(device), "category": device.category,
                  "recovered_profile": recovered_profile(device),
                  "topwin_dispatch": dispatch_paths(device.algorithm),
                  "usb_read": {"basis": profile.read_basis, "capacity_bytes": profile.capacity,
                               "placement": profile.placement,
                               "voltages_mv": profile.read_voltages_mv, "vcc_mv": profile.read_vcc_mv,
                               "vcc_source": profile.read_vcc_source}
                  if programmer.supports(device, "read") else None,
                  "enabled_operations": [operation for operation in OPERATIONS
                                         if programmer.supports(device, operation)],
                  "validations": [dict(row) for row in catalog.validation(device)]})
            return 0
        if args.command == "record-validation":
            catalog.record_validation(device, args.operation, args.marked_part, args.evidence)
            print("Essai enregistré.")
            return 0
        if not programmer.supports(device, args.command):
            programmer.execute(device, args.command)  # Same diagnostic as the GUI.
        if vcc_mv is not None and not profile.read_voltages_mv:
            raise ProgrammerError("Ce profil utilise une tension d'alimentation fixe.")
        if args.command == "write" and not args.confirm:
            cli.error("Confirmer la programmation avec --confirm.")
        if args.command == "erase" and not args.confirm:
            cli.error("Confirmer l'effacement complet avec --confirm.")
        data = args.input.read_bytes() if hasattr(args, "input") else None
        result = programmer.execute(device, args.command, data,
                                    progress=lambda message: print(message, file=sys.stderr))
        if args.command == "read":
            write_buffer(args.output, result)
            print(f"{len(result)} octets enregistrés dans {args.output}")
        elif args.command == "blank-check":
            print(f"{profile.capacity} octets lus à FF.")
        elif args.command == "verify":
            print(f"{profile.capacity} octets identiques au fichier de référence.")
        elif args.command == "erase":
            print(f"Effacement complet vérifié. {profile.capacity} octets lus à FF.")
        else:
            print("Opération terminée et vérifiée.")
        return 0
    except (ImportError, OSError, sqlite3.Error, ValueError, ProgrammerError) as error:
        print(f"top2048 : {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
