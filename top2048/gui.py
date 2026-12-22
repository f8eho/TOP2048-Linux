"""Interface Qt native, utilisable hors ligne et basée sur le même moteur."""

import argparse
import sqlite3
import sys
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtGui import QFontDatabase, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QHeaderView,
    QInputDialog, QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QScrollArea, QSplitter,
    QTabWidget, QTableView, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .language import tr
from .catalog import Catalog, default_database
from .logic_test import gate_profile, placement_text, scan_gate_profiles, test_gates
from .programmer import READ_BASIS_LABELS, READ_OPERATIONS, Programmer, write_buffer
from .serial_eeprom import SERIAL_VCC_MV
from .topwin_metadata import dispatch_paths, recovered_profile
from .usb_transport import ProgrammerError, probe

LABELS = {
    "read": tr("Lire"), "blank-check": tr("Vérifier si vierge"),
    "write": tr("Programmer"), "verify": tr("Vérifier le contenu"), "erase": tr("Effacer la puce"),
}
DISPLAY = Qt.ItemDataRole.DisplayRole
EDIT = Qt.ItemDataRole.EditRole

AVR_ADAPTER_IMAGES = {"AT90S8515", "AT90S8535", "ATMEGAX", "ATMEGA161", "ATMEGA162"}
PIC_ADAPTER_IMAGES = {"PIC16FEE", "PIC16F", "PIC1687XA", "P16CXXX", "P18FXX2", "P18CXXX"}
PART_IMAGES = {
    ("ATTINY1", 2, "ATTINY12"): "Atiny12.bmp",
    ("ATTINY2", 1, "ATTINY26"): "Atiny26.bmp",
    ("ATTINY2", 1, "ATTINY26L"): "Atiny26.bmp",
    ("PHI87LP", 3, "P87LPC762"): "87lpc762.bmp",
    ("PIC16F630", 0, "PIC16F630"): "16f630.bmp",
    ("EMC78P153", 1, "EM78P153E"): "em78p153.bmp",
}


def placement_image_name(device):
    """Association aux schémas de l'archive, d'après le sélecteur ou la référence exacte."""
    algorithm = device.algorithm
    reference = device.reference.upper()
    package = dict(device.parameters).get("pkg")
    suffix = reference.rpartition("*")[2] if "*" in reference else ""
    if algorithm in AVR_ADAPTER_IMAGES and suffix in ("P44", "Q44"):
        if algorithm != "ATMEGAX" or package in ("44", "50"):
            return "P44.bmp" if suffix == "P44" else "QFP44.bmp"
    if algorithm in PIC_ADAPTER_IMAGES:
        if (suffix, package) == ("P44", "44"):
            return "P44b.bmp"
        if (suffix, package) == ("Q44", "45") and algorithm != "P18CXXX":
            return "QFP44.bmp"
    if not suffix and (algorithm == "AT90S8535" or (algorithm == "ATMEGAX" and package == "41")):
        return "at90s8535dip48.bmp"
    return PART_IMAGES.get((algorithm, device.profile, reference))


class HexBuffer(QAbstractTableModel):
    WIDTH = 16

    def __init__(self):
        super().__init__()
        self.contents = bytearray()

    def load(self, contents):
        self.beginResetModel()
        self.contents = bytearray(contents)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else (len(self.contents) + self.WIDTH - 1) // self.WIDTH

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self.WIDTH + 1

    def headerData(self, section, orientation, role=DISPLAY):
        if role != DISPLAY:
            return None
        if orientation == Qt.Orientation.Vertical:
            return f"{section * self.WIDTH:06X}"
        return "ASCII" if section == self.WIDTH else f"{section:02X}"

    def data(self, index, role=DISPLAY):
        if not index.isValid() or role not in (DISPLAY, EDIT):
            return None
        start = index.row() * self.WIDTH
        column = index.column()
        if column == self.WIDTH:
            return "".join(chr(byte) if 32 <= byte < 127 else "."
                           for byte in self.contents[start:start + self.WIDTH])
        return f"{self.contents[start + column]:02X}" if start + column < len(self.contents) else ""

    def flags(self, index):
        flags = super().flags(index)
        start = index.row() * self.WIDTH
        if index.isValid() and start + index.column() < len(self.contents) and index.column() < self.WIDTH:
            flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def setData(self, index, value, role=EDIT):
        if role != EDIT or not self.flags(index) & Qt.ItemFlag.ItemIsEditable:
            return False
        value = str(value).strip()
        if not 1 <= len(value) <= 2 or any(char not in "0123456789abcdefABCDEF" for char in value):
            return False
        self.contents[index.row() * self.WIDTH + index.column()] = int(value, 16)
        self.dataChanged.emit(index, self.index(index.row(), self.WIDTH), [DISPLAY, EDIT])
        return True


