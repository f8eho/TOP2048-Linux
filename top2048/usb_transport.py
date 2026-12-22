"""Inventaire USB du périphérique déclaré dans le pilote d'origine."""

from dataclasses import dataclass
from contextlib import contextmanager, suppress
from pathlib import Path

TOP_USB_ID = (0x2471, 0x0853)  # Identifiant partagé déclaré dans topwin.inf.
USB_DEVICE_NODE = Path("/dev/bus/usb")
TRANSFER_TYPES = ("contrôle", "isochrone", "bulk", "interruption")


class ProgrammerError(Exception):
    """Erreur présentable dans la CLI et dans l'interface graphique."""


class WriteNotStarted(ProgrammerError):
    """Un contrôle préalable a arrêté la programmation avant toute écriture."""


class WriteProtected(WriteNotStarted):
    """L'état du composant a empêché l'envoi de toute page."""


@dataclass(frozen=True)
class Endpoint:
    address: int
    direction: str
    transfer_type: str
    max_packet_size: int


@dataclass(frozen=True)
class Interface:
    configuration: int
    number: int
    alternate: int
    endpoints: tuple[Endpoint, ...]


@dataclass(frozen=True)
class UsbDevice:
    vendor: int
    product: int
    bus: int | None
    address: int | None
    revision: int
    configuration_count: int
    interfaces: tuple[Interface, ...]
    descriptor_error: str | None = None


def usb_devices():
    if not USB_DEVICE_NODE.is_dir():
        raise ProgrammerError(
            "Accès USB indisponible : /dev/bus/usb est absent. Lancer probe sur le Kubuntu hôte."
        )
    try:
        import usb.core
    except ImportError as error:
        raise ProgrammerError("PyUSB manque. Installer python3-usb sur Kubuntu.") from error
    try:
        return list(usb.core.find(find_all=True, idVendor=TOP_USB_ID[0], idProduct=TOP_USB_ID[1]))
    except (OSError, usb.core.NoBackendError) as error:
        raise ProgrammerError(f"Inventaire USB impossible : {error}") from error


def probe():
    result = []
    for device in usb_devices():
        try:
            interfaces = tuple(dict.fromkeys(
                Interface(config.bConfigurationValue, interface.bInterfaceNumber,
                          interface.bAlternateSetting, tuple(
                              Endpoint(endpoint.bEndpointAddress,
                                       "IN" if endpoint.bEndpointAddress & 0x80 else "OUT",
                                       TRANSFER_TYPES[endpoint.bmAttributes & 3],
                                       endpoint.wMaxPacketSize & 0x7ff)
                              for endpoint in interface
                          ))
                for config in device for interface in config
            ))
            error_detail = None
        except OSError as error:
            interfaces = ()
            error_detail = str(error)
        result.append(UsbDevice(device.idVendor, device.idProduct, device.bus, device.address,
                                device.bcdDevice, device.bNumConfigurations, interfaces, error_detail))
    return result


@contextmanager
def open_top_usb():
    devices = usb_devices()
    if len(devices) != 1:
        raise ProgrammerError("Connecter un seul programmateur TOP USB 2471:0853.")
    import usb.util

    device = devices[0]
    try:
        configuration = device.get_active_configuration()
        interface = configuration[(0, 0)]
        endpoints = {(ep.bEndpointAddress, ep.bmAttributes & 3, ep.wMaxPacketSize)
                     for ep in interface}
        if configuration.bConfigurationValue != 1 or not {
            (0x02, 2, 64), (0x82, 2, 64)
        }.issubset(endpoints):
            raise ProgrammerError("Configuration USB inattendue pour la requête d'identification.")
        usb.util.claim_interface(device, 0)
        yield BulkConnection(device)
    except (OSError, IndexError, ValueError) as error:
        raise ProgrammerError(f"Échange USB impossible : {error}") from error
    finally:
        with suppress(OSError):
            usb.util.dispose_resources(device)


class BulkConnection:
    def __init__(self, device):
        self.device = device

    def send(self, data):
        try:
            transferred = self.device.write(0x02, data, timeout=3000)
        except OSError as error:
            raise ProgrammerError(
                f"USB OUT 0x02, commande {data[:2].hex(' ')}, {len(data)} octets : {error}"
            ) from error
        if transferred != len(data):
            raise ProgrammerError("Transfert USB sortant incomplet.")

    def receive(self, expected):
        try:
            data = bytes(self.device.read(0x82, expected, timeout=3000))
        except OSError as error:
            raise ProgrammerError(f"USB IN 0x82, {expected} octets attendus : {error}") from error
        if len(data) != expected:
            raise ProgrammerError(f"Réponse USB incomplète : {len(data)} octets sur {expected}.")
        return data

    def query(self):
        self.send(b"\x07")
        return self.receive(64)

    def identify(self):
        # 0x40e4ad in TopWinEn.exe. The second write is a separate transfer.
        try:
            self.send(b"\x0e\x11\x00\x00")
            response = self.query()
        except ProgrammerError as error:
            raise ProgrammerError(f"Identification du TOP2048 : {error}") from error
        if not response.startswith(b"top2048"):
            raise ProgrammerError(f"Réponse d'identification inattendue ({response.hex(' ')}).")
        return response


def identify():
    with open_top_usb() as connection:
        return connection.identify()
