"""Opérations sur les mémoires série via les configurations FPGA de TopWin En 2.52."""

import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .p27 import READ_SETTLE_SECONDS, controller, fpga_frames, load_fpga, packet, stop_read_cycle
from .topwin_metadata import EXTRACTED
from .usb_transport import BulkConnection, ProgrammerError, WriteNotStarted, WriteProtected, open_top_usb

BITSTREAMS = {
    "P24": ("i2c24c.bit", "26894a58edf5d70fffc06cdf75877f87d2b3ccf3a3b972728a936f234e462335"),
    "P93": ("p93cxxx.bit", "e3bb883794fa96392b0aa19e594ea13fd518f1e24b4574d6329f5bbc55c0b8fc"),
    "AT25SPI": ("at25spi.bit", "927df43fa5712bcd0b297e55bc67992454d57ea732766241806bf07b0966dc8a"),
}
SERIAL_VCC_MV = (5000, 3300, 2500)
AK64SCI_PROFILES = {
    1: (("ak6420std.bit", "c039daba854ae81dd51cb834f9d1ff79fad9029e231d21917e40349882ba439d"), 21, 24),
    2: (("ak6420af.bit", "05d7acc955727265d05c6c590e3cbf1aae773d0626282c48997d2e8783a65a23"), 14, 27),
}
AK64SCI_PARTS = {
    (1, 256): {"AK6420AM", "AK6420B"},
    (1, 512): {"AK6440AM", "AK6440B"},
    (1, 1024): {"AK6480AM", "AK6480B", "AK6480CL", "AK6481CH", "AK6481CM"},
    (1, 2048): {"AK6416A", "AK6416AM", "AK6416CH", "AK6416CM"},
    (2, 256): {"AK6420AF"},
    (2, 512): {"AK6440AF"},
    (2, 1024): {"AK6480AF", "AK6480CF"},
}


def ak64sci_reader(source_directory, device):
    params = dict(device.parameters)
    if device.manufacturer != "AKM" or device.unknown or params.get("vcc") != "5000":
        return None
    part = device.reference.split()
    if len(part) != 2:
        return None
    name, organization = part
    for (number, capacity), names in AK64SCI_PARTS.items():
        if (device.profile == number and name in names and params.get("len") == str(capacity)
                and organization == f"{capacity // 2}x16"):
            break
    else:
        return None
    (filename, _), _, _ = AK64SCI_PROFILES[number]
    for directory in (source_directory / "v3.50/Blib", source_directory / "Blib"):
        path = directory / filename
        if path.is_file():
            return path, capacity
    return None


def serial_profile(algorithm, number):
    profile = EXTRACTED["tables"][algorithm]["profiles"].get(str(number))
    if profile is None or (algorithm == "P24" and number == 11):
        return None
    fields = profile["raw_fields"]
    if algorithm == "P24":
        return profile["capacity_bytes"], fields
    last_address = fields["0x330" if algorithm == "P93X16" else "0x32C"]
    scale = fields["0x328"] // 8 if algorithm == "P93" else 1
    return (last_address + 1) * scale, fields


def pin_level(pin, high):
    return bytes((0x08 if high else 0x09, pin))


