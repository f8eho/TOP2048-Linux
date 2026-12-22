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

**No TopWin installation or manual import is required to get started.**
On first launch, TOP2048-Linux creates a personal SQLite database from the
bundled TopWin En 2.52 catalog and 556 FPGA configuration files. You can
browse 3,162 entries offline. The USB drivers load FPGA data directly from
SQLite and check its SHA-256 digest before use.

1. Launch `top2048-gui` and search for a device, for example `X2816A`.
2. Connect the TOP2048 with the ZIF socket empty. Choose **Detect USB**.
3. Before inserting a chip, check the exact part, package, adapter, orientation
   and supply voltage. Use a spare chip for the first trial.

The CLI equivalents for catalog lookup and USB detection are

    top2048 list X2816A
    top2048 info X2816A
    top2048 probe

### Optional logic tests and placement diagrams

To add TopWin logic vectors or placement images, choose **File → Import TopWin
resources…**. Select `device2048.lst` in a trusted, extracted TopWin En 2.52
or 3.50 folder, or select a ZIP of that folder. Keep `Blib/`, `place/`,
`Ttl74.lib`, `Cmos40.lib` and `Cmos45.lib` alongside the list.

**Import replaces the active catalog and hardware resources.** A list alone
will remove the bundled FPGA files from your personal database. Close the
application and back up the database before replacing its contents.
The default location is `~/.local/share/top2048/catalog.sqlite3`, or
`$XDG_DATA_HOME/top2048/catalog.sqlite3` if set. The CLI import command is

    top2048 import-catalog /path/to/TopWin

## License and scope

Original code © 2026 F8EHO, GPL-3.0-only. See LICENSE. Independent project.
TopWin executables, logic libraries, diagrams
and private memory dumps are not shipped. The starter database contains device2048.lst, parsed catalog rows and FPGA configurations. The SQL bootstrap data contains
technical metadata derived from TopWin 2.52. Its redistribution remains
under review before any public release. The license covers original code only.
