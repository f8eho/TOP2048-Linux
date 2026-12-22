# TOP2048-Linux

[Guide français](README.fr.md) · [Bench notes](docs/bench.md) · [Contributing](CONTRIBUTING.md)

A Linux Qt application and command-line tool for the TOP2048 USB programmer.
Use it to back up vintage memories, compare dumps, test logic ICs and exercise
a 6264 SRAM. Programming and erasure are available on selected parts only.

![Qt device browser](docs/catalog.png)

## Beta 2

Use a spare part for initial trials. Check voltage, package, adapter and socket
orientation before powering a chip. A selectable operation may only have been
simulated. The SRAM test destroys every byte. Never connect the chip to another
power source during a test.

## Install

On Debian-based systems providing Python 3.10+, python3-pyside6.qtwidgets,
python3-usb and libusb, install the downloaded package from its directory.

    sudo apt install ./top2048-linux_0.1.0.beta2_all.deb
    top2048-gui

Alternatively install the Python package in a virtual environment from source.

    python3 -m venv .venv
    . .venv/bin/activate
    pip install '.[gui,usb]'

The Python package needs system libusb. For local USB access with a wheel
or source install, install the rule from this repository and reconnect the device.

    sudo install -m 644 packaging/70-top2048.rules /etc/udev/rules.d/
    sudo udevadm control --reload-rules

## First start

**TOP2048-Linux ships with a complete, ready-to-use SQLite database.**
It includes 3,162 device entries, 665 hardware profiles, 556 FPGA configurations,
three logic libraries with 3,974 test vectors and 44 placement diagrams.
No TopWin installation, download or import is required.

1. Launch `top2048-gui` and search for a device, for example `X2816A`.
2. Connect the TOP2048 with the ZIF socket empty. Choose **Detect USB**.
3. Before inserting a chip, check the exact part, package, adapter, orientation
   and supply voltage. Use a spare chip for the first trial.

For command-line access, try

    top2048 list X2816A
    top2048 info X2816A
    top2048 logic-list
    top2048 probe

The application uses a writable copy of the supplied database to save local
settings and test records. **File → Database contents…** shows its location.

## License and scope

Original code © 2026 F8EHO, GPL-3.0-only. See LICENSE. Independent project.
TopWin executables and private memory dumps are not shipped.
The database includes technical metadata derived from TopWin 2.52.
The license covers original code only.
