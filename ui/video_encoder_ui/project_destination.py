from pathlib import Path

from PySide6 import QtWidgets


def marked_output(parent, path):
    output = Path(path)
    session = getattr(parent, "trim_session", None)
    condition = getattr(session, "copy_condition", None)
    if not isinstance(condition, dict) or condition.get("integrality") != "incomplete":
        return output
    if output.suffix.lower() != ".mkv" or output.stem.endswith("_incomplet"):
        return output
    return output.with_name(f"{output.stem}_incomplet{output.suffix}")


def select_project_output(parent, suggested, current_project=None):
    """Choose one basename and directory for both the project and its output."""
    selected, _ = choose_project_output(parent, marked_output(parent, suggested))
    if not selected:
        return None

    output = Path(selected).expanduser()
    if not output.suffix:
        output = output.with_suffix(".mkv")
    output = marked_output(parent, output)
    error = destination_error(output, current_project)
    if error:
        QtWidgets.QMessageBox.warning(parent, "Destination invalide", error)
        return None
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        QtWidgets.QMessageBox.warning(parent, "Destination invalide", f"Impossible de créer le dossier : {error}")
        return None
    return output


def destination_error(output, current_project=None):
    if output.suffix.lower() != ".mkv":
        return "Choisis un nom sans extension ou un fichier .mkv."
    if any(parent.exists() and not parent.is_dir() for parent in output.parents):
        return "Un élément du chemin est un fichier, pas un dossier."
    if output.exists() or output.is_symlink():
        return "Une vidéo existe déjà à cette destination. Choisis un autre nom."

    project = output.with_suffix(".json")
    if project.name == "proposal.json":
        return "Choisis un autre nom pour préserver la proposition automatique."
    if project.is_symlink():
        return "Le projet de destination est un lien symbolique."
    same_project = current_project is not None and project.resolve() == Path(current_project).resolve()
    if project.exists() and (not same_project or not project.is_file()):
        return "Un autre projet JSON existe déjà à cette destination. Choisis un autre nom."
    return None


def choose_project_output(parent, suggested):
    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle("Nom et dossier du projet et de la vidéo")
    dialog.resize(800, 160)
    layout = QtWidgets.QVBoxLayout(dialog)
    layout.addWidget(QtWidgets.QLabel("Chemin complet ; les sous-dossiers manquants seront créés."))
    row = QtWidgets.QHBoxLayout()
    path = QtWidgets.QLineEdit(str(suggested))
    path.setObjectName("project-output-path")
    row.addWidget(path)
    browse = QtWidgets.QPushButton("Parcourir…")
    row.addWidget(browse)
    layout.addLayout(row)

    def browse_directory():
        current = Path(path.text()).expanduser()
        initial = next((p for p in current.parents if p.is_dir()), Path.home())
        selected = QtWidgets.QFileDialog.getExistingDirectory(dialog, "Dossier de destination", str(initial))
        if selected:
            path.setText(str(Path(selected) / current.name))

    browse.clicked.connect(browse_directory)
    from .proposal_revision import can_review_proposal, review_proposal, revised_destination

    if can_review_proposal(parent):
        review = QtWidgets.QPushButton("Revoir la proposition vidb…")
        review.setAutoDefault(False)

        def review_current_proposal():
            if review_proposal(parent):
                destination = revised_destination(parent, Path(path.text()).expanduser())
                path.setText(str(marked_output(parent, destination.with_suffix(Path(suggested).suffix))))

        review.clicked.connect(review_current_proposal)
        layout.addWidget(review)

    buttons = QtWidgets.QDialogButtonBox(
        QtWidgets.QDialogButtonBox.StandardButton.Save | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    accepted = dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
    return (path.text().strip(), "") if accepted else ("", "")