@contextmanager
def powered_session(path, bitstream, vcc_mv, prelude=b""):
    if vcc_mv not in SERIAL_VCC_MV:
        raise ProgrammerError("Tension de lecture série attendue : 2500, 3300 ou 5000 mV.")
    name, digest = bitstream
    frames = list(fpga_frames(path.read_bytes(), name=name, sha256=digest))
    with open_top_usb() as connection:
        connection.identify()
        try:
            if prelude:
                connection.send(controller(0x15))
                connection.send(controller(0x12))
                connection.send(prelude)
                connection.send(controller(0x19, 0x0F))
            load_fpga(connection, frames)
            connection.send(controller(0x15))
            connection.send(controller(0x17))
            connection.send(controller(0x12))
            connection.send(controller(0x13, vcc_mv // 100))
            yield connection
        finally:
            stop_read_cycle(connection, None)


def settle_serial_supply(connection):
    connection.send(b"\x1a" + controller(0x1F))
    status = connection.query()
    if not status[0] & 1:
        raise ProgrammerError(f"Alimentation refusée par le TOP2048 (statut 0x{status[0]:02X}).")
    time.sleep(READ_SETTLE_SECONDS)


I2C_STOP = (b"\x0a\x12\x01", b"\x0a\x12\x82", b"\x0a\x12\x81")


def i2c_address(address, capacity, bank_shift=1):
    if capacity <= 2048:
        return 0xA0 | ((address >> 7) & 0x0E), bytes((address & 0xFF,))
    # AT24CM01/02 placent la banque à partir du bit 1, 24xx1025 dans le bit 3.
    return 0xA0 | ((address >> 16) << bank_shift), (address & 0xFFFF).to_bytes(2, "big")


def i2c_read_commands(address, capacity, address_only, bank_shift=1):
    # 0x5272D4 and the Slow branch at 0x526421.
    control, word_address = i2c_address(address, capacity, bank_shift)
    commands = []
    if address_only:
        commands.extend((b"\x1e", bytes((0x38, (address << 1) & 0xFF | 1)), b"\x1f"))
    commands.extend((b"\x1e", bytes((0x38, control)), b"\x1f"))
    commands.extend(command for byte in word_address for command in (bytes((0x38, byte)), b"\x1f"))
    commands.extend((b"\x1e", bytes((0x38, control | 1)), b"\x1f", b"\x39"))
    return commands


def i2c_write_commands(address, capacity, data, bank_shift=1):
    # 0x5273C8 and 0x526966, for the standard address path.
    control, word_address = i2c_address(address, capacity, bank_shift)
    outbound = (control, *word_address, *data)
    return (b"\x1e", *(command for byte in outbound for command in (bytes((0x38, byte)), b"\x1f")),
            *I2C_STOP)


@contextmanager
def open_p24(path, vcc_mv, ground, vcc):
    with powered_session(path, BITSTREAMS["P24"], vcc_mv) as connection:
        connection.send(controller(0x16, ground))
        connection.send(pin_level(ground, False))
        connection.send(controller(0x15, vcc))
        connection.send(b"\x1b" + pin_level(vcc, True) * 2)
        settle_serial_supply(connection)
        yield connection


@dataclass(frozen=True)
class P24Session:
    connection: BulkConnection
    capacity: int
    address_only: bool
    page_size: int
    bank_shift: int = 1

    def read(self):
        result = bytearray()
        for offset in range(0, self.capacity, 64):
            commands = (command for address in range(offset, offset + 64)
                        for command in i2c_read_commands(address, self.capacity, self.address_only, self.bank_shift))
            self.connection.send(packet(*commands, b"\x07"))
            result.extend(self.connection.receive(64))
        # 0x527224 returns the I²C lines to their idle state.
        self.connection.send(packet(*I2C_STOP))
        return bytes(result)

    def write(self, data):
        if self.address_only or not self.page_size or len(data) != self.capacity:
            raise ProgrammerError("Géométrie ou taille du fichier P24 incorrecte.")
        for offset in range(0, self.capacity, self.page_size):
            page = data[offset:offset + self.page_size]
            self.connection.send(packet(*i2c_write_commands(offset, self.capacity, page, self.bank_shift)))
            time.sleep(0.020)


@dataclass(frozen=True)
class P24Driver:
    path: Path
    vcc_mv: int
    capacity: int
    page_size: int
    address_only: bool = False
    ground_contact: int = 20
    vcc_contact: int = 24
    bank_shift: int = 1

    @classmethod
    def from_topwin(cls, path, vcc_mv, capacity, fields):
        # 0x52690D divides the catalog page by four in Slow mode.
        address_only = not fields.get("0x337")
        page_size = 0 if address_only or "0x338" not in fields else max(2, fields["0x338"] // 4)
        return cls(path, vcc_mv, capacity, page_size, address_only, fields["0x333"], fields["0x332"])

    @contextmanager
    def open(self, profile):
        with open_p24(self.path, self.vcc_mv, self.ground_contact, self.vcc_contact) as connection:
            yield P24Session(connection, self.capacity, self.address_only, self.page_size, self.bank_shift)


def read_p24(path, number, vcc_mv):
    profile = serial_profile("P24", number)
    if profile is None:
        raise ProgrammerError(f"Profil P24 {number} indisponible.")
    with P24Driver.from_topwin(path, vcc_mv, *profile).open(None) as session:
        return session.read()


def microwire_transfer(value, bits, data_in, clock, select, read_bits=0):
    high_clock, low_clock = pin_level(clock, True), pin_level(clock, False)
    commands = [pin_level(select, True)]
    for bit in reversed(range(bits)):
        commands.extend((pin_level(data_in, bool(value & (1 << bit))), high_clock, low_clock))
    commands.extend((high_clock, low_clock, b"\x01") * read_bits)
    commands.append(pin_level(select, False))
    if read_bits:
        commands.append(b"\x07")
    return packet(*commands)


def microwire_read_commands(address, address_bits, word_bits, data_in, clock, select):
    # 0x43F438 and 0x528CF4. READ opcode 110 and address, MSB first.
    return microwire_transfer((6 << address_bits) | address, address_bits + 3,
                              data_in, clock, select, read_bits=word_bits)


@contextmanager
def open_p93(path, vcc_mv, values):
    address_bits, word_bits, di, do, clock, vcc, ground, auxiliary, org, select = values
    with powered_session(path, BITSTREAMS["P93"], vcc_mv) as connection:
        connection.send(packet(*(pin_level(pin, True) for pin in range(1, 41))))
        connection.send(controller(0x1B, di))
        connection.send(controller(0x1A, do))
        connection.send(packet(pin_level(auxiliary, True), pin_level(clock, False), pin_level(select, False)))
        connection.send(controller(0x16, ground))
        connection.send(pin_level(ground, False))
        connection.send(controller(0x15, vcc))
        connection.send(b"\x1b" + pin_level(vcc, True) + pin_level(org, word_bits == 16))
        settle_serial_supply(connection)
        yield connection


@dataclass(frozen=True)
class P93Session:
    connection: BulkConnection
    capacity: int
    address_bits: int
    word_bits: int
    data_in: int
    clock: int
    select: int

    def read(self):
        result = bytearray()
        for address in range(self.capacity // (self.word_bits // 8)):
            self.connection.send(microwire_read_commands(
                address, self.address_bits, self.word_bits, self.data_in, self.clock, self.select
            ))
            value = 0
            for sample in self.connection.receive(64)[:self.word_bits]:
                value = (value << 1) | (sample & 1)
            result.extend(value.to_bytes(self.word_bits // 8, "little"))
        return bytes(result)

    def transmit(self, value, bits):
        self.connection.send(microwire_transfer(value, bits, self.data_in, self.clock, self.select))

    def write(self, data):
        word_bytes = self.word_bits // 8
        if len(data) != self.capacity or self.capacity % word_bytes:
            raise ProgrammerError("Taille du fichier Microwire incorrecte.")
        address_bits = self.address_bits
        header_bits = address_bits + 3
        # EWEN 10011, WRITE 101, EWDS 10000 (0x43F5DC / 0x528E98).
        self.transmit(0x13 << (address_bits - 2), header_bits)
        try:
            for address in range(self.capacity // word_bytes):
                offset = address * word_bytes
                word = int.from_bytes(data[offset:offset + word_bytes], "little")
                header = (0x05 << address_bits) | address
                self.transmit((header << self.word_bits) | word, header_bits + self.word_bits)
                time.sleep(0.020)
        finally:
            self.transmit(0x10 << (address_bits - 2), header_bits)


@dataclass(frozen=True)
class P93Driver:
    path: Path
    algorithm: str
    number: int
    vcc_mv: int

    @contextmanager
    def open(self, profile):
        capacity, fields = serial_profile(self.algorithm, self.number)
        base = 4 if self.algorithm == "P93X16" else 0
        values = [fields[f"0x{offset + base:X}"] for offset in (0x324, 0x328, *range(0x330, 0x338))]
        address_bits, word_bits, data_in, _, clock = values[:5]
        select = values[-1]
        with open_p93(self.path, self.vcc_mv, values) as connection:
            yield P93Session(connection, capacity, address_bits, word_bits, data_in, clock, select)


def read_p93(path, algorithm, number, vcc_mv):
    if serial_profile(algorithm, number) is None:
        raise ProgrammerError(f"Profil {algorithm} {number} indisponible.")
    with P93Driver(path, algorithm, number, vcc_mv).open(None) as session:
        return session.read()


AT25_CAPACITIES = (128, 256, 512, 1024, 2048, 4096, 8192)
SPI_FLASH_CAPACITIES = (65536, 131072, 262144)
W25Q32JV_CAPACITY = 4 * 1024 * 1024
W25Q32JV_JEDEC_ID = b"\xef\x40\x16"


def spi_address_header(opcode, address, capacity):
    # 0x504784. In the 512-byte variant, A8 is embedded in the opcode.
    if capacity <= 512:
        return (opcode | ((address >> 8) << 3), address & 0xFF)
    return (opcode, address >> 8, address & 0xFF)


def spi_read_header(address, capacity):
    return spi_address_header(0x03, address, capacity)


@contextmanager
def open_at25(path, vcc_mv):
    # 0x503A4B queues these two controller settings before loading the FPGA.
    with powered_session(path, BITSTREAMS["AT25SPI"], vcc_mv, prelude=b"\x4a\x08\x4b\x08") as connection:
        # 0x504224 leaves the SPI lines idle before applying VCC on DIP8 pin 8.
        connection.send(controller(0x16, 20))
        connection.send(pin_level(20, False))
        connection.send(b"\x0a\x12\x02\x0a\x12\x84")
        connection.send(controller(0x15, 24))
        connection.send(b"\x1b" + pin_level(24, True))
        settle_serial_supply(connection)
        yield connection


def read_ak64sci(path, number, capacity):
    if (number, capacity) not in AK64SCI_PARTS:
        raise ProgrammerError("Géométrie AK64SCI inconnue.")
    bitstream, ground, vcc = AK64SCI_PROFILES[number]
    with powered_session(path, bitstream, 5000, prelude=b"\x4a\x08\x4b\x08") as connection:
        connection.send(controller(0x16, ground))
        connection.send(pin_level(ground, False))
        connection.send(b"\x0a\x12\x02\x0a\x12\x84\x0a\x12\x03")
        connection.send(controller(0x15, vcc))
        connection.send(b"\x1b" + pin_level(vcc, True))
        settle_serial_supply(connection)

        # 0x55B710: one READ at address zero, with /CS held across all USB blocks.
        header = b"\x0a\x12\x04\x38\xa8\x38\x00"
        block = b"\x39" * 64 + b"\x07"
        result = bytearray()
        try:
            for offset in range(0, capacity, 64):
                connection.send(header + block if offset == 0 else block)
                result.extend(connection.receive(64))
        finally:
            connection.send(b"\x0a\x12\x84")
        result[0::2], result[1::2] = result[1::2], result[0::2]
        return bytes(result)


def read_spi_flash(path, capacity, vcc_mv):
    """ACTRANS25 sequential READ with a three-byte address (0x53028C)."""
    if capacity not in SPI_FLASH_CAPACITIES:
        raise ProgrammerError("Capacité Flash SPI inconnue.")
    with open_at25(path, vcc_mv) as connection:
        return read_spi_flash_window(connection, 0, capacity)


def read_spi_flash_window(connection, address, size):
    # /CS stays asserted across USB blocks within one sequential SPI read.
    header = (0x03, *address.to_bytes(3, "big"))
    try:
        connection.send(b"\x0a\x12\x04" + bytes(command for byte in header for command in (0x38, byte)))
        result = bytearray()
        read_block = b"\x39" * 64 + b"\x07"
        for _ in range(size // 64):
            connection.send(read_block)
            result.extend(connection.receive(64))
        return bytes(result)
    finally:
        connection.send(b"\x0a\x12\x84")


def read_w25q32jv(path, vcc_mv):
    with open_at25(path, vcc_mv) as connection:
        identifier = AT25Session(connection, W25Q32JV_CAPACITY).transaction((0x9F,), 3)
        if identifier != W25Q32JV_JEDEC_ID:
            raise ProgrammerError(
                f"Identifiant JEDEC inattendu ({identifier.hex(' ').upper()}), "
                f"{W25Q32JV_JEDEC_ID.hex(' ').upper()} attendu pour la W25Q32JVSSIQ."
            )
        window_size = 65536
        return b"".join(
            read_spi_flash_window(connection, address, window_size)
            for address in range(0, W25Q32JV_CAPACITY, window_size)
        )


@dataclass(frozen=True)
class AT25Session:
    connection: BulkConnection
    capacity: int
    page_size: int = 0
    delay_ms: int = 0

    def transaction(self, outbound, read_count=0):
        commands = tuple(bytes((0x38, byte)) for byte in outbound)
        fetch = (b"\x07",) if read_count else ()
        self.connection.send(packet(b"\x0a\x12\x04", *commands, *((b"\x39",) * read_count),
                                    b"\x0a\x12\x84", *fetch))
        if read_count:
            return self.connection.receive(64)[:read_count]
        return b""

    def read(self):
        result = bytearray()
        for offset in range(0, self.capacity, 64):
            result.extend(self.transaction(spi_read_header(offset, self.capacity), 64))
        return bytes(result)

    def ready_status(self, timeout=None):
        # 0x504463 reads RDSR using the same FPGA byte-sampling command as READ.
        deadline = time.monotonic() + (max(0.1, self.delay_ms / 100) if timeout is None else timeout)
        while True:
            status = self.transaction((0x05,), 1)[0]
            if not status & 0x01:
                return status
            if time.monotonic() >= deadline:
                raise ProgrammerError(f"Cycle d'écriture AT25 toujours occupé (état 0x{status:02X}).")
            time.sleep(0.001)

    def write(self, data):
        if len(data) != self.capacity or not self.page_size or self.capacity % self.page_size:
            raise ProgrammerError("Géométrie ou taille du fichier AT25 incorrecte.")
        if self.ready_status() & 0x0C:
            raise WriteProtected("Une partie de l'EEPROM AT25 est protégée en écriture.")
        for offset in range(0, self.capacity, self.page_size):
            # 0x50403F sends WREN and WRITE in separate chip-select cycles.
            self.transaction((0x06,))
            if not self.ready_status() & 0x02:
                error = ProgrammerError if offset else WriteProtected
                raise error(f"L'EEPROM refuse l'autorisation d'écriture à 0x{offset:X}.")
            header = spi_address_header(0x02, offset, self.capacity)
            self.transaction((*header, *data[offset:offset + self.page_size]))
            time.sleep(self.delay_ms / 1000)
            self.ready_status()


@dataclass(frozen=True)
class AT25Driver:
    path: Path
    capacity: int
    vcc_mv: int
    page_size: int
    delay_ms: int

    @contextmanager
    def open(self, profile):
        with open_at25(self.path, self.vcc_mv) as connection:
            yield AT25Session(connection, self.capacity, self.page_size, self.delay_ms)


@dataclass(frozen=True)
class AT25FlashSession(AT25Session):
    expected_id: bytes = b""

    def read(self):
        return read_spi_flash_window(self.connection, 0, self.capacity)

    def check_modification(self):
        chip_id = self.transaction((0x15,), 2)
        if chip_id != self.expected_id:
            raise WriteNotStarted(f"Identifiant AT25F inattendu ({chip_id.hex(' ').upper()}).")
        if self.ready_status() & 0x0C:
            raise WriteProtected("Une partie de la Flash AT25F est protégée.")

    def enable_modification(self, error):
        self.transaction((0x06,))
        if not self.ready_status() & 0x02:
            raise error("La Flash AT25F refuse l'autorisation de modification.")

    def erase(self):
        self.check_modification()
        self.enable_modification(WriteNotStarted)
        # 0x531004: AT25F's legacy chip-erase opcode, distinct from ACTRANS profile 1.
        self.transaction((0x62,))
        self.ready_status(timeout=20)

    def write(self, data):
        if len(data) != self.capacity:
            raise WriteNotStarted("Taille du fichier incompatible avec le profil de la Flash AT25F.")
        self.check_modification()
        previous = self.read()
        changes = {}
        blank_page = b"\xff" * self.page_size
        for offset in range(0, self.capacity, self.page_size):
            old_page = previous[offset:offset + self.page_size]
            new_page = data[offset:offset + self.page_size]
            if old_page == new_page:
                continue
            if old_page != blank_page:
                raise WriteNotStarted(f"Effacement nécessaire pour la page Flash AT25F à 0x{offset:X}.")
            changes[offset] = new_page
        for index, (offset, page) in enumerate(changes.items()):
            self.enable_modification(ProgrammerError if index else WriteNotStarted)
            # 0x5306F3: WREN and page program are separate transactions.
            self.transaction((0x02, *offset.to_bytes(3, "big"), *page))
            self.ready_status()


@dataclass(frozen=True)
class AT25FlashDriver:
    path: Path
    capacity: int
    vcc_mv: int
    expected_id: bytes

    @contextmanager
    def open(self, profile):
        with open_at25(self.path, self.vcc_mv) as connection:
            yield AT25FlashSession(connection, self.capacity, page_size=256, expected_id=self.expected_id)


def read_at25(path, capacity, vcc_mv):
    if capacity not in AT25_CAPACITIES:
        raise ProgrammerError("Capacité AT25 inconnue.")
    with open_at25(path, vcc_mv) as connection:
        return AT25Session(connection, capacity).read()
