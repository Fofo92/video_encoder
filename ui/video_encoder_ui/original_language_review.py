"""Choose tracks before audio analysis and subtitle extraction/OCR."""
import json
from pathlib import Path


def selection_scope(document):
    vidb = document.get("vidb") or {}
    if document.get("version") == 1:
        paths = [item["source"] for item in document.get("timeline", []) if "source" in item]
    else:
        paths = [source["path"] for source in document.get("sources", [])]
    return {"project_id": document.get("project_id"), "record_id": vidb.get("record_id"),
            "source_paths": sorted(set(paths))}


def proposed_mode(result):
    if not isinstance(result, dict) or result.get("status") != "identified":
        return None
    metadata = result.get("metadata") or {}
    version = metadata.get("language_version")
    if str(version).casefold() == "muet":
        return "silent"
    evidence = metadata.get("original_language_evidence") or {}
    modes = {"VF": "french_only", "VM": "original_without_subtitles",
             "VMST": "original_with_subtitles", "VOST": "french_with_burned_subtitles"}
    # An identified episode can provide its version without external language evidence.
    uncertain_vf = (version == "VF" and metadata.get("record_kind") != "episode"
                    and metadata.get("language_version_explicit") is not True
                    and evidence.get("status") in (None, "unknown"))
    if version in modes and not uncertain_vf:
        return modes[version]
    if evidence.get("provider") != "tmdb":
        return None
    language = evidence.get("language")
    if evidence.get("status") == "french" and language == "fr":
        return "french_only"
    if (evidence.get("status") == "foreign" and isinstance(language, str)
            and len(language) == 2 and language.isascii() and language.islower() and language != "fr"):
        return "original_with_subtitles"
    return None


