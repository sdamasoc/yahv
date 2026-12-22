"""Main window: actions, navigation, background work and export dialogs."""
from __future__ import annotations

import sys
import time
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSettings, QSize, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
                               QPushButton, QToolBar, QWidget)

from . import APP_NAME, __version__, shell, updates
from .edits import Edits
from .icons import icon
from .formats import IMAGE_EXTENSIONS, JPEG_EXTENSIONS
from .imaging import LoadedImage, export_image, list_images, load_image
from .view import ImageView

CACHE_BYTES = 900 * 1024 * 1024
UPDATE_INTERVAL = 24 * 3600  # Seconds between two automatic checks.
WELCOME = "Drop a photo here, or press Ctrl+O to open one."

STYLE = """
QMainWindow, QMenuBar, QToolBar, QStatusBar { background: #232529; color: #e8eaed; }
QToolBar { border: none; padding: 4px; spacing: 2px; }
QToolBar::separator { background: #3a3d43; width: 1px; margin: 6px 5px; }
QToolButton { border: none; border-radius: 6px; padding: 6px; color: #e8eaed; }
QToolButton:hover { background: #363a41; }
QToolButton:pressed, QToolButton:checked { background: #2f5fd0; }
QMenuBar::item:selected, QMenu::item:selected { background: #2f5fd0; }
QMenu { background: #2a2d32; color: #e8eaed; border: 1px solid #3a3d43; }
QMenu::item { padding: 6px 28px 6px 24px; }
QMenu::item:disabled { color: #6b7078; }
QMenu::separator { background: #3a3d43; height: 1px; margin: 4px 8px; }
QStatusBar QLabel { color: #c4c7cc; padding: 0 8px; }
QStatusBar::item { border: none; }
#cropBar { background: #2a2d32; border: 1px solid #454950; border-radius: 10px; }
#cropBar QLabel { color: #e8eaed; }
#cropBar QPushButton { background: #41454d; color: #e8eaed; border: none; border-radius: 6px;
                       padding: 6px 16px; }
#cropBar QPushButton:hover { background: #505560; }
#cropBar #apply { background: #2f5fd0; }
#cropBar #apply:hover { background: #3d6fe5; }
"""


class _Signals(QObject):
    done = Signal(object, object, object)  # key, result, error