class TaskSignals(QObject):
    progress = Signal(str)
    finished = Signal(object)
    failed = Signal(str)


class Task(QRunnable):
    def __init__(self, work):
        super().__init__()
        self.work = work
        self.signals = TaskSignals()

    def run(self):
        try:
            self.signals.finished.emit(self.work(self.signals.progress.emit))
        except (OSError, ProgrammerError) as error:
            self.signals.failed.emit(str(error))


class MainWindow(QMainWindow):
    def __init__(self, catalog):
        super().__init__()
        self.catalog = catalog
        self.devices = catalog.entries()
        self.programmer = Programmer.from_catalog(catalog, self.devices)
        source_directory = catalog.resource_directory()
        self.placement_directories = (source_directory / "v3.50" / "place", source_directory / "place")
        self.buffer = HexBuffer()
        self.buffer_path = None
        self.modified = False
        self.task = None
        self.operation = None
        self.buttons = {}
        self.file_actions = []
        self.setWindowTitle("TOP2048-Linux · β2")
        self.resize(1180, 670)
        geometry = catalog.setting("window_geometry")
        if geometry:
            self.restoreGeometry(bytes.fromhex(geometry))
        self.make_toolbar()
        self.make_content()
        self.buffer.dataChanged.connect(self.buffer_edited)
        self.statusBar().showMessage(tr("Catalogue local"))
        self.refresh_catalog()

    def make_toolbar(self):
        file_menu = self.menuBar().addMenu(tr("Fichier"))
        file_menu.addAction(tr("Contenu de la base…"), self.show_database)
        self.import_action = file_menu.addAction(tr("Importer les ressources TopWin…"))
        self.import_action.triggered.connect(self.import_resources)
        toolbar = self.addToolBar(tr("Opérations"))
        toolbar.setMovable(False)
        for label, shortcut, callback in (
            (tr("Ouvrir un .bin…"), QKeySequence.StandardKey.Open, self.open_buffer),
            (tr("Enregistrer le .bin…"), QKeySequence.StandardKey.Save, self.save_buffer),
        ):
            action = file_menu.addAction(label)
            action.setShortcut(shortcut)
            action.triggered.connect(callback)
            toolbar.addAction(action)
            self.file_actions.append(action)
        toolbar.addSeparator()
        self.usb_action = toolbar.addAction(tr("Détecter en USB"))
        self.usb_action.triggered.connect(self.probe_device)
        self.ram_action = toolbar.addAction(tr("Tester SRAM 6264…"))
        self.ram_action.triggered.connect(self.run_ram_test)
        self.logic_action = toolbar.addAction(tr("Tester des portes…"))
        self.logic_action.triggered.connect(self.run_logic_test)
        toolbar.addSeparator()
        for operation, label in LABELS.items():
            action = toolbar.addAction(label)
            action.triggered.connect(lambda checked=False, name=operation: self.run_operation(name))
            self.buttons[operation] = action

    def import_resources(self):
        from .assets import import_bundle
        if self.task is not None:
            return
        filename, _ = QFileDialog.getOpenFileName(self, "TopWin", "", "TopWin (device2048.lst *.zip)")
        if not filename:
            return
        if QMessageBox.question(self, "TopWin", tr("Remplacer le catalogue et les ressources TopWin ?"),
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            import_bundle(self.catalog, Path(filename))
        except (ValueError, OSError, sqlite3.Error) as error:
            self.show_error(str(error))
            return
        self.devices = self.catalog.entries()
        self.programmer = Programmer.from_catalog(self.catalog, self.devices)
        root = self.catalog.resource_directory()
        self.placement_directories = (root / "v3.50/place", root / "place")
        for combo, values in ((self.family, {d.category for d in self.devices}),
                              (self.manufacturer, {d.manufacturer for d in self.devices})):
            first = combo.itemText(0)
            combo.blockSignals(True)
            combo.clear()
            combo.addItems([first, *sorted(values)])
            combo.blockSignals(False)
        self.refresh_catalog()
        self.note(tr("Catalogue local"))

    def show_database(self):
        message = tr("Base SQLite locale · catalogue, profils électriques, configurations FPGA, "
                     "placements, tests logiques et validations. Les dumps restent séparés.")
        QMessageBox.information(self, "TOP2048-Linux · SQLite", f"{message}\n\n{self.catalog.path}")

    def make_content(self):
        split = QSplitter()
        self.setCentralWidget(split)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Rechercher une référence ou un fabricant"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.refresh_catalog)
        self.family = QComboBox()
        self.family.addItems([tr("Toutes les familles"), *sorted({device.category for device in self.devices})])
        self.family.currentTextChanged.connect(self.refresh_catalog)
        self.manufacturer = QComboBox()
        self.manufacturer.addItems([tr("Tous les fabricants"), *sorted({device.manufacturer for device in self.devices})])
        self.manufacturer.currentTextChanged.connect(self.refresh_catalog)
        filters = QFormLayout()
        filters.addRow(tr("Recherche"), self.search)
        filters.addRow(tr("Famille"), self.family)
        filters.addRow(tr("Fabricant"), self.manufacturer)
        self.readable_only = QCheckBox(tr("Lecture USB disponible"))
        self.readable_only.toggled.connect(self.refresh_catalog)
        filters.addRow(self.readable_only)
        left_layout.addLayout(filters)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels([tr("Fabricant"), tr("Référence")])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self.show_device)
        left_layout.addWidget(self.table)
        self.count = QLabel()
        left_layout.addWidget(self.count)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        self.selected = QLabel()
        self.selected.setTextFormat(Qt.TextFormat.PlainText)
        font = self.selected.font()
        font.setPointSize(font.pointSize() + 3)
        font.setBold(True)
        self.selected.setFont(font)
        right_layout.addWidget(self.selected)
        self.support = QLabel()
        self.support.setWordWrap(True)
        self.support.setTextFormat(Qt.TextFormat.PlainText)
        right_layout.addWidget(self.support)
        self.voltage = QComboBox()
        self.voltage.setAccessibleName("Tension de lecture")
        for millivolts in SERIAL_VCC_MV:
            self.voltage.addItem(f"VCC de lecture · {millivolts / 1000:g} V", millivolts)
        right_layout.addWidget(self.voltage)
        self.fixed_voltage = QLabel()
        right_layout.addWidget(self.fixed_voltage)
        tabs = QTabWidget()
        right_layout.addWidget(tabs)
        buffer_page = QWidget()
        buffer_layout = QVBoxLayout(buffer_page)
        self.hex = QTableView()
        self.hex.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.hex.setModel(self.buffer)
        header = self.hex.horizontalHeader()
        header.setDefaultSectionSize(32)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(self.buffer.WIDTH, QHeaderView.ResizeMode.Stretch)
        buffer_layout.addWidget(self.hex)
        self.buffer_status = QLabel("Aucun fichier ouvert")
        self.buffer_status.setTextFormat(Qt.TextFormat.PlainText)
        buffer_layout.addWidget(self.buffer_status)
        tabs.addTab(buffer_page, tr("Tampon"))
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        tabs.addTab(self.details, tr("Fiche du circuit"))
        placement_page = QWidget()
        placement_layout = QVBoxLayout(placement_page)
        placement_layout.setContentsMargins(15, 15, 15, 15)
        self.placement = QLabel()
        self.placement.setTextFormat(Qt.TextFormat.PlainText)
        self.placement.setWordWrap(True)
        self.placement.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        placement_layout.addWidget(self.placement)
        self.placement_picture = QLabel()
        self.placement_picture.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.placement_picture.setAccessibleName("Illustration du placement")
        placement_layout.addWidget(self.placement_picture)
        self.placement_source = QLabel()
        self.placement_source.setTextFormat(Qt.TextFormat.PlainText)
        self.placement_source.setWordWrap(True)
        self.placement_source.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        placement_layout.addWidget(self.placement_source)
        placement_layout.addStretch()
        placement_scroll = QScrollArea()
        placement_scroll.setWidgetResizable(True)
        placement_scroll.setWidget(placement_page)
        tabs.addTab(placement_scroll, tr("Placement ZIF"))
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.document().setMaximumBlockCount(1000)
        tabs.addTab(self.log, tr("Journal"))

        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([350, 830])
        split.setStretchFactor(1, 1)

    def current_device(self):
        item = self.table.item(self.table.currentRow(), 0)
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def refresh_catalog(self):
        previous = self.current_device()
        family = self.family.currentText()
        manufacturer = self.manufacturer.currentText()
        query = self.search.text().strip()
        matches = [device for device in self.devices if device.matches(query)
                   and (self.family.currentIndex() == 0 or device.category == family)
                   and (self.manufacturer.currentIndex() == 0 or device.manufacturer == manufacturer)
                   and (not self.readable_only.isChecked() or self.programmer.supports(device, "read"))]
        self.table.blockSignals(True)
        self.table.setUpdatesEnabled(False)
        self.table.clearContents()
        self.table.setRowCount(len(matches))
        preferred = 0
        for row, device in enumerate(matches):
            maker = QTableWidgetItem(device.manufacturer)
            maker.setData(Qt.ItemDataRole.UserRole, device)
            reference = QTableWidgetItem(device.reference)
            reference.setToolTip(device.section if device.line is None else
                                 f"{device.algorithm} {device.profile} · ligne {device.line}")
            self.table.setItem(row, 0, maker)
            self.table.setItem(row, 1, reference)
            if device == previous:
                preferred = row
        if matches:
            self.table.setCurrentCell(preferred, 0)
        self.table.setUpdatesEnabled(True)
        self.table.blockSignals(False)
        self.count.setText(f"{len(matches):,} profil{'s' if len(matches) != 1 else ''}".replace(",", " "))
        self.show_device()

    def show_device(self):
        device = self.current_device()
        for operation, action in self.buttons.items():
            enabled = self.task is None and device is not None and self.programmer.supports(device, operation)
            action.setEnabled(enabled)
            action.setToolTip(LABELS[operation] if enabled else tr("Opération indisponible pour cette sélection"))
        if device is None:
            self.selected.setText("Sélectionner un composant")
            self.support.clear()
            self.details.clear()
            self.show_placement(None, None)
            self.voltage.hide()
            self.fixed_voltage.hide()
            return
        self.selected.setText(device.label)
        profile = self.programmer.profile(device)
        self.voltage.setVisible(bool(profile and profile.read_voltages_mv))
        self.voltage.setEnabled(self.task is None)
        self.fixed_voltage.setVisible(bool(profile and not profile.read_voltages_mv))
        if profile and not profile.read_voltages_mv:
            self.fixed_voltage.setText(f"VCC de lecture · {profile.read_vcc_mv / 1000:g} V · {profile.read_vcc_source}")
        results = self.catalog.validation(device)
        self.support.setText(
            tr("Profil matériel à qualifier") if profile is None else f"{profile.capacity} octets · "
            + (tr("Essai de lecture enregistré") if any(row["operation"] == "read" for row in results)
               else tr(READ_BASIS_LABELS[profile.read_basis]))
        )
        self.show_placement(device, profile)
        parameters = "\n".join(f"{key} = {value}" for key, value in device.parameters)
        validations = "\n".join(
            f"{LABELS.get(row['operation'], row['operation'])} · {row['marked_part']} · {row['evidence']}"
            for row in results
        )
        lines = [f"Famille  {device.category}"]
        if device.line is None:
            bitstream = "i2c24c.bit" if device.algorithm == "I2C24" else "at25spi.bit"
            lines += [f"Source  {device.section}", f"Configuration FPGA  {bitstream}"]
        else:
            lines += [f"Profil TopWin  {device.algorithm} {device.profile}",
                      f"Source  device2048.lst · ligne {device.line}", device.raw]
        if parameters:
            lines += ["", "Paramètres d'origine", parameters]
        if device.unknown:
            lines += ["", "Paramètres à interpréter", *device.unknown]
        if paths := dispatch_paths(device.algorithm):
            selectors = ", ".join(dict.fromkeys(path["selector_va"] for path in paths))
            lines += ["", f"Routine TopWin  {selectors}"]
        if recovered := recovered_profile(device):
            lines += ["", "Données retrouvées dans TopWin 2.52"]
            if recovered.get("raw_only"):
                lines.append("Profil brut · signification des champs à établir")
            if label := recovered.get("topwin_label"):
                lines.append(label)
            if bitstream := recovered.get("bitstream"):
                lines.append(f"Configuration FPGA  {bitstream}")
            if candidates := recovered.get("bitstream_candidates"):
                lines.append("Configurations FPGA possibles  " + ", ".join(candidates))
            if read_bitstream := recovered.get("read_bitstream"):
                lines.append(f"Configuration FPGA utilisée sous Linux  {read_bitstream}")
            regions = recovered.get("read_regions")
            if "capacity_bytes" in recovered:
                size_label = "Taille du fichier" if regions else "Capacité"
                lines.append(f"{size_label}  {recovered['capacity_bytes']} octets")
            if regions:
                lines.append("Plages lues dans le fichier")
                lines.extend(f"0x{region['start']:04X} à 0x{region['stop'] - 1:04X}" for region in regions)
            if "topwin_vpp_mv" in recovered:
                lines.append(f"VPP de programmation  {recovered['topwin_vpp_mv'] / 1000:g} V")
            if "selected_address_max" in recovered:
                lines.append(f"Dernière adresse TopWin  0x{recovered['selected_address_max']:X}")
            if unresolved := recovered.get("unresolved_parameters"):
                lines.append("Paramètres sans valeur retrouvée  " + ", ".join(
                    f"{name}={value}" for name, value in unresolved.items()
                ))
            if raw_fields := recovered.get("raw_fields"):
                lines += ["", f"Champs bruts · {recovered['record_va']}"]
                lines.extend(f"{offset}  0x{value:X}" for offset, value in raw_fields.items())
        if validations:
            lines += ["", "Essais enregistrés", validations]
        self.details.setPlainText("\n".join(lines))

    def show_placement(self, device, profile):
        instructions = "Placement dans le ZIF à confirmer." if device else ""
        self.placement.setText(profile.placement if profile else instructions)
        self.placement_picture.clear()
        self.placement_picture.hide()
        self.placement_source.clear()
        self.placement_source.hide()
        name = placement_image_name(device) if device else None
        if not name:
            return
        for directory in self.placement_directories:
            image = directory / name
            if not image.is_file():
                continue
            picture = QPixmap()
            picture.loadFromData(image.read_bytes())
            if picture.isNull():
                continue
            self.placement_picture.setPixmap(picture.scaled(picture.size() * 2))
            version = " En 3.50" if directory.parent.name == "v3.50" else ""
            self.placement_source.setText(f"Illustration TopWin{version} · {name}")
            self.placement_picture.show()
            self.placement_source.show()
            break

    def buffer_edited(self):
        self.modified = True
        self.show_buffer_status()

    def show_buffer_status(self):
        name = self.buffer_path.name if self.buffer_path else tr("Tampon")
        suffix = " · modifié" if self.modified else ""
        self.buffer_status.setText(f"{name} · {len(self.buffer.contents)} octets{suffix}")

    def set_buffer(self, data, path=None):
        self.buffer.load(data)
        self.buffer_path = path
        self.modified = path is None
        self.show_buffer_status()

    def discard_buffer(self):
        if not self.modified:
            return True
        answer = QMessageBox.question(
            self, "Tampon modifié", "Conserver le tampon actuel dans un fichier ?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self.save_buffer()
        return answer == QMessageBox.StandardButton.Discard

    def open_buffer(self):
        path, _ = QFileDialog.getOpenFileName(self, "Ouvrir un fichier binaire", "", "Binaires (*.bin);;Tous (*)")
        if path and self.discard_buffer():
            try:
                source = Path(path)
                self.set_buffer(source.read_bytes(), source)
            except OSError as error:
                self.show_error(str(error))

    def save_buffer(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Enregistrer le tampon", str(self.buffer_path or "lecture.bin"), "Binaires (*.bin);;Tous (*)"
        )
        if not path:
            return False
        try:
            write_buffer(path, self.buffer.contents)
        except OSError as error:
            self.show_error(str(error))
            return False
        self.buffer_path = Path(path)
        self.modified = False
        self.show_buffer_status()
        return True

    def show_error(self, message):
        self.note(message)
        QMessageBox.warning(self, "TOP2048", message)

    def note(self, message):
        self.log.appendPlainText(message)
        self.statusBar().showMessage(message)

    def start_task(self, operation, work):
        if self.task is not None:
            return
        self.operation = operation
        self.task = Task(work)
        self.task.signals.progress.connect(self.note, Qt.ConnectionType.QueuedConnection)
        self.task.signals.finished.connect(self.finished, Qt.ConnectionType.QueuedConnection)
        self.task.signals.failed.connect(self.failed, Qt.ConnectionType.QueuedConnection)
        self.import_action.setEnabled(self.task is None)
        self.usb_action.setEnabled(False)
        self.logic_action.setEnabled(False)
        self.ram_action.setEnabled(False)
        if operation in ("read", "write"):
            self.hex.setEnabled(False)
            for action in self.file_actions:
                action.setEnabled(False)
        self.show_device()
        QThreadPool.globalInstance().start(self.task)

    def end_task(self):
        self.task = None
        self.operation = None
        self.import_action.setEnabled(self.task is None)
        self.usb_action.setEnabled(True)
        self.logic_action.setEnabled(True)
        self.ram_action.setEnabled(True)
        self.hex.setEnabled(True)
        for action in self.file_actions:
            action.setEnabled(True)
        self.show_device()

    def probe_device(self):
        self.note("Inventaire USB en cours…")
        self.start_task("probe", lambda progress: probe())

    def run_ram_test(self):
        from .sram6264 import run_6264
        prompt = ("SRAM 6264 ou NEC D4364C-20L · DIP28 · 5 V\n"
                  "Levier à gauche, puce calée à droite, encoche vers le levier.\n"
                  "Ce test écrase les 8 192 octets. Lancer le test ?")
        if QMessageBox.warning(self, "Test destructif", prompt,
                               QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                               QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            directory = self.catalog.resource_directory()
            self.start_task("test-6264", lambda progress: run_6264(directory, progress))

    def run_logic_test(self):
        directory = self.catalog.resource_directory()
        try:
            profiles = scan_gate_profiles(directory)
        except (OSError, ProgrammerError) as error:
            self.show_error(str(error))
            return
        names = sorted(profiles)
        name, accepted = QInputDialog.getItem(self, "Test de portes", "Circuit logique",
                                              names, 0, True)
        if not accepted or not name.strip():
            return
        try:
            profile = profiles.get(name.strip()) or gate_profile(name, directory)
        except ProgrammerError as error:
            self.show_error(str(error))
            return
        prompt = (f"{profile.name} · 5 V\n\n{placement_text(profile.pins or 14)}\n\n"
                  f"Confirmer le placement pour lancer le test.")
        if QMessageBox.question(self, "Test de portes", prompt,
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self.note(f"Test de {profile.name}…")
        self.start_task("logic-test", lambda progress: test_gates(directory, profile))

    def run_operation(self, operation):
        device = self.current_device()
        if device is None or self.task is not None or not self.programmer.supports(device, operation):
            return
        if operation == "read" and not self.discard_buffer():
            return
        profile = self.programmer.profile(device)
        vcc_mv = self.voltage.currentData() if profile.read_voltages_mv else profile.read_vcc_mv
        if operation in ("verify", "write") and len(self.buffer.contents) != profile.capacity:
            self.show_error(f"Charger un fichier de {profile.capacity} octets dans le tampon.")
            return
        if operation in READ_OPERATIONS:
            prompt = profile.placement
            prompt += f"\n\nVCC de lecture · {vcc_mv / 1000:g} V"
            if QMessageBox.question(self, "Confirmer le circuit à lire", prompt) != QMessageBox.StandardButton.Yes:
                return
        if operation == "write" and QMessageBox.question(
            self, "Programmer le circuit",
            f"{profile.placement}\n\n"
            f"Programmer les {profile.capacity} octets du tampon à {vcc_mv / 1000:g} V ?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        if operation == "erase" and QMessageBox.question(
            self, "Confirmer l’effacement complet",
            f"{profile.placement}\n\n"
            f"Effacer la totalité de {device.label} ({profile.capacity} octets) à {vcc_mv / 1000:g} V ?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        data = bytes(self.buffer.contents)
        programmer = self.programmer
        if profile.read_voltages_mv:
            programmer = Programmer.from_catalog(self.catalog, [device], serial_vcc_mv=vcc_mv)
        self.start_task(operation, lambda progress: programmer.execute(device, operation, data, progress))

    def finished(self, result):
        operation = self.operation
        self.end_task()
        if operation == "probe":
            if not result:
                self.note("Aucun périphérique USB 2471:0853 détecté.")
            for device in result:
                self.note(f"USB {device.vendor:04X}:{device.product:04X} · bus {device.bus}, adresse {device.address}")
                if device.descriptor_error:
                    self.note(device.descriptor_error)
                for interface in device.interfaces:
                    for endpoint in interface.endpoints:
                        self.note(f"Interface {interface.number} · endpoint 0x{endpoint.address:02X} "
                                  f"{endpoint.transfer_type} {endpoint.direction} · {endpoint.max_packet_size} octets")
        elif operation == "test-6264":
            if result["passed"]:
                self.note("6264 · 16 motifs conformes sur 8 192 octets, maintien sous tension 2 s.")
            else:
                last = result["passes"][-1]
                details = [f"{e['address']} · attendu {e['expected']:02X}, lu {e['actual']:02X}, XOR {e['xor']:02X}"
                           for e in result["first_errors"]]
                self.show_error(f"6264 · {last['pattern']} · {last['errors']} écarts\n" + "\n".join(details))
        elif operation == "logic-test":
            if result["passed"]:
                self.note(f"{result['chip']} · {len(result['vectors'])} vecteurs conformes.")
            else:
                details = []
                for mismatch in result["mismatches"]:
                    pins = ", ".join(f"broche {pin} lue à {levels['actual']} (attendu {levels['expected']})"
                                     for pin, levels in mismatch["pins"].items())
                    details.append(f"Vecteur {mismatch['vector']} · {pins or mismatch['actual_hex']}")
                self.show_error(f"{result['chip']} · échec du test.\n" + "\n".join(details))
        elif operation == "read":
            self.set_buffer(result)
            self.note(f"Lecture terminée · {len(result)} octets")
        elif operation == "blank-check":
            self.note("Contrôle terminé · tous les octets lus valent FF.")
        elif operation == "erase":
            self.note("Effacement complet vérifié · tous les octets lus valent FF.")
        elif operation == "verify":
            self.note("Contrôle terminé · tous les octets correspondent au fichier de référence.")
        else:
            self.note("Opération terminée et vérifiée.")

    def failed(self, message):
        self.end_task()
        self.show_error(message)

    def closeEvent(self, event):
        if self.task is not None:
            self.note("Attendre la fin de l'opération USB avant de fermer.")
            event.ignore()
        elif not self.discard_buffer():
            event.ignore()
        else:
            try:
                self.catalog.save_setting("window_geometry", bytes(self.saveGeometry()).hex())
            except sqlite3.Error as error:
                self.note(str(error))
            event.accept()


def launch(catalog):
    app = QApplication([])
    app.setApplicationName("TOP2048-Linux")
    catalog.initialize()
    window = MainWindow(catalog)
    if not (catalog.resource_directory() / "Blib/top2003.bit").is_file():
        window.note(tr("Catalogue intégré · pour le matériel, utiliser Fichier → Importer les ressources TopWin…"))
    window.show()
    return app.exec()


def main(argv=None):
    cli = argparse.ArgumentParser(description="Interface graphique du TOP2048")
    cli.add_argument("--db", type=Path, default=default_database())
    args = cli.parse_args(argv)
    catalog = Catalog(args.db)
    try:
        return launch(catalog)
    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"top2048-gui : {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
