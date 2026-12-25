import json
import subprocess
from datetime import datetime
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from .quarantine_forecast import project_trash_forecast, quarantine_forecast
from .trim_export_queue_client import TrimExportQueueClient, TrimExportQueueError


def absent_capture_rows(root, entries):
    if not root:
        return set()
    root = Path(root)
    try:
        present = set(root.iterdir())
    except OSError:
        return set()
    return {
        row for row, entry in enumerate(entries)
        if entry["state"] == "blocked"
        and (path := Path(entry["path"])).parent == root and path not in present
    }


def tracking_id(entry):
    value = entry.get("id")
    return f"Q-{value}" if value is not None else "—"


class QuarantinePolicyClient:
    def __init__(self, queue=None):
        self.queue = queue or TrimExportQueueClient()

    def request(self, operation="list", *arguments):
        output = self.queue.manage("quarantine", operation, *arguments)
        try:
            result = json.loads(output)
            if (not isinstance(result, dict) or result.get("format") != "video_encoder.quarantine"
                    or result.get("version") != 1 or not isinstance(result.get("entries"), list)
                    or not isinstance(result.get("errors"), list)):
                raise ValueError("Format inattendu")
            return result
        except (ValueError, TypeError) as error:
            raise TrimExportQueueError("Réponse du suivi de quarantaine invalide.") from error


