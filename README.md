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

The built-in TopWin 2.52 catalog works offline without setup. All 556 FPGA files are bundled in SQLite. For logic libraries and diagrams, use File → Import TopWin resources… and select your own trusted TopWin En 2.52 or 3.50 device2048.lst alongside Blib,
or a ZIP of the extracted installation. Do not select the Windows installer.
Keep filenames and case intact. Include place for diagrams and Ttl74.lib,
Cmos40.lib and Cmos45.lib for logic tests. To update the import use the CLI.

    top2048 import-catalog /path/to/TopWin
    top2048 list X2816A
    top2048 info X2816A
    top2048 probe

The application stores the parsed catalog and private resources in
`~/.local/share/top2048/catalog.sqlite3` (or under XDG_DATA_HOME).
It checks stored SHA-256 digests before loading resources directly into
memory. This checks integrity, not the origin of the files.
Keep your original media. Developer migration reports still require the
original executable and analysis files.

## License and scope

Original code © 2026 F8EHO, GPL-3.0-only. See LICENSE. Independent project.
TopWin executables, logic libraries, diagrams
and private memory dumps are not shipped. The starter database contains device2048.lst, parsed catalog rows and FPGA configurations. The SQL bootstrap data contains
technical metadata derived from TopWin 2.52. Its redistribution remains
under review before any public release. The license covers original code only.