class _Task(QRunnable):
    """Runs a function on a worker thread and reports back through a signal."""

    def __init__(self, key, function, signals: _Signals):
        super().__init__()
        self._key, self._function, self._signals = key, function, signals

    def run(self):
        result = error = None
        try:
            result = self._function()
        except Exception as exc:  # Any failure must reach the user, not the thread.
            error = exc
        try:
            self._signals.done.emit(self._key, result, error)
        except RuntimeError:
            pass  # The window was closed meanwhile.


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self._files: list[Path] = []
        self._index = -1
        self._cache: OrderedDict[Path, LoadedImage] = OrderedDict()
        self._loading: set[Path] = set()
        self._errors: dict[Path, str] = {}
        self._history: dict[Path, list[Edits]] = {}
        self._exports = 0
        self._settings = QSettings()

        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self._load_signals = _Signals(self)
        self._load_signals.done.connect(self._on_loaded)
        self._export_signals = _Signals(self)
        self._export_signals.done.connect(self._on_exported)

        self._updater = updates.Updater(self)
        self._updater.checked.connect(self._on_update_checked)
        self._updater.check_failed.connect(self._on_check_failed)
        self._updater.progress.connect(
            lambda percent: self.statusBar().showMessage(f"Downloading the update... {percent}%"))
        self._updater.downloaded.connect(self._on_update_downloaded)
        self._updater.download_failed.connect(self._on_update_failed)
        self._manual_check = False

        self.setWindowTitle(APP_NAME)
        self.setStyleSheet(STYLE)
        self.setAcceptDrops(True)

        self.view = ImageView(self)
        self.view.message = WELCOME
        self.setCentralWidget(self.view)
        self._build_actions()
        self._build_status_bar()
        self._build_crop_bar()

        self.view.zoom_changed.connect(self._update_status)
        self.view.zoom_changed.connect(self._place_crop_bar)
        self.view.crop_changed.connect(self._update_crop_bar)
        self.view.crop_accepted.connect(self.apply_crop)
        self.view.crop_cancelled.connect(self.cancel_crop)

        self.resize(1200, 820)
        geometry = self._settings.value("geometry")
        if geometry:
            self.restoreGeometry(geometry)
        self._refresh()
        if shell.is_available():
            # Let the first photo appear before anything else.
            QTimer.singleShot(3000, self._after_start)

    # ----- Interface -------------------------------------------------------

    def _action(self, text, slot, shortcuts=(), icon_name=None, tip=None) -> QAction:
        action = QAction(text, self)
        action.triggered.connect(lambda _checked=False: slot())
        action.setShortcuts([QKeySequence(s) for s in shortcuts])
        if icon_name:
            action.setIcon(icon(icon_name))
        label = (tip or text).replace("...", "")
        action.setToolTip(f"{label} ({shortcuts[0]})" if shortcuts else label)
        self.addAction(action)
        return action

    def _build_actions(self) -> None:
        a = self._action
        self.act_open = a("Open...", self.open_dialog, ["Ctrl+O"], "open")
        self.act_prev = a("Previous", lambda: self.step(-1), ["Left", "PgUp"], "previous")
        self.act_next = a("Next", lambda: self.step(1), ["Right", "PgDown", "Space"], "next")
        self.act_zoom_in = a("Zoom in", self.view.zoom_in, ["Ctrl++", "+", "Ctrl+="], "zoom_in")
        self.act_zoom_out = a("Zoom out", self.view.zoom_out, ["Ctrl+-", "-"], "zoom_out")
        self.act_fit = a("Fit to window", self.view.fit, ["Ctrl+0", "0"], "fit")
        self.act_actual = a("Actual size", lambda: self.view.set_zoom(1.0), ["Ctrl+1", "1"], "actual")
        self.act_left = a("Rotate left", lambda: self.rotate(-1), ["L"], "rotate_left")
        self.act_right = a("Rotate right", lambda: self.rotate(1), ["R"], "rotate_right")
        self.act_crop = a("Crop", self.toggle_crop, ["C"], "crop")
        self.act_crop.setCheckable(True)
        self.act_undo = a("Undo", self.undo, ["Ctrl+Z"], "undo")
        self.act_reset = a("Reset all edits", self.reset, ["Ctrl+R"])
        self.act_export = a("Export image...", self.export_photo, ["Ctrl+S"], "image",
                            "Export as JPEG or PNG")
        self.act_full = a("Full screen", self.toggle_full_screen, ["F11"])
        self.act_register = a('Add to Windows "Open with" menu', self.toggle_registration)
        self.act_register.setCheckable(True)
        self.act_thumbnails = a("Show HEIC thumbnails in Explorer", self.toggle_thumbnails)
        self.act_thumbnails.setCheckable(True)
        self.act_check = a("Check for updates...", lambda: self.check_updates(manual=True))
        self.act_auto = a("Check for updates automatically", self.toggle_auto_update)
        self.act_auto.setCheckable(True)
        self.act_about = a("About", self.about)
        self.act_quit = a("Exit", self.close, ["Ctrl+Q"])

        layout = {
            "&File": [self.act_open, None, self.act_export, None, self.act_quit],
            "&Edit": [self.act_undo, self.act_reset, None, self.act_left, self.act_right, self.act_crop],
            "&View": [self.act_prev, self.act_next, None, self.act_zoom_in, self.act_zoom_out,
                      self.act_fit, self.act_actual, None, self.act_full],
            "&Tools": [self.act_register, self.act_thumbnails],
            "&Help": [self.act_check, self.act_auto, None, self.act_about],
        }
        for title, actions in layout.items():
            menu = self.menuBar().addMenu(title)
            for action in actions:
                menu.addAction(action) if action else menu.addSeparator()

        self.toolbar = QToolBar("Toolbar", self)
        self.toolbar.setMovable(False)
        self.toolbar.setIconSize(QSize(22, 22))
        self.toolbar.setContextMenuPolicy(Qt.PreventContextMenu)
        self.addToolBar(self.toolbar)
        for action in (self.act_open, None, self.act_prev, self.act_next, None,
                       self.act_zoom_out, self.act_zoom_in, self.act_fit, self.act_actual, None,
                       self.act_left, self.act_right, self.act_crop, self.act_undo, None,
                       self.act_export):
            self.toolbar.addAction(action) if action else self.toolbar.addSeparator()
        for button in self.toolbar.findChildren(QWidget):
            button.setFocusPolicy(Qt.NoFocus)  # Keep the arrow keys for navigation.

    def _build_status_bar(self) -> None:
        self.lbl_size, self.lbl_zoom, self.lbl_position = QLabel(), QLabel(), QLabel()
        for label in (self.lbl_size, self.lbl_zoom, self.lbl_position):
            self.statusBar().addPermanentWidget(label)

    def _build_crop_bar(self) -> None:
        self.crop_bar = QFrame(self.view)
        self.crop_bar.setObjectName("cropBar")
        self.crop_label = QLabel()
        self.crop_label.setMinimumWidth(110)
        cancel, apply = QPushButton("Cancel"), QPushButton("Apply")
        apply.setObjectName("apply")
        cancel.clicked.connect(self.cancel_crop)
        apply.clicked.connect(self.apply_crop)
        row = QHBoxLayout(self.crop_bar)
        row.setContentsMargins(14, 8, 8, 8)
        for widget in (self.crop_label, cancel, apply):
            widget.setFocusPolicy(Qt.NoFocus)
            row.addWidget(widget)
        self.crop_bar.hide()

    def _update_crop_bar(self) -> None:
        left, top, right, bottom = self.view.crop_box()
        self.crop_label.setText(f"{right - left} × {bottom - top} px")

    def _place_crop_bar(self) -> None:
        self.crop_bar.adjustSize()
        self.crop_bar.move((self.view.width() - self.crop_bar.width()) // 2,
                           self.view.height() - self.crop_bar.height() - 16)

    # ----- Current photo ---------------------------------------------------

    @property
    def current(self) -> Path | None:
        return self._files[self._index] if 0 <= self._index < len(self._files) else None

    @property
    def image(self) -> LoadedImage | None:
        return self._cache.get(self.current)

    @property
    def edits(self) -> Edits:
        history = self._history.get(self.current)
        return history[-1] if history else Edits()

    def open_path(self, path: Path) -> None:
        """Open a photo, or the first photo of a folder."""
        path = path.absolute()
        try:
            if path.is_dir():
                files = list_images(path)
                if not files:
                    raise FileNotFoundError(f"No supported image in this folder:\n{path}")
                index = 0
            else:
                if not path.is_file():
                    raise FileNotFoundError(f"File not found:\n{path}")
                files = list_images(path.parent)
                names = [f.name.lower() for f in files]
                if path.name.lower() in names:
                    index = names.index(path.name.lower())
                else:  # Unusual extension: let the decoder decide.
                    files, index = [path], 0
        except OSError as exc:
            QMessageBox.warning(self, APP_NAME, str(exc))
            return
        self._index = 0  # Always a valid index for worker threads reading both.
        self._files = files
        self._index = index
        self._errors.clear()
        # Files may have changed on disk since the last time they were opened.
        self._cache.clear()
        self._show_current()

    def step(self, delta: int) -> None:
        if self._files:
            self._index = (self._index + delta) % len(self._files)
            self._show_current()

    def _show_current(self) -> None:
        self._request(self.current)
        self._refresh()
        # Decode the neighbours ahead of time once the current photo is ready.
        if self.image or self.current in self._errors:
            for delta in (1, -1):
                self._request(self._files[(self._index + delta) % len(self._files)])

    def _request(self, path: Path) -> None:
        if path in self._cache:
            self._cache.move_to_end(path)
        elif path not in self._loading and path not in self._errors:
            self._loading.add(path)
            # The photo on screen goes before its neighbours.
            self._pool.start(_Task(path, lambda: self._load(path), self._load_signals),
                             1 if path == self.current else 0)

    def _near(self) -> set[Path]:
        """The current photo and its neighbours."""
        files, index = self._files, self._index
        return {files[(index + d) % len(files)] for d in (0, 1, -1)}

    def _load(self, path: Path) -> LoadedImage | None:
        """Runs on a worker thread. Skips photos the user already moved past."""
        return load_image(path) if path in self._near() else None

    def _on_loaded(self, path: Path, image: LoadedImage | None, error) -> None:
        self._loading.discard(path)
        if error:
            self._errors[path] = str(error) or type(error).__name__
        elif image and path in self._near():
            self._cache[path] = image
            self._trim_cache()
        if path == self.current:
            self._show_current()

    def _trim_cache(self) -> None:
        """Drop photos that are no longer near, then respect the memory budget."""
        near = self._near()
        for path in [p for p in self._cache if p not in near]:
            del self._cache[path]
        for path in [p for p in self._cache if p != self.current]:
            if sum(i.byte_count for i in self._cache.values()) <= CACHE_BYTES:
                break
            del self._cache[path]

    def _refresh(self) -> None:
        """Redraw the photo and update every control."""
        message = WELCOME
        if self.current:
            error = self._errors.get(self.current)
            message = f"Cannot open {self.current.name}\n\n{error}" if error else "Loading..."
        self.crop_bar.hide()
        self.view.show_image(self.image, self.edits, message)
        self.setWindowTitle(f"{self.current.name} - {APP_NAME}" if self.current else APP_NAME)
        self._update_actions()

    def _update_actions(self) -> None:
        cropping, ready = self.view.cropping, self.image is not None
        idle = ready and not cropping
        self.act_open.setEnabled(not cropping)
        for action in (self.act_prev, self.act_next):
            action.setEnabled(len(self._files) > 1 and not cropping)
        for action in (self.act_zoom_in, self.act_zoom_out, self.act_fit, self.act_actual,
                       self.act_crop):
            action.setEnabled(ready)
        for action in (self.act_left, self.act_right):
            action.setEnabled(idle)
        self.act_export.setEnabled(idle and not self._exports)
        for action in (self.act_undo, self.act_reset):
            action.setEnabled(idle and bool(self._history.get(self.current)))
        self.act_crop.setChecked(cropping)
        self.act_register.setEnabled(shell.is_available())
        self.act_register.setChecked(shell.is_registered())
        self.act_thumbnails.setEnabled(shell.is_available())
        self.act_thumbnails.setChecked(shell.thumbnails_registered())
        self.act_check.setEnabled(shell.is_available() and not self._updater.busy)
        self.act_auto.setEnabled(shell.is_available())
        self.act_auto.setChecked(self._auto_update)
        self._update_status()

    def _update_status(self) -> None:
        if self.image:
            w, h = self.edits.output_size(self.image.size)
            self.lbl_size.setText(f"{w} × {h}")
            self.lbl_zoom.setText(f"{self.view.zoom * 100:.0f}%")
        else:
            self.lbl_size.clear()
            self.lbl_zoom.clear()
        self.lbl_position.setText(f"{self._index + 1} / {len(self._files)}" if self._files else "")

    # ----- Editing ---------------------------------------------------------

    def _push(self, edits: Edits) -> None:
        self._history.setdefault(self.current, []).append(edits)
        self._refresh()

    def rotate(self, quarter_turns: int) -> None:
        self._push(self.edits.rotated(quarter_turns))

    def undo(self) -> None:
        self._history[self.current].pop()
        self._refresh()

    def reset(self) -> None:
        self._history.pop(self.current, None)
        self._refresh()

    def toggle_crop(self) -> None:
        if self.view.cropping:
            self.cancel_crop()
            return
        self.view.start_crop()
        self.crop_bar.show()
        self._place_crop_bar()
        self._update_actions()

    def apply_crop(self) -> None:
        self._push(self.edits.cropped(self.view.crop_box(), self.image.size))

    def cancel_crop(self) -> None:
        self.view.stop_crop()
        self.crop_bar.hide()
        self._update_actions()

    # ----- Files -----------------------------------------------------------

    def open_dialog(self) -> None:
        patterns = " ".join(f"*{e}" for e in IMAGE_EXTENSIONS)
        folder = str(self.current.parent) if self.current else self._settings.value("folder", "")
        name, _ = QFileDialog.getOpenFileName(
            self, "Open photo", folder, f"Images ({patterns});;All files (*)")
        if name:
            self._settings.setValue("folder", str(Path(name).parent))
            self.open_path(Path(name))

    def _ask_target(self, title: str, filters: dict[str, str]) -> Path | None:
        """Save dialog that adds the extension of the chosen file type."""
        folder = Path(self._settings.value("export_folder", "") or self.current.parent)
        if not folder.is_dir():
            folder = self.current.parent
        dialog = QFileDialog(self, title, str(folder))
        dialog.setAcceptMode(QFileDialog.AcceptSave)
        dialog.setNameFilters(list(filters))
        dialog.setDefaultSuffix(next(iter(filters.values())))
        dialog.filterSelected.connect(lambda name: dialog.setDefaultSuffix(filters[name]))
        # Do not suggest the name of the original when it is a JPEG or PNG itself.
        same_type = self.current.suffix.lower() in (*JPEG_EXTENSIONS, ".png")
        dialog.selectFile(self.current.stem + ("-edited" if same_type else ""))
        if not dialog.exec():
            return None
        target = Path(dialog.selectedFiles()[0])
        self._settings.setValue("export_folder", str(target.parent))
        return target

    def export_photo(self) -> None:
        source, edits = self.current, self.edits
        target = self._ask_target("Export image", {
            "JPEG image (*.jpg *.jpeg)": "jpg", "PNG image (*.png)": "png"})
        if target:
            self._start_export(target, lambda: export_image(source, target, edits))

    def _start_export(self, target: Path, function) -> None:
        self._exports += 1
        self.statusBar().showMessage(f"Exporting {target.name}...")
        self._update_actions()
        self._pool.start(_Task(target, function, self._export_signals), 1)

    def _on_exported(self, target: Path, _result, error) -> None:
        self._exports -= 1
        self._update_actions()
        if error:
            self.statusBar().clearMessage()
            QMessageBox.warning(self, APP_NAME, f"Could not export {target.name}\n\n{error}")
        else:
            self.statusBar().showMessage(f"Saved {target}", 8000)

    # ----- Windows integration and misc ------------------------------------

    def toggle_registration(self) -> None:
        try:
            if shell.is_registered():
                shell.unregister()
                text = 'YAHV was removed from the "Open with" menu.'
            else:
                shell.register()
                text = ('YAHV is now in the "Open with" menu of image files.\n\n'
                        "If you move the program, use this command again.")
            QMessageBox.information(self, APP_NAME, text)
        except OSError as exc:
            QMessageBox.warning(self, APP_NAME, f"Could not update Windows settings\n\n{exc}")
        self._update_actions()

    def toggle_thumbnails(self) -> None:
        try:
            if shell.thumbnails_registered():
                shell.unregister_thumbnails()
                text = "Explorer no longer uses YAHV for thumbnails."
            else:
                shell.register_thumbnails()
                text = ("Explorer now shows thumbnails for HEIC files.\n\n"
                        "Folders you already visited may keep their old icons until you refresh them "
                        "with F5 or sign in again.")
            QMessageBox.information(self, APP_NAME, text)
        except (OSError, RuntimeError) as exc:
            QMessageBox.warning(self, APP_NAME, f"Could not update Windows settings\n\n{exc}")
        self._update_actions()

    # ----- Updates ---------------------------------------------------------

    @property
    def _auto_update(self) -> bool:
        return self._settings.value("auto_update", True, type=bool)

    def toggle_auto_update(self) -> None:
        self._settings.setValue("auto_update", not self._auto_update)
        self._update_actions()

    def _after_start(self) -> None:
        """Housekeeping once the window is up."""
        updates.clean_up(Path(sys.executable))
        try:
            shell.refresh()
        except OSError:
            pass  # The options can still be chosen again in the Tools menu.
        self._update_actions()
        last = self._settings.value("last_update_check", 0, type=int)
        # A date in the future means that the clock was changed.
        if self._auto_update and not 0 <= time.time() - last < UPDATE_INTERVAL:
            self.check_updates()

    def check_updates(self, manual: bool = False) -> None:
        self._manual_check = manual
        if manual:
            self.statusBar().showMessage("Checking for updates...")
        self._updater.check()
        self._update_actions()

    def _on_check_failed(self, error: str) -> None:
        self._update_actions()
        if self._manual_check:  # Being offline is not worth a message otherwise.
            self.statusBar().clearMessage()
            QMessageBox.warning(self, APP_NAME, f"Could not check for updates\n\n{error}")

    def _on_update_checked(self, update: updates.Update | None) -> None:
        self._settings.setValue("last_update_check", int(time.time()))
        self._update_actions()
        if self._manual_check:
            self.statusBar().clearMessage()
            if not update:
                QMessageBox.information(self, APP_NAME, f"YAHV {__version__} is the latest version.")
        if update and (self._manual_check
                       or update.version != self._settings.value("skipped_version", "")):
            self._offer_update(update)

    def _offer_update(self, update: updates.Update) -> None:
        if self.view.cropping or self._exports or QApplication.activeModalWidget():
            # Do not interrupt: ask again a little later.
            QTimer.singleShot(15000, self, lambda: self._offer_update(update))
            return
        box = QMessageBox(QMessageBox.Question, APP_NAME, f"YAHV {update.version} is available.",
                          parent=self)
        text = f"You have version {__version__}. YAHV will download the update and restart."
        if any(self._history.values()):
            text += "\n\nEdits you have not exported will be lost."
        box.setInformativeText(text)
        now = box.addButton("Update now", QMessageBox.AcceptRole)
        later = box.addButton("Later", QMessageBox.RejectRole)
        skip = box.addButton("Skip this version", QMessageBox.DestructiveRole)
        box.setDefaultButton(now)
        box.setEscapeButton(later)
        box.exec()
        if box.clickedButton() is now:
            self._updater.download(update, updates.download_path(Path(sys.executable)))
            self._update_actions()
        elif box.clickedButton() is skip:
            self._settings.setValue("skipped_version", update.version)

    def _on_update_downloaded(self, new: Path) -> None:
        exe = Path(sys.executable)
        if self._exports:  # Let the export finish first.
            QTimer.singleShot(1000, self, lambda: self._on_update_downloaded(new))
            return
        try:
            updates.install(new, exe)
            updates.restart(exe, self.current)
        except OSError as exc:
            new.unlink(missing_ok=True)
            self._on_update_failed(str(exc))
            return
        self.close()

    def _on_update_failed(self, error: str) -> None:
        self.statusBar().clearMessage()
        self._update_actions()
        box = QMessageBox(QMessageBox.Warning, APP_NAME, "The update could not be installed.",
                          parent=self)
        box.setInformativeText(f"{error}\n\nYour current version still works. "
                               "You can also download the new one yourself.")
        page = box.addButton("Open download page", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Close)
        box.exec()
        if box.clickedButton() is page:
            QDesktopServices.openUrl(QUrl(updates.RELEASES_PAGE))

    def about(self) -> None:
        QMessageBox.about(self, f"About {APP_NAME}",
                          f"<b>{APP_NAME} {__version__}</b><br>Yet Another HEIC Viewer<br><br>View, rotate, crop and export HEIC photos and other images.")

    def toggle_full_screen(self) -> None:
        full = not self.isFullScreen()
        self.menuBar().setVisible(not full)
        self.toolbar.setVisible(not full)
        self.statusBar().setVisible(not full)
        self.setWindowState(self.windowState() ^ Qt.WindowFullScreen)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and self.isFullScreen():
            self.toggle_full_screen()
        else:
            super().keyPressEvent(event)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and not self.view.cropping:
            event.acceptProposedAction()

    def dropEvent(self, event):
        name = event.mimeData().urls()[0].toLocalFile()
        if name:
            self.open_path(Path(name))

    def closeEvent(self, event):
        self._updater.blockSignals(True)
        self._updater.cancel()
        if self._exports:
            # Do not cut an export short: finish it first.
            self.statusBar().showMessage("Finishing the export...")
        elif not self.isFullScreen():
            self._settings.setValue("geometry", self.saveGeometry())
        self._pool.clear() if not self._exports else None
        self._pool.waitForDone()
        super().closeEvent(event)