class QuarantinePolicyDialog(QtWidgets.QDialog):
    STATE_NAMES = {
        "untracked": "Sans date", "scheduled": "Programmée", "due": "Échue",
        "blocked": "Conservée", "possible_redundancy": "Redondance possible", "absent": "Absente",
    }

    def __init__(self, parent=None, client=None):
        super().__init__(parent)
        self.client = client or QuarantinePolicyClient()
        self.entries = []
        self.absent_rows = set()
        self.setWindowTitle("Quarantaine — échéances de suppression")
        self.setWindowFlag(QtCore.Qt.WindowType.WindowMaximizeButtonHint, True)
        self.setSizeGripEnabled(True)
        self.resize(1100, 480)
        layout = QtWidgets.QVBoxLayout(self)
        description = QtWidgets.QLabel(
            "Conservation : 30 jours. Suppression automatique uniquement si tous les projets et leurs "
            "encodages sont vérifiés et qu’aucune tâche ne dépend de la source. "
            "Pour les anciens fichiers vérifiés, le prochain contrôle démarre un délai neuf de 30 jours.")
        description.setWordWrap(True)
        layout.addWidget(description)
        self.timer_label = QtWidgets.QLabel(self.timer_status())
        layout.addWidget(self.timer_label)
        self.hide_absent = QtWidgets.QCheckBox("Masquer les captures absentes")
        self.hide_absent.setChecked(True)
        self.hide_absent.toggled.connect(self.apply_absent_filter)
        filters = QtWidgets.QHBoxLayout()
        self.source_search = QtWidgets.QLineEdit()
        self.source_search.setPlaceholderText("Rechercher un titre ou un ID de suivi")
        self.source_search.setAccessibleName("Titre de source ou ID de suivi")
        self.source_search.setClearButtonEnabled(True)
        filters.addWidget(self.source_search, 1)
        self.state_filter = QtWidgets.QComboBox()
        self.state_filter.setAccessibleName("État de la capture")
        self.state_filter.addItem("Tous les états")
        for state, label in self.STATE_NAMES.items():
            self.state_filter.addItem(label, state)
        filters.addWidget(self.state_filter)
        filters.addWidget(self.hide_absent)
        self.copy_button = QtWidgets.QPushButton("Copier le nom")
        self.copy_button.setAutoDefault(False)
        filters.addWidget(self.copy_button)
        self.copy_reason_button = QtWidgets.QPushButton("Copier le motif")
        self.copy_reason_button.setAutoDefault(False)
        filters.addWidget(self.copy_reason_button)
        layout.addLayout(filters)
        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.verticalHeader().hide()
        self.table.setHorizontalHeaderLabels(
            ["ID de suivi", "Source", "Entrée / suivi", "Suppression à partir du", "État", "Motif"]
        )
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        buttons = QtWidgets.QGridLayout()
        self.enroll_button = QtWidgets.QPushButton("Activer le suivi de la sélection (30 jours)")
        self.preview_button = QtWidgets.QPushButton("Aperçu des suppressions échues")
        forecast_button = QtWidgets.QPushButton("Échéancier estimatif…")
        self.refresh_button = QtWidgets.QPushButton("Actualiser")
        self.associate_button = QtWidgets.QPushButton("Associer un projet…")
        self.repair_button = QtWidgets.QPushButton("Rechercher toutes les corrections…")
        self.manual_repair_button = QtWidgets.QPushButton("Choisir des MKV…")
        self.redundant_button = QtWidgets.QPushButton("Déclarer la capture redondante…")
        actions = (self.repair_button, self.manual_repair_button, self.redundant_button,
                   self.enroll_button, self.associate_button, self.preview_button,
                   forecast_button, self.refresh_button)
        for index, button in enumerate(actions):
            button.setAutoDefault(False)
            buttons.addWidget(button, index // 3, index % 3)
        layout.addLayout(buttons)
        close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self.refresh_button.clicked.connect(self.refresh)
        self.preview_button.clicked.connect(self.preview)
        forecast_button.clicked.connect(self.show_forecast)
        self.enroll_button.clicked.connect(self.enroll)
        self.associate_button.clicked.connect(self.associate_project)
        self.repair_button.clicked.connect(self.suggest_repairs)
        self.manual_repair_button.clicked.connect(self.repair_entries)
        self.redundant_button.clicked.connect(self.declare_redundant)
        self.table.itemSelectionChanged.connect(self.update_buttons)
        self.source_search.textChanged.connect(self.apply_absent_filter)
        self.state_filter.currentIndexChanged.connect(self.apply_absent_filter)
        self.copy_button.clicked.connect(self.copy_source_name)
        self.copy_reason_button.clicked.connect(self.copy_reason)
        self.copy_shortcut = QtGui.QShortcut(QtGui.QKeySequence.StandardKey.Copy, self.table)
        self.copy_shortcut.setContext(QtCore.Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.copy_shortcut.activated.connect(self.copy_source_name)
        self.refresh()

    @staticmethod
    def timer_status():
        try:
            result = subprocess.run(
                ["systemctl", "--user", "is-active", "video-encoder-quarantine.timer"],
                text=True, capture_output=True, check=False, timeout=3)
            return ("Suppression automatique : minuteur actif" if result.stdout.strip() == "active"
                    else "Suppression automatique : minuteur inactif (aucune purge planifiée par ce minuteur)")
        except (OSError, subprocess.TimeoutExpired):
            return "Suppression automatique : état du minuteur indisponible"

    @staticmethod
    def date_label(value):
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone().strftime("%d/%m/%Y %H:%M") if value else "—"

    def refresh(self):
        self.timer_label.setText(self.timer_status())
        try:
            result = self.client.request()
            self.entries = result["entries"]
            self.absent_rows = absent_capture_rows(result.get("root"), self.entries)
            self.message.setText("\n".join(result["errors"]))
        except (TrimExportQueueError, OSError) as error:
            self.entries = []
            self.absent_rows = set()
            self.message.setText(str(error))
        self.table.setRowCount(len(self.entries))
        for row, entry in enumerate(self.entries):
            state_key = self.state_for(row)
            state = self.STATE_NAMES.get(state_key, state_key)
            values = (tracking_id(entry), Path(entry["path"]).name,
                      self.date_label(entry.get("entered_at")),
                      self.date_label(entry.get("delete_after")), state,
                      entry.get("reason", ""))
            for column, value in enumerate(values):
                item = QtWidgets.QTableWidgetItem(value)
                item.setToolTip(value if column == 5 else entry["path"])
                self.table.setItem(row, column, item)
        self.apply_absent_filter()
        self.update_buttons()

    def apply_absent_filter(self):
        self.hide_absent.setText(f"Masquer les captures absentes ({len(self.absent_rows)})")
        state_filter = self.state_filter.currentData()
        hide_absent = self.hide_absent.isChecked() and state_filter != "absent"
        query = self.source_search.text().strip().casefold()
        for row, entry in enumerate(self.entries):
            state = self.state_for(row)
            name = Path(entry["path"]).name.casefold()
            entry_id = tracking_id(entry).casefold()
            matches_id = query in (entry_id, entry_id.removeprefix("q-"))
            hidden = ((hide_absent and state == "absent")
                      or (state_filter is not None and state != state_filter)
                      or (query not in name and not matches_id))
            self.table.setRowHidden(row, hidden)
        self.update_buttons()

    def state_for(self, row):
        return "absent" if row in self.absent_rows else self.entries[row]["state"]

    def selected_source_row(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows or self.table.isRowHidden(rows[0].row()):
            return None
        return rows[0].row()

    def copy_source_name(self):
        row = self.selected_source_row()
        if row is not None:
            QtWidgets.QApplication.clipboard().setText(Path(self.entries[row]["path"]).name)

    def copy_reason(self):
        row = self.selected_source_row()
        if row is not None:
            QtWidgets.QApplication.clipboard().setText(self.entries[row].get("reason", ""))

    def update_buttons(self):
        row = self.selected_source_row()
        self.copy_button.setEnabled(row is not None)
        self.copy_reason_button.setEnabled(row is not None and bool(self.entries[row].get("reason")))
        self.enroll_button.setEnabled(row is not None and self.entries[row]["state"] == "untracked")
        self.associate_button.setEnabled(self.enroll_button.isEnabled())
        self.repair_button.setEnabled(any(
            entry["state"] == "blocked" and entry.get("id") is not None for entry in self.entries
        ))

        self.manual_repair_button.setEnabled(self.repair_button.isEnabled())
        self.redundant_button.setEnabled(self.selected_conserved_capture() is not None)

    def selected_conserved_capture(self):
        row = self.selected_source_row()
        if row is None:
            return None
        entry = self.entries[row]
        if (entry.get("id") is not None and entry["state"] in {"blocked", "possible_redundancy"}
                and row not in self.absent_rows):
            return entry
        return None

    def declare_redundant(self):
        entry = self.selected_conserved_capture()
        if entry is None:
            return
        candidate = entry.get("candidate_output") or "/videos"
        output, _ = QtWidgets.QFileDialog.getOpenFileName(self, "MKV à conserver", candidate, "Vidéos MKV (*.mkv)")
        if not output or not self.confirm_redundancy(entry, output):
            return
        try:
            self.client.request("declare-redundant", entry["id"], output)
        except (TrimExportQueueError, OSError) as error:
            QtWidgets.QMessageBox.warning(self, "Capture conservée", str(error))
        self.refresh()

    def confirm_redundancy(self, entry, output):
        dialog = QtWidgets.QMessageBox(self)
        dialog.setWindowTitle("Déclarer la capture redondante")
        dialog.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        dialog.setText(
            f"Capture {tracking_id(entry)} : {entry['path']}\n"
            f"MKV conservé : {output}\n"
            f"Suppression automatique possible à partir du {self.date_label(entry['delete_after'])}."
        )
        confirm = dialog.addButton("Confirmer la redondance", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        cancel = dialog.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
        dialog.setDefaultButton(cancel)
        dialog.exec()
        return dialog.clickedButton() == confirm

    def suggest_repairs(self):
        try:
            preview = self.client.request("suggest-repairs")["repairs"]
            preview += self.unmatched_captures(preview)
            if not preview:
                QtWidgets.QMessageBox.information(
                    self, "Correction des entrées conservées", "Aucune capture conservée à examiner.",
                )
                return
            self.apply_repairs(preview)
        except (TrimExportQueueError, OSError, KeyError) as error:
            QtWidgets.QMessageBox.warning(self, "Correction des entrées conservées", str(error))
            self.refresh()

    def unmatched_captures(self, preview):
        reported = {capture["id"] for item in preview for capture in item.get("captures", [])}
        reported.update(item["id"] for item in preview if item.get("id") is not None)
        return [
            {"captures": [entry], "error": self.conserved_guidance(entry.get("reason", ""))}
            for row, entry in enumerate(self.entries)
            if self.state_for(row) == "blocked" and entry.get("id") not in reported
        ]

    @staticmethod
    def conserved_guidance(reason):
        if reason.startswith("Fichier absent") or "modifié depuis sa vérification" in reason:
            action = "Si l’export a été déplacé ou remplacé, utilise « Choisir des MKV… » avec son chemin actuel."
        elif "emplacement initial" in reason:
            action = "Compare les deux captures avant de déplacer le fichier à l’emplacement initial."
        elif "Aucun projet associé" in reason:
            action = "Recherche le projet qui utilise cette capture dans la file d’encodage."
        else:
            action = "Examine le motif de conservation avant toute correction."
        return f"{reason}\nÀ faire : {action}" if reason else action

    def repair_entries(self):
        outputs, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Fichiers encodés déplacés", "/videos", "Vidéos MKV (*.mkv)"
        )
        if not outputs:
            return

        try:
            preview = self.client.request("repair-batch", *outputs)["repairs"]
            self.apply_repairs(preview)
        except (TrimExportQueueError, OSError, KeyError) as error:
            QtWidgets.QMessageBox.warning(self, "Correction des entrées conservées", str(error))
            self.refresh()
            return

    def apply_repairs(self, preview):
        if not self.confirm_repairs(preview):
            return
        verified = [item for item in preview if "error" not in item]
        failed = []
        for item in verified:
            try:
                self.client.request("repair", item["id"], item["output"], "--apply")
            except (TrimExportQueueError, OSError) as error:
                failed.append(self.repair_details({**item, "error": str(error)}))
        self.refresh()
        corrected = len(verified) - len(failed)
        QtWidgets.QMessageBox.information(
            self, "Correction des entrées conservées",
            f"Entrées corrigées : {corrected} sur {len(verified)}." + ("\n\n" + "\n".join(failed) if failed else ""),
        )

    def repair_details(self, change):
        if "error" in change:
            captures = change.get("captures", [])
            sources = "\n".join(f"{tracking_id(entry)} • {entry['path']}" for entry in captures)
            project = f"Projet du reçu : {change['project']}" if change.get("project") else ""
            inputs = "\n".join(f"Source du projet : {path}" for path in change.get("sources", []))
            parts = (sources, change.get("output"), project, inputs, change["error"])
            return "\n".join(part for part in parts if part)

        return (
            f"{tracking_id(change)} • Échéance : {self.date_label(change['delete_after'])}\n"
            f"Capture : {change.get('path', '—')}\n"
            f"Avant : {change['old_output']}\nAprès : {change['output']}"
        )

    def confirm_repairs(self, changes):
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle("Rechercher toutes les corrections")
        dialog.setWindowFlag(QtCore.Qt.WindowType.WindowMaximizeButtonHint, True)
        dialog.setSizeGripEnabled(True)
        dialog.resize(1000, 620)

        layout = QtWidgets.QVBoxLayout(dialog)
        summary = QtWidgets.QLabel()
        layout.addWidget(summary)
        entries = QtWidgets.QListWidget()
        entries.setAccessibleName("Captures et exports à examiner")
        layout.addWidget(entries, 2)
        details = QtWidgets.QPlainTextEdit()
        details.setReadOnly(True)
        layout.addWidget(details, 3)

        buttons = QtWidgets.QDialogButtonBox()
        compare = buttons.addButton("Comparer les captures", QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        locate = buttons.addButton("Identifier un MKV correspondant au m2t…", QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        confirm = buttons.addButton("Confirmer les corrections", QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(QtWidgets.QDialogButtonBox.StandardButton.Close)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        rows = []

        def show_selection(row):
            if row < 0:
                details.clear()
                compare.setEnabled(False)
                locate.setEnabled(False)
                return
            change, entry = rows[row]
            note = change.get("review_notes", {}).get(entry.get("id")) if entry else None
            details.setPlainText(note or self.repair_details(change))
            compare.setEnabled(bool(entry and entry.get("original") and entry.get("path")))
            locate.setEnabled("error" in change and bool(entry and entry.get("id") is not None))

        def update_rows():
            previous = entries.currentRow()
            entries.clear()
            rows.clear()
            count = sum("error" not in change for change in changes)
            summary.setText(f"{count} correction(s) vérifiée(s) à confirmer")
            confirm.setEnabled(count > 0)
            for change in changes:
                for entry in self.repair_captures(change):
                    rows.append((change, entry))
                    name = Path(entry["path"] if entry else change["output"]).name
                    label = f"{tracking_id(entry)} • {name}" if entry else name
                    state = "À examiner" if "error" in change else "Vérifiée"
                    output = change.get("output")
                    candidate = f" → {Path(output).name}" if entry and output else ""
                    entries.addItem(f"{state} — {label}{candidate}")
            entries.setCurrentRow(min(max(0, previous), len(rows) - 1))

        def verify_selection():
            change, entry = rows[entries.currentRow()]
            checked = self.verify_repair_file(entry, change)
            if checked is None:
                return
            if "error" in checked:
                change.setdefault("review_notes", {})[entry["id"]] = self.repair_details(checked)
                show_selection(entries.currentRow())
                return
            if any(item.get("id") == checked["id"] and "error" not in item for item in changes):
                details.appendPlainText("Une correction est déjà prête pour cette capture.")
                return
            if len(change.get("captures", [])) == 1:
                changes[changes.index(change)] = checked
                update_rows()
                return
            change["captures"] = [capture for capture in change["captures"] if capture["id"] != entry["id"]]
            changes.append(checked)
            update_rows()
            entries.setCurrentRow(len(rows) - 1)

        entries.currentRowChanged.connect(show_selection)
        compare.clicked.connect(lambda: details.setPlainText(self.capture_comparison(rows[entries.currentRow()][1])))
        locate.clicked.connect(verify_selection)
        update_rows()
        return dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted

    def repair_captures(self, change):
        indexed = {entry.get("id"): entry for entry in self.entries if entry.get("id") is not None}
        captures = change.get("captures", []) if "error" in change else [change]
        return [indexed.get(entry.get("id"), entry) for entry in captures] or [None]

    def verify_repair_file(self, entry, change):
        proposed = change.get("output")
        start = str(Path(proposed).parent) if proposed else "/videos"
        output, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Fichier encodé", start, "Vidéos MKV (*.mkv)")
        if not output:
            return None
        try:
            return self.client.request("repair", entry["id"], output)["repair"]
        except (TrimExportQueueError, OSError, KeyError) as error:
            return {"captures": [entry], "output": output, "error": str(error)}

    def capture_comparison(self, entry):
        lines = [tracking_id(entry)]
        fingerprints = []
        for label, path in (("Emplacement initial", entry["original"]), ("Quarantaine", entry["path"])):
            lines.append(f"{label} : {path}")
            try:
                info = Path(path).stat()
            except OSError as error:
                lines.append(error.strerror or str(error))
                continue
            fingerprints.append((info.st_dev, info.st_ino, info.st_size))
            modified = datetime.fromtimestamp(info.st_mtime).strftime("%d/%m/%Y %H:%M:%S")
            lines.append(f"{info.st_size:,} octets • Modifié le {modified}".replace(",", " "))
        if len(fingerprints) == 2:
            first, second = fingerprints
            if first[:2] == second[:2]:
                lines.append("Les deux chemins désignent le même fichier.")
            elif first[2] != second[2]:
                lines.append("Tailles différentes : il s’agit de deux fichiers distincts.")
            else:
                lines.append("Même taille : l’identité du contenu reste à vérifier.")
        return "\n".join(lines)

    def associate_project(self):
        row = self.selected_source_row()
        if row is None or self.entries[row]["state"] != "untracked":
            return
        project, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Projet de cette capture", "/videos", "Projets (*.json)")
        if not project:
            return
        try:
            self.client.request("enroll", self.entries[row]["path"], "--project", project)
        except (TrimExportQueueError, OSError) as error:
            QtWidgets.QMessageBox.warning(self, "Source conservée — vérification nécessaire", str(error))
        self.refresh()

    def enroll(self):
        row = self.selected_source_row()
        if row is None or self.entries[row]["state"] != "untracked":
            return
        try:
            self.client.request("enroll", self.entries[row]["path"])
        except (TrimExportQueueError, OSError) as error:
            QtWidgets.QMessageBox.warning(self, "Source conservée — vérification nécessaire", str(error))
        self.refresh()

    def preview(self):
        self.refresh()
        due = [f"{tracking_id(entry)} — {entry['path']}"
               for entry in self.entries if entry["state"] == "due"]
        QtWidgets.QMessageBox.information(
            self, "Aperçu — aucune suppression effectuée",
            "\n".join(due) if due else "Aucune suppression éligible à cet instant.")

    def show_forecast(self):
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle("Échéancier estimatif de la quarantaine")
        layout = QtWidgets.QVBoxLayout(dialog)
        note = QtWidgets.QLabel(
            self.timer_status() + "\n"
            "Projection après le passage quotidien de 03 h 30. Les entrées bloquées ou sans date "
            "restent en place. Le gain dépend des blocs réellement libérés."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        tabs = QtWidgets.QTabWidget()
        layout.addWidget(tabs)
        now = datetime.now()
        tabs.addTab(self.forecast_tab(self.client.request, quarantine_forecast, now), "Captures — /commun")
        tabs.addTab(self.forecast_tab(self.project_trash_report, project_trash_forecast, now), "Corbeille — /videos")
        close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.reject)
        layout.addWidget(close)
        dialog.resize(950, 460)
        dialog.exec()
        dialog.deleteLater()


    def project_trash_report(self):
        result = json.loads(self.client.queue.manage("project-trash", "sweep"))
        if (not isinstance(result, dict) or result.get("format") != "video_encoder.project_trash_retention"
                or result.get("version") != 1 or not isinstance(result.get("entries"), list)
                or not isinstance(result.get("errors"), list)):
            raise ValueError("Réponse de la corbeille invalide.")
        return result

    @staticmethod
    def forecast_tab(read_report, calculate, now):
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        try:
            report = read_report()
            total, disk, rows = calculate(report, now)
        except (TrimExportQueueError, OSError, ValueError, KeyError, TypeError) as error:
            message = QtWidgets.QLabel(f"Échéancier indisponible : {error}")
            message.setWordWrap(True)
            layout.addWidget(message)
            return page

        if report["errors"]:
            message = QtWidgets.QLabel("Inventaire partiel : " + "\n".join(report["errors"]))
            message.setWordWrap(True)
            layout.addWidget(message)

        def go(size):
            return f"{size / 1e9:.1f}".replace(".", ",") + " Go"

        layout.addWidget(QtWidgets.QLabel(
            f"Capacité : {go(disk.total)} · Libre : {go(disk.free)} · Volume suivi : {go(total)}"
        ))
        if rows:
            table = QtWidgets.QTableWidget(len(rows), 5)
            table.setHorizontalHeaderLabels(
                ["Date", "Entrées", "Volume supprimable", "Volume restant", "Libre estimé sur le disque"]
            )
            table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
            table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
            for row, (date, count, removed, remaining, free) in enumerate(rows):
                for column, value in enumerate((date.strftime("%d/%m/%Y"), str(count), go(removed),
                                                go(remaining), go(free))):
                    table.setItem(row, column, QtWidgets.QTableWidgetItem(value))
            layout.addWidget(table)
        else:
            layout.addWidget(QtWidgets.QLabel("Aucune suppression prévisible avec les échéances actuelles."))
        return page


def show_quarantine_policy(parent):
    QuarantinePolicyDialog(parent).exec()
