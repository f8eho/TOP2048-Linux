"""Contrôles communs aux opérations matérielles."""

import os
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Callable, ContextManager, Protocol

from .catalog import ALIASES, I2C_ADDITIONS, Device
from .dallas_sram import dallas_sram_reader
from .mcs51_parallel import CODE_ALGORITHMS, mcs51_reader
from .p27 import BITSTREAM_NAME, P27_BENCH_PROFILES, P27_PROFILES, read_p27
from .p2816 import P2816_PROFILES, P2816Driver, read_p2816, supports_write as p2816_supports_write
from .p29f640 import flash_read_config, read_p29f640
from .parallel_flash import (
    ALGORITHMS as PARALLEL_FLASH_ALGORITHMS, EXTENDED_READ_PROFILES,
    parallel_eeprom_reader, parallel_flash_reader, parallel_flash_writer,
)
from .parallel_flash import has_dip32_flash_pinout
from .serial_eeprom import (
    AT25_CAPACITIES, SPI_FLASH_CAPACITIES, AT25Driver, AT25FlashDriver, BITSTREAMS, P24Driver, P93Driver,
    SERIAL_VCC_MV, W25Q32JV_CAPACITY, ak64sci_reader, read_ak64sci, read_spi_flash, read_w25q32jv, serial_profile,
)
from .sst89 import sst89_reader
from .topwin_metadata import (
    EEPROM28_FIELDS, EEPROM28_READ_ALIASES, P24_PROFILE_CORRECTIONS, P93_PROFILE_CONFLICTS, SST89_ALGORITHMS,
    recovered_profile,
)
from .usb_transport import ProgrammerError, WriteNotStarted
from .wide_memory import wide_memory_reader

READ_BASIS_LABELS = {
    "bench_sequence": "Séquence de lecture mesurée au banc",
    "reconstructed": "Lecture reconstruite à partir de TopWin",
    "datasheet": "Séquence adaptée d’après la fiche constructeur, à qualifier au banc",
}
READ_OPERATIONS = frozenset({"read", "verify", "blank-check"})


class ChipSession(Protocol):
    def read(self) -> bytes: ...
    def write(self, data: bytes) -> None: ...


class Driver(Protocol):
    def open(self, profile: "ChipProfile") -> ContextManager[ChipSession]: ...


@dataclass(frozen=True)
class ChipProfile:
    capacity: int
    operations: frozenset[str]
    driver: Driver
    placement: str
    read_basis: str = "reconstructed"
    read_voltages_mv: tuple[int, ...] = ()
    read_vcc_mv: int = 5000
    read_vcc_source: str = "Séquence de lecture TopWin"


@dataclass(frozen=True)
class ReadOnlyDriver:
    read_chip: Callable[[], bytes]

    @contextmanager
    def open(self, profile):
        yield self

    def read(self):
        return self.read_chip()

    def write(self, data):
        raise ProgrammerError("L'écriture reste à qualifier pour ce profil.")


def write_buffer(path, data):
    destination = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def dip_placement(name, pins, pin_one=None):
    contact = 25 - pins // 2
    pin_label = f" ({pin_one})" if pin_one else ""
    return (
        f"{name}, DIP{pins}. Vue du dessus, levier du ZIF à gauche. "
        "Caler la puce à droite, encoche tournée vers le levier. "
        f"Depuis le levier, la broche 1{pin_label} est au {contact}ᵉ contact du bas, "
        f"la broche {pins} (VCC) au {contact}ᵉ du haut."
    )