def ask_mode(parent):
    from PySide6 import QtWidgets

    box = QtWidgets.QMessageBox(parent)
    box.setWindowTitle("Langue originale à confirmer")
    box.setIcon(QtWidgets.QMessageBox.Icon.Question)
    box.setText("La fiche externe ne permet pas d’établir la langue originale avec certitude.\n\n"
                "La version originale de cette œuvre est-elle en français ?\n\n"
                "Français : une piste audio française, sans sous-titres complets.\n"
                "Les sous-titres explicitement marqués forcés restent conservés.\n"
                "Autre langue : parcours habituel avec VO et sous-titres français.\n"
                "Ce choix s’applique à toutes les sources de ce montage.")
    back = box.addButton("Revenir au montage", QtWidgets.QMessageBox.ButtonRole.RejectRole)
    french = box.addButton("Oui, VO française", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
    foreign = box.addButton("Non, VO étrangère", QtWidgets.QMessageBox.ButtonRole.ActionRole)
    box.setDefaultButton(back)
    box.setEscapeButton(back)
    box.exec()
    if box.clickedButton() == french:
        return "french_only"
    if box.clickedButton() == foreign:
        return "original_with_subtitles"
    return None


def bound_mode(result, scope):
    if result.get("project_id") != scope["project_id"] or result.get("record_id") != scope["record_id"]:
        return None
    return proposed_mode(result)


def copies_to_review(result, scope):
    if (result.get("status") != "identified" or result.get("project_id") != scope["project_id"]
            or result.get("record_id") != scope["record_id"]):
        return []
    metadata = result.get("metadata") or {}
    if metadata.get("record_kind") != "episode" or metadata.get("language_version_explicit") is True:
        return []
    return metadata.get("present_copy_versions") or []


def catalogue_vf_to_review(result, scope):
    if (result.get("status") != "identified" or result.get("project_id") != scope["project_id"]
            or result.get("record_id") != scope["record_id"]):
        return False
    return (result.get("metadata") or {}).get("language_version") == "VF" and proposed_mode(result) is None


def confirm_copy_version(parent, versions, proposed, *, catalogue_hint=False):
    from PySide6 import QtWidgets

    choices = {"VF": "french_only", "VM": "original_without_subtitles",
               "VMST": "original_with_subtitles", "VOST": "french_with_burned_subtitles"}
    labels = list(choices)
    index = list(choices.values()).index(proposed) if proposed in choices.values() else 0
    context = ("Version indiquée sur la fiche vidb : VF" if catalogue_hint
               else "Versions des copies présentes : " + ", ".join(versions))
    version, accepted = QtWidgets.QInputDialog.getItem(
        parent, "Version du nouvel export",
        context + "\nConfirme la version de ce montage :", labels, index, False)
    return choices[version] if accepted else None


FRANCOPHONE_COPRODUCERS = {"belgique", "suisse", "luxembourg", "canada", "monaco"}


def with_vf_review(selection, result, scope):
    if selection["mode"] != "original_with_subtitles":
        return selection
    evidence = dict(selection.get("evidence") or {})
    evidence.pop("review_vf", None)
    if bound_mode(result, scope) == "original_with_subtitles":
        metadata = result["metadata"]
        countries = {country.strip().casefold() for country in metadata.get("countries", []) or []
                     if isinstance(country, str)}
        if (metadata.get("record_kind") == "standalone_video" and metadata.get("language_version") == "VMST"
                and "france" in countries and countries & FRANCOPHONE_COPRODUCERS):
            evidence["review_vf"] = True
    if evidence or "evidence" in selection:
        return {**selection, "evidence": evidence}
    return selection


def use_vf_for_export(monitor, project_path):
    from .trim_project_file_writer import TrimProjectFileWriter

    path = Path(project_path)
    document = json.loads(path.read_text(encoding="utf-8"))
    selection = {"mode": "french_only", "scope": selection_scope(document), "confirmed_by": "user"}
    document["track_selection"] = selection
    TrimProjectFileWriter.write_atomic(path, json.dumps(document, ensure_ascii=False, indent=2) + "\n")
    monitor.trim_session.track_selection = selection


def prepare_track_selection(monitor, project_path, choose=None):
    from .trim_project_file_writer import TrimProjectFileWriter
    from .track_options import track_capabilities
    from .media_inspection_client import MediaInspectionError

    path = Path(project_path)
    writer = monitor.trim_project_writer
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        scope = selection_scope(document)
        previous = document.get("track_selection")
        link = getattr(writer, "vidb_link", None)
        result = getattr(writer, "vidb_result", {})
        mode = bound_mode(result, scope)
        if (mode != "silent" and isinstance(previous, dict) and previous.get("scope") == scope
                and previous.get("mode") in {"french_only", "original_with_subtitles",
                                             "original_without_subtitles", "french_with_burned_subtitles", "silent"}):
            mode = None
            if link is not None and previous.get("confirmed_by") in {"external", "source_default"}:
                result = link.identify(document, path, refresh=True)
                writer.vidb_result = result
                mode = bound_mode(result, scope)
            if (mode is None or mode == previous["mode"]) and (
                    previous.get("confirmed_by") == "user" or not (
                        copies_to_review(result, scope) or catalogue_vf_to_review(result, scope))):
                selection = with_vf_review(previous, result, scope)
                if selection != previous:
                    document["track_selection"] = selection
                    TrimProjectFileWriter.write_atomic(path, json.dumps(document, ensure_ascii=False, indent=2) + "\n")
                monitor.trim_session.track_selection = selection
                return True
        else:
            mode = bound_mode(result, scope)
            if mode is None and link is not None:
                # Restored projects deliberately omit vidb metadata; request it again.
                result = link.identify(document, path, refresh=True)
                writer.vidb_result = result
                mode = bound_mode(result, scope)
        origin = "external" if mode is not None else None
        review_catalogue_vf = catalogue_vf_to_review(result, scope)
        if mode is None and not review_catalogue_vf:
            capabilities = track_capabilities(document, getattr(monitor, "media_inspection_client", None))
            if capabilities and capabilities["original_with_subtitles"]:
                mode = "original_with_subtitles"
                origin = "source_default"
        copies = copies_to_review(result, scope) if mode != "silent" else []
        if copies:
            mode = confirm_copy_version(monitor, copies, mode)
            origin = None
        elif review_catalogue_vf:
            mode = confirm_copy_version(monitor, [], "french_only", catalogue_hint=True)
            origin = None
        elif mode is None:
            mode = (choose or ask_mode)(monitor)
        if mode is None:
            return False
        selection = {"mode": mode, "scope": scope, "confirmed_by": origin or "user"}
        if origin == "external":
            selection["evidence"] = {"language_version": result["metadata"].get("language_version"),
                                     "original_language_evidence": result["metadata"].get("original_language_evidence")}
        elif origin == "source_default":
            selection["evidence"] = {"policy": "prefer_vmst_when_uncertain",
                                     "inspected_sources": list(capabilities["inspections"])}
        selection = with_vf_review(selection, result, scope)
        document["track_selection"] = selection
        TrimProjectFileWriter.write_atomic(path, json.dumps(document, ensure_ascii=False, indent=2) + "\n")
        monitor.trim_session.track_selection = selection
        label = {
            "silent": "Muet : une bande-son, sans sous-titres séparés",
            "french_only": "Audio français seul, sous-titres forcés uniquement",
            "french_with_burned_subtitles": "VOST : audio unique, sous-titres incrustés",
            "original_without_subtitles": "Audio français et VO, sans sous-titres complets",
            "original_with_subtitles": "VO et sous-titres français",
        }[mode]
        monitor.statusBar().showMessage(label, 8_000)
        return True
    except (OSError, ValueError, TypeError, KeyError, MediaInspectionError) as error:
        from PySide6 import QtWidgets
        QtWidgets.QMessageBox.warning(monitor, "Sélection des pistes impossible", str(error))
        return False