class Programmer:
    def __init__(self, profiles=None):
        self.profiles = {} if profiles is None else profiles

    @classmethod
    def from_catalog(cls, catalog, devices=None, serial_vcc_mv=None):
        return cls.from_resources(catalog.resource_directory(),
                                  catalog.entries() if devices is None else devices, serial_vcc_mv)

    @classmethod
    def from_resources(cls, directory, devices, serial_vcc_mv=None):
        blib = directory / "Blib"
        bitstream = blib / BITSTREAM_NAME
        has_parallel_bitstream = bitstream.is_file()
        flash_assets = {path.name.casefold(): path for path in blib.glob("*") if path.is_file()}
        serial_paths = {name: blib / spec[0] for name, spec in BITSTREAMS.items()
                        if (blib / spec[0]).is_file()}
        measured_parts = {
            ALIASES["mbm276430"]: ("MBM2764-30", "VPP"),
            ALIASES["m2751225f1"]: ("ST M27512-25F1", "A15"),
        }
        profiles = {}
        for device in devices:
            if device.line is None and device.algorithm == "I2C24":
                if asset := serial_paths.get("P24"):
                    config = I2C_ADDITIONS[device.reference]
                    placement = dip_placement("Adaptateur de " + device.label, 8)
                    placement += (
                        f" Utiliser un adaptateur au brochage DIP8 du circuit. Sur l’adaptateur, "
                        f"relier à VSS {config.address_pins_to_vss} et WP (7), en isolant ces broches du ZIF. "
                        "VSS sur la broche 4, SDA sur la 5, SCL sur la 6 et VCC sur la 8."
                    )
                    if config.address_pin_to_vcc:
                        placement += f" Relier {config.address_pin_to_vcc} à VCC en l’isolant du ZIF."
                    driver = P24Driver(asset, 3300, config.capacity, page_size=16, bank_shift=config.bank_shift)
                    profiles[device.fingerprint] = ChipProfile(
                        config.capacity, READ_OPERATIONS | {"write"}, driver,
                        placement, "datasheet", read_vcc_mv=3300, read_vcc_source="Fiche Microchip",
                    )
                continue
            if device.line is None and device.algorithm == "SPI25" and device.reference == "W25Q32JVSSIQ":
                if asset := serial_paths.get("AT25SPI"):
                    placement = dip_placement("Adaptateur de " + device.label, 8, "/CS")
                    placement += (
                        " Adaptateur SOIC8 208 mil vers DIP8. Avec une résistance de 10 kΩ par broche, "
                        "tirer IO2 (3) et IO3 (7) à VCC (8) en les isolant du ZIF. "
                        "DO sur la broche 2, VSS sur la 4, DI sur la 5 et CLK sur la 6."
                    )
                    profiles[device.fingerprint] = ChipProfile(
                        W25Q32JV_CAPACITY, READ_OPERATIONS, ReadOnlyDriver(partial(read_w25q32jv, asset, 3300)),
                        placement, "datasheet", read_vcc_mv=3300, read_vcc_source="Fiche Winbond",
                    )
                continue
            if device.algorithm in CODE_ALGORITHMS | SST89_ALGORITHMS:
                reader_config = sst89_reader if device.algorithm in SST89_ALGORITHMS else mcs51_reader
                config = reader_config(flash_assets, device)
                if config:
                    capacity, volts, placement, read_chip = config
                    voltage_source = "Fiche SyncMOS" if device.algorithm == "SM59264" else "Séquence de lecture TopWin"
                    profiles[device.fingerprint] = ChipProfile(
                        capacity, frozenset({"read", "verify"}), ReadOnlyDriver(read_chip), placement,
                        read_vcc_mv=volts, read_vcc_source=voltage_source,
                    )
                continue
            if device.algorithm == "P29F640":
                config = flash_read_config(device)
                if config and (flash_path := flash_assets.get(config.filename.casefold())):
                    read_chip = lambda path=flash_path, config=config: read_p29f640(
                        path, config.capacity, config.vcc_mv, config.number
                    )
                    placement = dip_placement(device.label, 32)
                    if config.adapter:
                        placement = (
                            f"{device.label}, {config.package}. Adaptateur {config.adapter}. "
                            "Suivre les repères de la broche 1 du circuit et de l’adaptateur."
                        )
                    profiles[device.fingerprint] = ChipProfile(
                        config.capacity, READ_OPERATIONS, ReadOnlyDriver(read_chip), placement,
                        read_vcc_mv=config.vcc_mv, read_vcc_source="Catalogue TopWin",
                    )
                continue
            if device.algorithm in ("F640", "I27CX"):
                config = wide_memory_reader(flash_assets, device)
                if config:
                    capacity, volts, placement, read_chip = config
                    profiles[device.fingerprint] = ChipProfile(
                        capacity, READ_OPERATIONS, ReadOnlyDriver(read_chip), placement,
                        read_vcc_mv=volts, read_vcc_source="Catalogue TopWin",
                    )
                continue
            if device.algorithm == "ACTRANS25":
                params = dict(device.parameters)
                expected_profiles = {"ACTRANS": 1, "ATMEL": 2}
                expected_voltages = {"ACTRANS": {"3300", "5000"}, "ATMEL": {"3300"}}
                fields = (recovered_profile(device) or {}).get("raw_fields", {})
                if ((asset := serial_paths.get("AT25SPI")) and not device.unknown
                        and "*" not in device.reference and "@" not in device.reference
                        and device.profile == expected_profiles.get(device.manufacturer)
                        and fields.get("0x350") == 24 and fields.get("0x354") == 20
                        and params.get("pkg") == "24"
                        and params.get("vcc") in expected_voltages.get(device.manufacturer, ())
                        and params.get("len") in tuple(map(str, SPI_FLASH_CAPACITIES))):
                    capacity, volts = int(params["len"]), int(params["vcc"])
                    flash_ids = {
                        ("AT25F1024A", 131072): b"\x1f\x60",
                        ("AT25F2048", 262144): b"\x1f\x63",
                    }
                    flash_id = flash_ids.get((device.reference, capacity))
                    operations = READ_OPERATIONS
                    driver = ReadOnlyDriver(partial(read_spi_flash, asset, capacity, volts))
                    if device.manufacturer == "ATMEL" and params.get("pag") == "256" and flash_id:
                        operations |= {"write", "erase"}
                        driver = AT25FlashDriver(asset, capacity, volts, flash_id)
                    profiles[device.fingerprint] = ChipProfile(
                        capacity, operations, driver,
                        dip_placement(device.label, 8, "/CS"),
                        read_vcc_mv=volts, read_vcc_source="Catalogue TopWin",
                    )
                continue
            if device.algorithm == "AT25SPI":
                if (asset := serial_paths.get("AT25SPI")) and not device.unknown and "*" not in device.reference:
                    params = dict(device.parameters)
                    if (device.profile == 1 and params.get("pkg") == "24"
                            and params.get("len") in tuple(map(str, AT25_CAPACITIES))
                            and params.get("vcc") in ("2500", "3300", "5000")):
                        capacity, volts = int(params["len"]), int(params["vcc"])
                        page_size = int(params["pag"]) if params.get("pag") in ("8", "16", "32") else 0
                        delay = int(params["dly"]) if params.get("dly", "").isdecimal() else 0
                        operations = READ_OPERATIONS
                        if page_size and delay and capacity % page_size == 0:
                            operations |= {"write"}
                        profiles[device.fingerprint] = ChipProfile(
                            capacity, operations, AT25Driver(asset, capacity, volts, page_size, delay),
                            dip_placement(device.label, 8), read_vcc_mv=volts, read_vcc_source="Catalogue TopWin",
                        )
                continue
            if device.algorithm == "AK64SCI":
                if config := ak64sci_reader(blib.parent, device):
                    path, capacity = config
                    placement = (
                        "Utiliser un adaptateur CMS vers DIP8 à numérotation directe. "
                        "Levier du ZIF en haut, vue du dessus. "
                    )
                    if device.profile == 1:
                        placement += "Profil STD. Broche 1 sur Z21, repère vers le levier. VCC sur Z28, GND sur Z25."
                    else:
                        placement += "Profil AF. Broche 1 sur Z30, repère vers le fond. VCC sur Z31, GND sur Z18."
                    profiles[device.fingerprint] = ChipProfile(
                        capacity, READ_OPERATIONS, ReadOnlyDriver(partial(read_ak64sci, path, device.profile, capacity)),
                        placement, read_vcc_source="Catalogue TopWin",
                    )
                continue
            if device.algorithm in ("P24", "P93", "P93X16"):
                serial = cls.serial_reader(device, serial_paths, serial_vcc_mv)
                if serial is not None:
                    profiles[device.fingerprint] = serial
                continue
            if not has_parallel_bitstream:
                continue
            if device.algorithm == "DSRAM":
                if config := dallas_sram_reader(bitstream, device):
                    capacity, pins, read_chip = config
                    placement = dip_placement(device.label, pins)
                    placement += " Utiliser le boîtier DIP indiqué, câblé comme dans la fiche Dallas."
                    profiles[device.fingerprint] = ChipProfile(
                        capacity, READ_OPERATIONS, ReadOnlyDriver(read_chip), placement,
                        read_vcc_mv=5000, read_vcc_source="Fiche constructeur et catalogue TopWin",
                    )
                continue
            if device.algorithm in EEPROM28_FIELDS or device.algorithm in EEPROM28_READ_ALIASES:
                if config := parallel_eeprom_reader(bitstream, device):
                    capacity, volts, pins, read_chip = config
                    pin_one = {8192: "NC", 32768: "A14", 524288: "A18"}.get(capacity)
                    placement = dip_placement(device.label, pins, pin_one)
                    controls = "/CE 20, /OE 22, /WE 27" if pins == 28 else "/CE 22, /OE 24, /WE 31"
                    placement += f" Broches de contrôle ({controls})."
                    placement += f" Pour un boîtier CMS, utiliser un adaptateur au brochage DIP{pins} indiqué."
                    profiles[device.fingerprint] = ChipProfile(
                        capacity, READ_OPERATIONS, ReadOnlyDriver(read_chip), placement,
                        read_basis="datasheet" if device.algorithm in EEPROM28_READ_ALIASES else "reconstructed",
                        read_vcc_mv=volts, read_vcc_source="Fiche constructeur et catalogue TopWin",
                    )
                continue
            if device.algorithm in PARALLEL_FLASH_ALGORITHMS:
                config = parallel_flash_reader(bitstream, device)
                if config:
                    capacity, volts, read_chip = config
                    write_driver = parallel_flash_writer(bitstream, device, volts)
                    operations = READ_OPERATIONS | {"write", "erase"} if write_driver else READ_OPERATIONS
                    placement = dip_placement(device.label, 32)
                    if device.algorithm == "SST29XF" and device.reference.startswith(("SST39LF", "SST39VF")):
                        placement = (
                            "Utiliser un adaptateur correspondant au boîtier de la puce, "
                            "avec sortie au brochage Flash JEDEC DIP32. "
                            "Le placement ci-dessous concerne la sortie de l'adaptateur. " + placement
                        )
                    elif device.algorithm == "SST29XF" and device.reference.startswith("SST39SF"):
                        placement += " Pour un boîtier CMS, utiliser un adaptateur au brochage Flash JEDEC DIP32."
                    elif has_dip32_flash_pinout(device):
                        placement += " Broches de contrôle du DIP32 (/CE 22, /OE 24, /WE 31, GND 16)."
                    elif device.algorithm == "AT29CX":
                        placement += " Pour un boîtier CMS, utiliser un adaptateur au brochage Flash JEDEC DIP32."
                    elif device.algorithm == "SST27SF":
                        pins = 28 if device.profile <= 2 else 32
                        pin_one = {1: "VPP", 2: "A15"}.get(device.profile, "VPP")
                        placement = dip_placement(device.label, pins, pin_one)
                        placement += f" Pour un boîtier CMS, utiliser un adaptateur câblé comme le DIP{pins} de cette référence."
                    elif device.algorithm == "AT29C256":
                        placement = dip_placement(device.label, 28, "/WE")
                        placement += " Pour un boîtier CMS, utiliser un adaptateur câblé comme le DIP28 de l’AT29C256."
                    elif device.algorithm in EXTENDED_READ_PROFILES:
                        if device.algorithm == "PW27":
                            placement = dip_placement(device.label, 28, "A15")
                            placement += " /CE en broche 20, /OE/VPP en broche 22."
                            placement += " Pour un boîtier CMS, utiliser un adaptateur câblé comme le DIP28 du W27E512."
                        else:
                            pin_one = {
                                "28F001BX-T": "VPP", "28F001BX-B": "VPP",
                                "MX29F001T/B": "NC", "MX29F002T/B": "/RESET",
                                "MX29F040": "A18", "MX29F004T/B": "A18",
                                "SST28SF040A": "A18", "SST28VF040A": "A18",
                            }.get(device.reference)
                            placement = dip_placement(device.label, 32, pin_one)
                            placement += " Pour un boîtier CMS, utiliser un adaptateur câblé comme le DIP32 de cette référence."
                    profiles[device.fingerprint] = ChipProfile(
                        capacity, operations, write_driver or ReadOnlyDriver(read_chip),
                        placement, read_vcc_mv=volts, read_vcc_source="Catalogue TopWin",
                    )
                continue
            identity = (device.manufacturer, device.reference, device.algorithm, device.profile)
            if device.parameters or device.unknown or "*" in device.reference:
                continue
            basis = "reconstructed"
            operations = READ_OPERATIONS
            name, pin_one = device.label, None
            number = device.profile
            if device.algorithm == "P27" and number in P27_PROFILES:
                # TopWin's TMS2564 entry points to the JEDEC 2764 wiring.
                if device.manufacturer == "TI" and device.reference == "TMS2564-25V":
                    continue
                fields = P27_PROFILES[number]
                driver = ReadOnlyDriver(lambda number=number: read_p27(bitstream, profile_number=number))
                if number in P27_BENCH_PROFILES:
                    basis = "bench_sequence"
                if identity in measured_parts:
                    name, pin_one = measured_parts[identity]
            elif device.algorithm == "P2816" and number in P2816_PROFILES:
                fields = P2816_PROFILES[number]
                if p2816_supports_write(fields):
                    operations |= {"write"}
                    driver = P2816Driver(bitstream, number)
                else:
                    driver = ReadOnlyDriver(lambda number=number: read_p2816(bitstream, number))
            else:
                continue
            pins = {32: 24, 34: 28, 36: 32}[fields["vcc_contact"]]
            profiles[device.fingerprint] = ChipProfile(
                fields["capacity_bytes"], operations, driver,
                dip_placement(name, pins, pin_one), basis,
            )
        return cls(profiles)

    @staticmethod
    def serial_reader(device, paths, vcc_mv):
        algorithm, number = device.algorithm, device.profile
        asset = paths.get("P24" if algorithm == "P24" else "P93")
        if asset is None or device.unknown or "*" in device.reference:
            return None
        if device.parameters and (algorithm != "P24" or device.parameters != (("pic", "1"),)):
            return None
        corrected_number = None
        if algorithm == "P24":
            corrected_number = P24_PROFILE_CORRECTIONS.get((device.manufacturer, device.reference, number))
        profile = serial_profile(algorithm, corrected_number or number)
        if profile is None:
            return None
        if algorithm == "P24" and corrected_number:
            driver = P24Driver.from_topwin(asset, 5000, *profile)
            return ChipProfile(profile[0], READ_OPERATIONS | {"write"}, driver, dip_placement(device.label, 8),
                               read_vcc_mv=5000, read_vcc_source="Fiche constructeur et profil corrigé")
        volts = SERIAL_VCC_MV[0] if vcc_mv is None else vcc_mv
        operations = READ_OPERATIONS
        if algorithm == "P24":
            driver = P24Driver.from_topwin(asset, volts, *profile)
            if driver.page_size:
                operations |= {"write"}
        else:
            if algorithm == "P93" and " ".join(device.reference.split()) in P93_PROFILE_CONFLICTS:
                return None
            driver = P93Driver(asset, algorithm, number, volts)
            operations |= {"write"}
        return ChipProfile(
            profile[0], operations, driver, dip_placement(device.label, 8),
            read_voltages_mv=SERIAL_VCC_MV, read_vcc_mv=volts,
            read_vcc_source="Valeur par défaut TopWin" if vcc_mv is None else "Sélection manuelle",
        )

    def profile(self, device: Device):
        return self.profiles.get(device.fingerprint)

    def supports(self, device: Device, operation):
        profile = self.profile(device)
        return profile is not None and operation in profile.operations

    def execute(self, device: Device, operation, data=None, progress=lambda message: None):
        profile = self.profile(device)
        if profile is None or operation not in profile.operations:
            raise ProgrammerError(
                f"{device.label} ({device.algorithm} {device.profile}) : "
                "opération indisponible, profil matériel à qualifier."
            )
        if operation in ("write", "verify") and (data is None or len(data) != profile.capacity):
            raise ProgrammerError(f"Le fichier doit contenir exactement {profile.capacity} octets.")
        if operation in READ_OPERATIONS:
            progress(f"{READ_BASIS_LABELS[profile.read_basis]}.")
            progress(f"VCC de lecture · {profile.read_vcc_mv / 1000:g} V · {profile.read_vcc_source}")
        progress(f"Connexion pour {device.label}…")
        mutation_error = None
        try:
            with profile.driver.open(profile) as session:
                if operation == "write":
                    progress(f"Programmation · VCC {profile.read_vcc_mv / 1000:g} V…")
                    mutation_error = "Programmation interrompue ou non vérifiée."
                    session.write(data)
                elif operation == "erase":
                    progress(f"Effacement complet · {profile.capacity} octets · VCC {profile.read_vcc_mv / 1000:g} V…")
                    mutation_error = "Effacement interrompu ou non vérifié."
                    session.erase()
                progress("Lecture du composant…")
                actual = session.read()
                if len(actual) != profile.capacity:
                    raise ProgrammerError(
                        f"Lecture incomplète : {len(actual)} octets sur {profile.capacity}."
                    )
                if operation == "read":
                    return actual
                expected = b"\xff" * profile.capacity if operation in ("blank-check", "erase") else data
                if actual != expected:
                    address = next(i for i, (a, b) in enumerate(zip(actual, expected)) if a != b)
                    raise ProgrammerError(
                        f"Écart à l'adresse 0x{address:X} : "
                        f"lu 0x{actual[address]:02X}, attendu 0x{expected[address]:02X}."
                    )
        except WriteNotStarted:
            raise
        except (OSError, ProgrammerError) as error:
            if mutation_error:
                raise ProgrammerError(
                    f"{mutation_error} Contenu incertain. {error}"
                ) from error
            if isinstance(error, ProgrammerError):
                raise
            raise ProgrammerError(f"Échange avec le programmateur interrompu : {error}") from error
        return None
