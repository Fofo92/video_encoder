#!/usr/bin/python3

import json
import sys
import tempfile
from pathlib import Path

import mlt7 as mlt
from PySide6 import QtCore, QtGui, QtWidgets
from .shuttle_xpress import ShuttleXpressReader
from .widgets import ClickableSlider, VideoLabel
from .mlt_frame_source import MltFrameSource
from .multi_source_editor import MultiSourceEditor
from .mlt_audio_player import MltAudioPlayer
from .trim_session import (
    SegmentSelection,
    SourceReference,
    TrimSession,
)
from .segment_list import SegmentListWidget
from .active_source_tracks import ActiveSourceTracks
from .trim_project_bridge import (
    TrimProjectBridge,
    TrimProjectBridgeError,
)
from .trim_project_file_writer import (
    TrimProjectFileWriter,
)
from .trim_project_exporter import (
    TrimProjectExporter,
)
from .audio_preflight_runner import AudioPreflightRunner
from .project_destination import select_project_output
from .vidb_project_review import offer_vidb_review
from .vidb_montage_review import review_montage_identification
from .vidb_modal_browser import trace_vidb
from .vidb_project_link import VidbProjectLink
from .trim_project_file_reader import (
    TrimProjectFileReader,
)
from .trim_export_queue_client import (
    TrimExportQueueClient,
    TrimExportQueueError,
)
from .trim_export_queue_dialog import (
    TrimExportQueueDialog,
)
from .trim_export_queue_runner import (
    TrimExportQueueRunner,
)
from .trim_project_archiver import (
    TrimProjectArchiver,
)
from .media_inspection_client import (
    MediaInspectionClient,
    MediaInspectionError,
)
from .source_information_dialog import (
    SourceInformationDialog,
)
from .source_colors import source_color
from .trim_export_queue_controller import (
    TrimExportQueueController,
)
from .start_window import StartWindow
from .window_placement import place_initial_window
from .application_controller import (
    ApplicationController,
)
from .editor_window_controller import (
    EditorWindowController,
)
from .source_quarantine_client import (
    SourceQuarantineClient,
)
from .source_quarantine_dialogs import select_quarantine_sources, confirm_quarantine_sources, report_quarantine_batch
from .source_quarantine_controller import (
    SourceQuarantineController,
)
from .source_completion_controller import SourceCompletionController
from .catalogue_destination import prepare_catalogue_destination
from .audio_preflight_summary import audio_preflight_summary

PREVIEW_WIDTH = 640
PREVIEW_HEIGHT = 360
INITIAL_FRAME = 1500
DEFAULT_SOURCE_DIRECTORY = Path("/commun/to_be_cut")
DEFAULT_VIDEO_DIRECTORY = Path("/videos")

SHUTTLE_DEVICE_PATH = (
    "/dev/input/by-id/"
    "usb-Contour_Design_ShuttleXpress-event-mouse"
)

SHUTTLE_SPEED_BY_POSITION = {
    1: 1.0,
    2: 2.0,
    3: 3.0,
    4: 5.0,
    5: 10.0,
    6: 20.0,
    7: 50.0,
}

class MltFrameMonitor(MultiSourceEditor, QtWidgets.QMainWindow):
    def __init__(
        self,
        source_path,
        trim_session=None,
        project_path=None
    ):

        super().__init__()

        self.source_path = Path(source_path)
        self.trim_session = (
            trim_session
            if trim_session is not None
            else TrimSession()
        )

        if trim_session is None:
            self.source_id = "source"
            self.trim_session.add_source(
                SourceReference(
                    identifier=self.source_id,
                    path=self.source_path
                )
            )
        else:
            sources = self.trim_session.sources

            if not sources:
                raise ValueError("Le montage ne contient aucune source")
            active = next((source for source in sources if source.path.resolve() == self.source_path.resolve()), sources[0])
            self.source_id = active.identifier
            self.source_path = active.path

        self.trim_project_writer = TrimProjectFileWriter(
            TrimProjectBridge(), vidb_link=VidbProjectLink()
        )
        self.trim_project_archiver = (
            TrimProjectArchiver()
        )

        self.project_path = (
            Path(project_path)
            if project_path is not None
            else None
        )

        self.project_modified = False
        self.audio_preflight_runner = AudioPreflightRunner()
        self.pending_export = None
        self.pending_export_mode = None
        self.trim_export_queue_client = (
            TrimExportQueueClient()
        )

        self.trim_export_queue_runner = (
            TrimExportQueueRunner()
        )

        self.trim_export_queue_controller = (
            TrimExportQueueController(
                client=self.trim_export_queue_client,
                runner=self.trim_export_queue_runner,
                dialog_class=TrimExportQueueDialog,
                parent=self,
            )
        )

        self.media_inspection_client = (
            MediaInspectionClient()
        )

        self.close_after_preflight = False
        self.audio_preflight_cancel_prompt_active = False
        self.deferred_audio_preflight_result = None

        self.audio_preflight_runner.failed.connect(
            self.audio_preflight_failed
        )
        self.audio_preflight_runner.succeeded.connect(
            self.audio_preflight_succeeded
        )
        self.audio_preflight_runner.status_changed.connect(
            self.audio_preflight_status_changed
        )
        self.trim_project_exporter = (
            TrimProjectExporter()
        )
        self.trim_project_exporter.status_changed.connect(
            self.export_status_changed
        )

        self.export_warnings = []

        self.export_warning_label = QtWidgets.QLabel(self)
        self.export_warning_label.setTextFormat(
            QtCore.Qt.TextFormat.PlainText
        )
        self.export_warning_label.setVisible(False)

        self.statusBar().addPermanentWidget(
            self.export_warning_label
        )

        self.trim_project_exporter.warning_received.connect(
            self.export_warning_received
        )
        self.trim_project_exporter.succeeded.connect(
            self.export_succeeded
        )
        self.trim_project_exporter.failed.connect(
            self.export_failed
        )
        self.trim_project_exporter.progress_changed.connect(
            self.export_progress_changed
        )

        self.trim_project_exporter.stage_changed.connect(
            self.export_stage_changed
        )

        self.export_status = "idle"

        self.export_stage = None
        self.export_step = 0
        self.export_total_steps = 0
        self.export_stage_label = ""

        self.export_elapsed_clock = QtCore.QElapsedTimer()

        self.export_elapsed_timer = QtCore.QTimer(self)
        self.export_elapsed_timer.setInterval(1_000)
        self.export_elapsed_timer.timeout.connect(
            self.update_export_elapsed
        )

        self.frame_source = MltFrameSource(
            self.source_path,
            preview_width=PREVIEW_WIDTH,
            preview_height=PREVIEW_HEIGHT
        )
        self.frames_per_second = (
            self.frame_source.frames_per_second
        )

        try:
            self.validate_source_cadences()
            self.audio_player = MltAudioPlayer(self.source_path)
        except (OSError, ValueError, RuntimeError):
            self.frame_source.close()
            raise

        self.current_position = 0
        self.pending_position = 0

        self.in_position = None
        self.out_position = None

        self.previous_wheel_event_timestamp = None
        self.pending_wheel_position = 0
        self.horizontal_wheel_remainder = 0
        self.vertical_wheel_remainder = 0

        self.wheel_timer = QtCore.QTimer(self)
        self.wheel_timer.setSingleShot(True)
        self.wheel_timer.setInterval(20)
        self.wheel_timer.timeout.connect(
            self.show_pending_wheel_frame
        )
        self.scrub_timer = QtCore.QTimer(self)
        self.scrub_timer.setSingleShot(True)
        self.scrub_timer.setInterval(40)
        self.scrub_timer.timeout.connect(
            self.show_pending_frame
        )

        self.transport_position = 0
        self.transport_speed = 0.0
        self.transport_frame_remainder = 0.0

        self.transport_clock = QtCore.QElapsedTimer()

        self.transport_timer = QtCore.QTimer(self)
        self.transport_timer.setTimerType(
            QtCore.Qt.TimerType.PreciseTimer
        )
        self.transport_timer.setInterval(40)
        self.transport_timer.timeout.connect(
            self.advance_transport
        )

        self.update_window_title()
        self.video_label = VideoLabel()

        self.position_slider = ClickableSlider(
            QtCore.Qt.Orientation.Horizontal
        )

        self.position_slider.setRange(
            0,
            self.frame_source.length - 1
        )
        self.position_slider.sliderMoved.connect(
            self.schedule_scrub
        )
        self.position_slider.sliderReleased.connect(
            self.finish_scrub
        )

        self.position_slider.position_requested.connect(
            self.show_frame
        )

        self.position_label = QtWidgets.QLabel()
        self.position_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignVCenter
            | QtCore.Qt.AlignmentFlag.AlignRight
        )
        self.position_label.setMinimumWidth(300)
        self.position_label.setFixedHeight(30)
        self.position_label.setStyleSheet(
            """
            QLabel {
                border-top: 1px solid palette(dark);
                border-left: 1px solid palette(dark);
                border-right: 1px solid palette(light);
                border-bottom: 1px solid palette(light);
                border-radius: 6px;
                background: palette(alternate-base);
                color: palette(text);
                font-family: monospace;
                padding: 0 8px;
            }
            """
        )
        self.shuttle_label = QtWidgets.QLabel()
        self.shuttle_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignCenter
        )
        self.shuttle_label.setFixedSize(64, 28)
        self.update_transport_indicator(0.0)

        self.boundary_start_button = QtWidgets.QToolButton()
        self.boundary_end_button = QtWidgets.QToolButton()
        for button in (self.boundary_start_button, self.boundary_end_button):
            button.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly)
            button.setIconSize(QtCore.QSize(18, 18))
            button.setFixedSize(28, 28)
        self.boundary_start_button.clicked.connect(self.go_to_context_start)
        self.boundary_end_button.clicked.connect(self.go_to_context_end)

        self.backward_button = QtWidgets.QPushButton()
        self.backward_button.clicked.connect(
            self.accelerate_backward
        )

        self.pause_button = QtWidgets.QPushButton()
        self.pause_button.clicked.connect(
            self.pause_transport
        )

        self.forward_button = QtWidgets.QPushButton()
        self.forward_button.clicked.connect(
            self.accelerate_forward
        )

        self.in_button = QtWidgets.QPushButton("IN")
        self.in_button.clicked.connect(
            self.set_in_marker
        )
        self.in_button.setToolTip(
            "Poser le repère IN sur l’image courante (I)"
        )
        self.in_button.setFixedSize(36, 30)

        self.out_button = QtWidgets.QPushButton("OUT")
        self.out_button.clicked.connect(
            self.set_out_marker
        )
        self.out_button.setToolTip(
            "Poser le repère OUT sur l’image courante (O)"
        )
        self.out_button.setFixedSize(42, 30)

        self.add_segment_button = QtWidgets.QPushButton("+")
        self.add_segment_button.clicked.connect(
            self.add_current_segment
        )
        self.add_segment_button.setToolTip(
            "Ajouter la plage IN/OUT au montage (Entrée)"
        )
        self.add_segment_button.setFixedSize(32, 30)


        self.nudge_marker_selector = QtWidgets.QComboBox()
        self.nudge_marker_selector.addItems(["Navigation", "Modifier IN", "Modifier OUT"])
        self.nudge_marker_selector.setAccessibleName("Mode de navigation ou de modification du segment")
        self.nudge_marker_selector.setToolTip(
            "Borne à décaler avec Ctrl+← / Ctrl+→, puis Appliquer"
        )
        self.nudge_marker_selector.currentIndexChanged.connect(self.change_marker_edit_mode)
        self.nudge_backward_button = QtWidgets.QPushButton("−1")
        self.nudge_forward_button = QtWidgets.QPushButton("+1")
        self.nudge_backward_button.setToolTip("Reculer la borne choisie d’une image (Ctrl+←)")
        self.nudge_forward_button.setToolTip("Avancer la borne choisie d’une image (Ctrl+→)")
        self.nudge_backward_button.clicked.connect(lambda: self.nudge_marker(-1))
        self.nudge_forward_button.clicked.connect(lambda: self.nudge_marker(1))
        for button in (self.nudge_backward_button, self.nudge_forward_button):
            button.setFixedSize(32, 30)
        self.nudge_shortcuts = []
        for key, delta in (("Ctrl+Left", -1), ("Ctrl+Right", 1)):
            shortcut = QtGui.QShortcut(QtGui.QKeySequence(key), self)
            shortcut.setContext(QtCore.Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda step=delta: self.nudge_marker(step))
            self.nudge_shortcuts.append(shortcut)


        marker_button_stylesheet = """
            QPushButton {
                border: 1px solid palette(mid);
                border-radius: 6px;
                background: palette(button);
                font-weight: 600;
                padding: 0 4px;
            }

            QPushButton:hover {
                background: palette(light);
            }

            QPushButton:pressed {
                background: palette(midlight);
            }
        """

        self.in_button.setStyleSheet(
            marker_button_stylesheet
        )
        self.out_button.setStyleSheet(
            marker_button_stylesheet
        )

        self.add_segment_button.setStyleSheet(
            marker_button_stylesheet
        )

        def configure_icon_button(
            button,
            standard_icon,
            tooltip
        ):
            button.setText("")
            button.setIcon(
                self.style().standardIcon(
                    standard_icon
                )
            )
            button.setIconSize(
                QtCore.QSize(18, 18)
            )
            button.setFixedSize(28, 28)

            button.setToolTip(tooltip)
            button.setToolTipDuration(5_000)
            button.setAttribute(
                QtCore.Qt.WidgetAttribute.WA_AlwaysShowToolTips,
                True
            )
            button.setAccessibleName(tooltip)

            button.setStyleSheet(
                """
                QPushButton {
                    border: 1px solid palette(mid);
                    border-radius: 6px;
                    background: palette(button);
                    padding: 0;
                }

                QPushButton:hover {
                    background: palette(light);
                }

                QPushButton:pressed {
                    background: palette(midlight);
                }
                """
            )

        configure_icon_button(
            self.backward_button,
            QtWidgets.QStyle.StandardPixmap.SP_MediaSeekBackward,
            "Réduire la vitesse ou lire en arrière (J)"
        )

        configure_icon_button(
            self.pause_button,
            QtWidgets.QStyle.StandardPixmap.SP_MediaPause,
            "Mettre la lecture en pause (K)"
        )

        configure_icon_button(
            self.forward_button,
            QtWidgets.QStyle.StandardPixmap.SP_MediaSeekForward,
            "Augmenter la vitesse ou lire en avant (L)"
        )

        def create_button_group(*buttons):
            group = QtWidgets.QWidget()
            group_layout = QtWidgets.QHBoxLayout(group)
            group_layout.setContentsMargins(0, 0, 0, 0)
            group_layout.setSpacing(0)

            stylesheet = """
                QPushButton {
                    border: 1px solid palette(mid);
                    border-radius: 0;
                    background: palette(button);
                    padding: 0;
                }

                QPushButton[groupPosition="first"] {
                    border-top-left-radius: 6px;
                    border-bottom-left-radius: 6px;
                }

                QPushButton[groupPosition="middle"],
                QPushButton[groupPosition="last"] {
                    border-left: 0;
                }

                QPushButton[groupPosition="last"] {
                    border-top-right-radius: 6px;
                    border-bottom-right-radius: 6px;
                }

                QPushButton:hover {
                    background: palette(light);
                }

                QPushButton:pressed {
                    background: palette(midlight);
                }
            """

            for index, button in enumerate(buttons):
                if index == 0:
                    position = "first"
                elif index == len(buttons) - 1:
                    position = "last"
                else:
                    position = "middle"

                button.setProperty(
                    "groupPosition",
                    position
                )
                button.setStyleSheet(stylesheet)
                group_layout.addWidget(button)

            return group


        def create_vertical_separator():
            separator = QtWidgets.QFrame()
            separator.setFrameShape(
                QtWidgets.QFrame.Shape.VLine
            )
            separator.setFrameShadow(
                QtWidgets.QFrame.Shadow.Sunken
            )
            return separator


        transport_button_group = create_button_group(
            self.backward_button,
            self.pause_button,
            self.forward_button
        )


        transport_separator = create_vertical_separator()

        def create_marker_label(tooltip):
            label = QtWidgets.QLabel("--:--:--:--")
            label.setAlignment(
                QtCore.Qt.AlignmentFlag.AlignCenter
            )
            label.setFixedSize(94, 30)
            label.setToolTip(tooltip)
            label.setStyleSheet(
                """
                QLabel {
                    border-top: 1px solid palette(dark);
                    border-left: 1px solid palette(dark);
                    border-right: 1px solid palette(light);
                    border-bottom: 1px solid palette(light);
                    border-radius: 6px;
                    background: palette(alternate-base);
                    color: palette(text);
                    font-family: monospace;
                    padding: 0 4px;
                }
                """
            )
            return label


        self.in_marker_label = create_marker_label(
            "Repère IN non défini"
        )
        self.out_marker_label = create_marker_label(
            "Repère OUT non défini"
        )

        markers_widget = QtWidgets.QWidget()
        markers_layout = QtWidgets.QHBoxLayout(
            markers_widget
        )
        markers_layout.setContentsMargins(0, 0, 0, 0)
        markers_layout.setSpacing(4)
        markers_layout.addWidget(self.in_button)
        markers_layout.addWidget(self.in_marker_label)
        markers_layout.addSpacing(6)
        markers_layout.addWidget(self.out_button)
        markers_layout.addWidget(self.out_marker_label)
        markers_layout.addSpacing(6)
        markers_layout.addWidget(
            self.add_segment_button
        )
        self.nudge_marker_selector.hide()
        self.nudge_backward_button.hide()
        self.nudge_forward_button.hide()

        markers_widget.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed,
            QtWidgets.QSizePolicy.Policy.Preferred
        )

        controls_layout = QtWidgets.QHBoxLayout()
        controls_layout.setSpacing(2)

        controls_layout.addWidget(
            transport_button_group
        )
        controls_layout.addSpacing(4)
        controls_layout.addWidget(
            self.boundary_start_button
        )
        controls_layout.addWidget(
            self.boundary_end_button
        )
        controls_layout.addWidget(
            transport_separator
        )
        controls_layout.addWidget(
            self.shuttle_label
        )

        controls_layout.addSpacing(4)
        controls_layout.addWidget(markers_widget)
        controls_layout.addStretch(1)
        controls_layout.addWidget(self.position_label)

        self.segment_list = SegmentListWidget()
        self.segment_list.segment_selected.connect(
            self.select_segment
        )

        self.segment_list.delete_requested.connect(
            self.delete_segment
        )

        self.segment_list.move_requested.connect(self.move_segment_to)
        self.segment_list.delete_source_requested.connect(self.delete_source_segments)

        self.segment_list.itemSelectionChanged.connect(
            self.update_segment_navigation_actions
        )

        self.segment_list.setMinimumHeight(85)
        self.segment_list.setMaximumHeight(140)
        self.segment_list.setVisible(True)

        self.export_progress_bar = (
            QtWidgets.QProgressBar()
        )
        self.export_progress_bar.setRange(
            0,
            100
        )
        self.export_progress_bar.setValue(0)
        self.export_progress_bar.setFormat(
            "Encodage — %p %"
        )
        self.export_progress_bar.setVisible(False)


        central_widget = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(central_widget)
        layout.addWidget(self.video_label, stretch=1)
        layout.addWidget(self.position_slider)
        layout.addLayout(controls_layout)
        self.active_source_tracks = ActiveSourceTracks(self.media_inspection_client)
        segments_row = QtWidgets.QHBoxLayout()
        segments_row.addWidget(self.segment_list, stretch=3)
        segments_row.addWidget(self.active_source_tracks, stretch=2)
        layout.addLayout(segments_row)

        layout.addWidget(
            self.export_progress_bar
        )

        self.setCentralWidget(central_widget)

        def themed_icon(name, fallback):
            icon = QtGui.QIcon.fromTheme(name)

            if icon.isNull():
                icon = self.style().standardIcon(
                    fallback
                )

            return icon

        self.save_project_action = QtGui.QAction(
            "Enregistrer",
            self
        )
        self.save_project_as_action = QtGui.QAction(
            "Enregistrer sous…",
            self
        )
        self.clear_all_segments_action = QtGui.QAction(
            "Supprimer tous les segments…",
            self
        )
        self.clear_all_segments_action.setIcon(
            themed_icon(
                "edit-clear-all",
                QtWidgets.QStyle.StandardPixmap.SP_TrashIcon
            )
        )
        self.clear_all_segments_action.setToolTip(
            "Supprimer tous les segments du montage"
        )
        self.clear_all_segments_action.setStatusTip(
            "Vider le montage sans modifier le fichier source"
        )
        self.clear_all_segments_action.setEnabled(False)
        self.clear_all_segments_action.triggered.connect(
            self.clear_all_segments
        )

        self.save_project_action.setShortcut(
            QtGui.QKeySequence.StandardKey.Save
        )
        self.save_project_action.triggered.connect(
            self.save_project
        )
        self.save_project_as_action.setShortcut(
            QtGui.QKeySequence("Ctrl+Shift+S")
        )
        self.save_project_as_action.triggered.connect(
            self.save_project_as
        )

        def export_video_icon():
            icon_size = QtCore.QSize(32, 32)

            export_icon = themed_icon(
                "document-export",
                QtWidgets.QStyle.StandardPixmap.SP_DialogApplyButton
            )
            video_icon = themed_icon(
                "video-x-generic",
                QtWidgets.QStyle.StandardPixmap.SP_MediaPlay
            )

            pixmap = export_icon.pixmap(
                icon_size
            )

            painter = QtGui.QPainter(
                pixmap
            )
            painter.setRenderHint(
                QtGui.QPainter.RenderHint.Antialiasing,
                True
            )

            video_pixmap = video_icon.pixmap(
                QtCore.QSize(10, 10)
            )
            video_pixmap = video_pixmap.scaled(
                10,
                13,
                QtCore.Qt.AspectRatioMode.IgnoreAspectRatio,
                QtCore.Qt.TransformationMode.SmoothTransformation
            )

            tint_painter = QtGui.QPainter(
                video_pixmap
            )
            tint_painter.setCompositionMode(
                QtGui.QPainter.CompositionMode.CompositionMode_SourceIn
            )
            tint_painter.fillRect(
                video_pixmap.rect(),
                self.palette().color(
                    QtGui.QPalette.ColorRole.WindowText
                )
            )
            tint_painter.end()

            painter.drawPixmap(
                QtCore.QRect(
                    7,
                    11,
                    10,
                    13
                ),
                video_pixmap
            )

            painter.end()

            return QtGui.QIcon(
                pixmap
            )

        def queue_video_icon():
            icon_size = QtCore.QSize(32, 32)
            pixmap = export_video_icon().pixmap(
                icon_size
            )

            painter = QtGui.QPainter(pixmap)
            painter.setRenderHint(
                QtGui.QPainter.RenderHint.Antialiasing,
                True
            )

            badge_rectangle = QtCore.QRect(
                15,
                15,
                17,
                17
            )

            badge_pen = QtGui.QPen(
                self.palette().color(
                    QtGui.QPalette.ColorRole.Window
                ),
                1
            )
            painter.setPen(badge_pen)
            painter.setBrush(
                self.palette().color(
                    QtGui.QPalette.ColorRole.Highlight
                )
            )
            painter.drawEllipse(badge_rectangle)

            plus_pen = QtGui.QPen(
                self.palette().color(
                    QtGui.QPalette.ColorRole.HighlightedText
                ),
                3
            )
            plus_pen.setCapStyle(
                QtCore.Qt.PenCapStyle.RoundCap
            )
            painter.setPen(plus_pen)

            painter.drawLine(
                QtCore.QPoint(19, 23),
                QtCore.QPoint(28, 23)
            )
            painter.drawLine(
                QtCore.QPoint(23, 19),
                QtCore.QPoint(23, 28)
            )

            painter.end()

            return QtGui.QIcon(pixmap)

        def save_json_icon():
            icon_size = QtCore.QSize(32, 32)

            document_icon = themed_icon(
                "document-export",
                QtWidgets.QStyle.StandardPixmap.SP_DialogApplyButton
            )

            pixmap = document_icon.pixmap(
                icon_size
            )

            painter = QtGui.QPainter(
                pixmap
            )
            painter.setRenderHint(
                QtGui.QPainter.RenderHint.Antialiasing,
                True
            )

            symbol_rectangle = QtCore.QRectF(
                6,
                10,
                15,
                13
            )

            font = QtGui.QFontDatabase.systemFont(
                QtGui.QFontDatabase.SystemFont.FixedFont
            )
            font.setBold(True)
            font.setPixelSize(9)

            painter.setFont(font)

            painter.setPen(
                self.palette().color(
                    QtGui.QPalette.ColorRole.Base
                )
            )

            for horizontal_offset, vertical_offset in (
                (-1, 0),
                (1, 0),
                (0, -1),
                (0, 1)
            ):
                painter.drawText(
                    symbol_rectangle.translated(
                        horizontal_offset,
                        vertical_offset
                    ),
                    QtCore.Qt.AlignmentFlag.AlignCenter,
                    "{}"
                )

            painter.setPen(
                self.palette().color(
                    QtGui.QPalette.ColorRole.WindowText
                )
            )
            painter.drawText(
                symbol_rectangle,
                QtCore.Qt.AlignmentFlag.AlignCenter,
                "{}"
            )

            painter.end()

            return QtGui.QIcon(
                pixmap
            )

        self.save_project_action.setIcon(
            save_json_icon()
        )
        self.save_project_action.setToolTip(
            "Enregistrer le projet JSON (Ctrl+S)"
        )
        self.save_project_action.setStatusTip(
            "Enregistrer le projet de montage au format JSON"
        )

        self.export_project_action = QtGui.QAction(
            "Encoder le montage…",
            self
        )
        self.export_project_action.setShortcut(
            QtGui.QKeySequence("Ctrl+E")
        )
        self.export_project_action.triggered.connect(
            self.export_project
        )

        self.export_project_action.setIcon(
            export_video_icon()
        )
        self.export_project_action.setToolTip(
            "Encoder le montage (Ctrl+E)"
        )
        self.export_project_action.setStatusTip(
            "Encoder le montage dans un fichier MKV"
        )

        self.source_information_action = (
            QtGui.QAction(
                "Informations sur les sources…",
                self,
            )
        )
        self.source_information_action.setIcon(
            themed_icon(
                "document-properties",
                QtWidgets.QStyle.StandardPixmap.SP_FileDialogInfoView,
            )
        )
        self.source_information_action.setToolTip(
            "Afficher les informations des sources"
        )
        self.source_information_action.setStatusTip(
            "Afficher les pistes et les propriétés "
            "techniques de chaque source"
        )
        self.source_information_action.triggered.connect(
            self.show_source_information
        )

        self.queue_export_action = QtGui.QAction(
            "Identifier et mettre en file…",
            self,
        )
        self.queue_export_action.setShortcut(
            QtGui.QKeySequence("Ctrl+Shift+E")
        )
        self.queue_export_action.triggered.connect(
            lambda _checked=False: self.export_project(
                queued=True
            )
        )
        self.queue_export_action.setIcon(
            queue_video_icon()
        )
        self.queue_export_action.setToolTip(
            "Identifier dans vidb puis mettre en file "
            "(Ctrl+Shift+E)"
        )
        self.queue_export_action.setStatusTip(
            "Contrôler puis ajouter le montage "
            "à la file d’export"
        )

        self.show_export_queue_action = QtGui.QAction(
            "File des montages…",
            self,
        )
        self.show_export_queue_action.setShortcut(
            QtGui.QKeySequence("Ctrl+Shift+Q")
        )
        self.show_export_queue_action.setIcon(
            themed_icon(
                "view-list-details",
                QtWidgets.QStyle.StandardPixmap.SP_FileDialogDetailedView,
            )
        )
        self.show_export_queue_action.setToolTip(
            "Afficher la file des montages "
            "(Ctrl+Shift+Q)"
        )
        self.show_export_queue_action.setStatusTip(
            "Consulter les montages en attente, "
            "en cours ou terminés"
        )
        self.show_export_queue_action.triggered.connect(
            self.show_trim_export_queue
        )

        self.cancel_export_action = QtGui.QAction(
            "Annuler l’export",
            self
        )
        self.cancel_export_action.setIcon(
            themed_icon(
                "process-stop",
                QtWidgets.QStyle.StandardPixmap.SP_BrowserStop
            )
        )
        self.cancel_export_action.setToolTip(
            "Annuler l’encodage en cours"
        )
        self.cancel_export_action.setStatusTip(
            "Interrompre le processus d’encodage en cours"
        )
        self.cancel_export_action.setEnabled(False)
        self.cancel_export_action.triggered.connect(
            lambda _checked=False: self.cancel_export()
        )

        self.previous_frame_shortcut = QtGui.QShortcut(
            QtGui.QKeySequence("Left"),
            self
        )
        self.previous_frame_shortcut.setContext(
            QtCore.Qt.ShortcutContext.WindowShortcut
        )
        self.previous_frame_shortcut.activated.connect(
            lambda: self.schedule_wheel_move(-1)
        )

        self.next_frame_shortcut = QtGui.QShortcut(
            QtGui.QKeySequence("Right"),
            self
        )
        self.next_frame_shortcut.setContext(
            QtCore.Qt.ShortcutContext.WindowShortcut
        )
        self.next_frame_shortcut.activated.connect(
            lambda: self.schedule_wheel_move(1)
        )

        self.editor_menu_bar = self.menuBar()
        self.editor_menu_bar.setNativeMenuBar(False)
        self.sources_menu = QtWidgets.QMenu("&Sources", self.editor_menu_bar)
        self.projects_menu = QtWidgets.QMenu("&Projets", self.editor_menu_bar)
        self.montage_menu = QtWidgets.QMenu("&Montage", self.editor_menu_bar)
        self.editor_menus = (self.sources_menu, self.projects_menu, self.montage_menu)
        for menu in self.editor_menus:
            self.editor_menu_bar.addMenu(menu)
        sources_menu = self.sources_menu
        sources_menu.addAction(self.source_information_action)
        file_menu = self.projects_menu
        file_menu.addAction(
            self.save_project_action
        )
        file_menu.addAction(
            self.save_project_as_action
        )
        file_menu.addSeparator()
        file_menu.addAction(
            self.export_project_action
        )
        file_menu.addAction(
            self.queue_export_action
        )


        file_menu.addAction(
            self.cancel_export_action
        )

        montage_menu = self.montage_menu
        self.new_montage_action = QtGui.QAction("Nouveau montage…", self)
        self.new_montage_action.setIcon(themed_icon("document-new", QtWidgets.QStyle.StandardPixmap.SP_FileIcon))
        self.new_montage_action.setShortcut(QtGui.QKeySequence("Ctrl+N"))
        self.new_montage_action.triggered.connect(self.new_montage)
        montage_menu.addAction(self.new_montage_action)
        montage_menu.addAction(self.export_project_action)
        montage_menu.addAction(self.queue_export_action)
        montage_menu.addSeparator()
        for label, index in (("Ajuster IN du segment", 1), ("Ajuster OUT du segment", 2)):
            action = montage_menu.addAction(label)
            action.triggered.connect(lambda checked=False, mode=index: self.nudge_marker_selector.setCurrentIndex(mode))
        montage_menu.addAction(self.clear_all_segments_action)
        self.identify_vidb_action = QtGui.QAction("Identifier l’œuvre dans vidb", self)
        self.identify_vidb_action.setIcon(themed_icon(
            "edit-find", QtWidgets.QStyle.StandardPixmap.SP_FileDialogContentsView))
        self.identify_vidb_action.triggered.connect(self.review_vidb_project)
        self.identify_vidb_action.setEnabled(self.save_project_action.isEnabled())
        self.save_project_action.changed.connect(
            lambda: self.identify_vidb_action.setEnabled(self.save_project_action.isEnabled()))
        montage_menu.insertAction(self.export_project_action, self.save_project_action)
        montage_menu.insertAction(self.export_project_action, self.identify_vidb_action)
        self.montage_condition_action = QtGui.QAction("État de la copie à encoder…", self)
        self.montage_condition_action.triggered.connect(self.review_copy_condition)
        self.montage_condition_action.setEnabled(self.save_project_action.isEnabled())
        self.save_project_action.changed.connect(
            lambda: self.montage_condition_action.setEnabled(self.save_project_action.isEnabled()))
        montage_menu.insertAction(self.identify_vidb_action, self.montage_condition_action)
        self.reencode_project_action = QtGui.QAction("Depuis les sources du montage — VF / VM / VMST…", self)
        self.reencode_project_action.triggered.connect(self.reencode_project)
        self.reencode_project_action.setEnabled(self.save_project_action.isEnabled())
        self.save_project_action.changed.connect(
            lambda: self.reencode_project_action.setEnabled(self.save_project_action.isEnabled()))
        self.version_menu = QtWidgets.QMenu("Changer de version…", self)
        self.version_menu.addAction(self.reencode_project_action)
        montage_menu.insertMenu(self.export_project_action, self.version_menu)
        montage_menu.insertAction(self.export_project_action, self.queue_export_action)
        montage_menu.insertAction(self.export_project_action, self.show_export_queue_action)
        montage_menu.insertAction(next(action for action in montage_menu.actions() if action.isSeparator()),
                                  self.cancel_export_action)


        from .montage_toolbar import install_montage_toolbar

        self.main_toolbar = install_montage_toolbar(self)

        self.shuttle_reader = None

        try:
            self.shuttle_reader = ShuttleXpressReader(
                SHUTTLE_DEVICE_PATH
            )
        except OSError:
          self.shuttle_label.setText("⏸")
          self.shuttle_label.setToolTip(
              "Transport en pause — "
              "ShuttleXpress indisponible"
          )
        else:
            self.shuttle_reader.jogged.connect(
                self.move_by_frames
            )
            self.shuttle_reader.shuttle_changed.connect(
                self.set_transport_position
            )

        self.setup_source_controls()
        self.refresh_segment_list()

    def schedule_scrub(self, position):
        self.pending_position = position

        if not self.scrub_timer.isActive():
            self.scrub_timer.start()

    def show_pending_frame(self):
        self.show_frame(
            self.pending_position
        )

    def finish_scrub(self):
        self.scrub_timer.stop()
        self.show_frame(
            self.position_slider.value()
        )

    def start_audio_playback(self):
        self.audio_player.start(
            self.current_position
        )

    def stop_audio_playback(self, synchronize=True):
        if self.audio_player is None:
            return

        audio_position = self.audio_player.stop()

        if audio_position is None:
            return

        if (
            synchronize
            and self.frame_source is not None
            and audio_position != self.current_position
        ):
            self.show_frame(audio_position)

    def update_transport_indicator(self, speed):
        if speed == 0:
            text = "⏸"
            tooltip = "Transport en pause"
        else:
            if speed < 0:
                symbol = "◀"
                direction = "arrière"
            else:
                symbol = "▶"
                direction = "avant"

            text = f"{symbol}  ×{abs(speed):g}"
            tooltip = (
                f"Lecture {direction} "
                f"à vitesse ×{abs(speed):g}"
            )

        self.shuttle_label.setText(text)
        self.shuttle_label.setToolTip(tooltip)
        self.shuttle_label.setStyleSheet(
            """
            QLabel {
                border-top: 1px solid palette(dark);
                border-left: 1px solid palette(dark);
                border-right: 1px solid palette(light);
                border-bottom: 1px solid palette(light);
                border-radius: 6px;
                background: palette(alternate-base);
                color: palette(text);
                font-weight: 600;
                padding: 0 8px;
            }
            """
        )

    def set_transport_position(self, position):
        self.transport_position = position
        if position == 0:
            self.transport_timer.stop()
            self.stop_audio_playback()

            self.transport_speed = 0.0
            self.transport_frame_remainder = 0.0

            self.shuttle_label.setText("⏸")
            self.shuttle_label.setToolTip(
                "Transport en pause"
            )
            return

        speed = SHUTTLE_SPEED_BY_POSITION[
            abs(position)
        ]

        if position < 0:
            speed = -speed
        if (
            self.audio_player.is_playing
            and speed != 1.0
        ):
            self.stop_audio_playback()

        self.transport_speed = speed
        self.transport_frame_remainder = 0.0
        self.transport_clock.restart()

        if speed == 1.0:
            self.start_audio_playback()

        if not self.transport_timer.isActive():
            self.transport_timer.start()

        self.update_transport_indicator(speed)

    def accelerate_transport(self, direction):
        position = max(
            -max(SHUTTLE_SPEED_BY_POSITION),
            min(
                max(SHUTTLE_SPEED_BY_POSITION),
                self.transport_position + direction
            )
        )

        self.set_transport_position(position)

    def accelerate_backward(self):
        self.accelerate_transport(-1)

    def pause_transport(self):
        self.set_transport_position(0)

    def accelerate_forward(self):
        self.accelerate_transport(1)

    def advance_transport(self):
        if self.transport_speed == 0:
            return

        if self.audio_player.is_playing:
            audio_position = max(
                0,
                min(
                    self.audio_player.position,
                    self.frame_source.length - 1
                )
            )

            if audio_position != self.current_position:
                self.show_frame(audio_position)

            return

        elapsed_seconds = (
            self.transport_clock.restart()
            / 1000
        )

        self.transport_frame_remainder += (
            self.transport_speed
            * self.frames_per_second
            * elapsed_seconds
        )

        frame_count = int(
            self.transport_frame_remainder
        )

        if frame_count == 0:
            return

        self.transport_frame_remainder -= frame_count

        target_position = max(
            0,
            min(
                self.current_position + frame_count,
                self.frame_source.length - 1
            )
        )

        if target_position == self.current_position:
            self.transport_timer.stop()
            return

        self.show_frame(target_position)

    def move_by_frames(self, frame_count):
        self.show_frame(
            self.current_position + frame_count
        )

    def schedule_wheel_move(self, frame_count):
        if self.wheel_timer.isActive():
            base_position = self.pending_wheel_position
        else:
            base_position = self.current_position

        self.pending_wheel_position = max(
            0,
            min(
                base_position + frame_count,
                self.frame_source.length - 1
            )
        )

        if not self.wheel_timer.isActive():
            self.wheel_timer.start()

    def show_pending_wheel_frame(self):
        self.show_frame(
            self.pending_wheel_position
        )

    def show_previous_frame(self):
        self.move_by_frames(-1)

    def show_next_frame(self):
        self.move_by_frames(1)

    def accumulated_wheel_steps(self, axis, delta):
        attribute_name = (
            f"{axis}_wheel_remainder"
        )

        accumulated_delta = (
            getattr(self, attribute_name)
            + delta
        )

        steps = int(
            accumulated_delta / 120
        )

        setattr(
            self,
            attribute_name,
            accumulated_delta - steps * 120
        )

        return steps

    def coarse_wheel_step(self, event_timestamp):
        if self.previous_wheel_event_timestamp is None:
            elapsed_ms = None
        else:
            elapsed_ms = (
                event_timestamp
                - self.previous_wheel_event_timestamp
            )

            if elapsed_ms <= 0:
                elapsed_ms = None

        self.previous_wheel_event_timestamp = (
            event_timestamp
        )

        if elapsed_ms is None or elapsed_ms >= 180:
            return 1
        return 2 if elapsed_ms >= 80 else 3

    def timecode_for(self, position):
        total_seconds, frame_number = divmod(
            position,
            self.frames_per_second
        )
        hours, remainder = divmod(
            total_seconds,
            3600
        )
        minutes, seconds = divmod(
            remainder,
            60
        )

        return (
            f"{hours:02d}:"
            f"{minutes:02d}:"
            f"{seconds:02d}:"
            f"{frame_number:02d}"
        )

    def show_frame(self, position):
        (
            image,
            actual_position,
            _decode_duration_ms
        ) = self.frame_source.frame_at(position)

        self.current_position = actual_position

        if not self.position_slider.isSliderDown():
            self.position_slider.setValue(
                actual_position
            )

        self.video_label.set_image(image)

        self.position_label.setText(
            f"Timecode {self.timecode_for(actual_position)}"
            f"  —  Image {actual_position}"
            f"/{self.frame_source.length - 1}"
        )

    def go_to_source_start(self):
        self.show_frame(0)

    def go_to_source_end(self):
        self.show_frame(
            self.frame_source.length - 1
        )

    def selected_segment(self):
        if not self.segment_list.selectedItems():
            return None
        index = self.segment_list.currentRow()
        segments = self.trim_session.segments

        if not 0 <= index < len(segments):
            return None

        segment = segments[index]

        if segment.source_id != self.source_id:
            return None

        return segment

    def go_to_context_start(self):
        if self.export_status in {"running", "preflight", "confirming"}:
            return
        segment = MltFrameMonitor.selected_segment(self)
        self.show_frame(segment.start_frame if segment is not None else 0)

    def go_to_context_end(self):
        if self.export_status in {"running", "preflight", "confirming"}:
            return
        segment = MltFrameMonitor.selected_segment(self)
        self.show_frame(segment.end_frame if segment is not None else self.frame_source.length - 1)

    def update_segment_navigation_actions(self):
        busy = self.export_status in {"running", "preflight", "confirming"}
        selected = MltFrameMonitor.selected_segment(self) is not None
        for button, start in ((self.boundary_start_button, True), (self.boundary_end_button, False)):
            if selected:
                text = "IN" if start else "OUT"
                tooltip = "Aller à IN du segment sélectionné" if start else "Aller à OUT du segment sélectionné"
                icon_name = "go-previous" if start else "go-next"
                fallback = QtWidgets.QStyle.StandardPixmap.SP_MediaSeekBackward if start else QtWidgets.QStyle.StandardPixmap.SP_MediaSeekForward
            else:
                text = "Début source" if start else "Fin source"
                tooltip = "Aller au début de la source" if start else "Aller à la fin de la source"
                icon_name = "media-skip-backward" if start else "media-skip-forward"
                fallback = QtWidgets.QStyle.StandardPixmap.SP_MediaSkipBackward if start else QtWidgets.QStyle.StandardPixmap.SP_MediaSkipForward
            icon = QtGui.QIcon.fromTheme(icon_name)
            if icon.isNull():
                icon = self.style().standardIcon(fallback)
            button.setText(text)
            button.setIcon(icon)
            button.setToolTip(tooltip)
            button.setAccessibleName(tooltip)
            button.setVisible(selected)
            button.setEnabled(not busy)
        self.update_marker_edit_controls()

    def update_marker_edit_controls(self):
        busy = self.export_status in {"running", "preflight", "confirming"}
        selected = MltFrameMonitor.selected_segment(self)
        self.nudge_marker_selector.setEnabled(not busy and selected is not None)
        editing = not busy and getattr(self, "editing_segment_index", None) is not None
        if editing and selected is not getattr(self, "editing_segment", None):
            self.clear_active_markers()
            return
        self.nudge_backward_button.setEnabled(editing)
        self.nudge_forward_button.setEnabled(editing)
        for shortcut in self.nudge_shortcuts:
            shortcut.setEnabled(editing)
        self.in_button.setEnabled(not busy and not editing)
        self.out_button.setEnabled(not busy and not editing)
        self.save_project_action.setEnabled(not busy and not editing)
        if hasattr(self, "save_project_as_action"):
            self.save_project_as_action.setEnabled(not busy and not editing)
        self.export_project_action.setEnabled(not busy and not editing)
        self.queue_export_action.setEnabled(not busy and not editing)

    def change_marker_edit_mode(self, index):
        if self.export_status in {"running", "preflight", "confirming"}:
            return
        if index == 0:
            if getattr(self, "editing_segment_index", None) is not None:
                self.clear_active_markers()
            self.update_marker_edit_controls()
            return
        segment = MltFrameMonitor.selected_segment(self)
        if segment is None:
            self.nudge_marker_selector.setCurrentIndex(0)
            return
        if getattr(self, "editing_segment", None) is not segment:
            self.edit_selected_segment()
        self.update_marker_edit_controls()
        self.preview_nudge_marker()

    def edit_selected_segment(self):
        if self.export_status in {"running", "preflight", "confirming"}:
            return
        segment = MltFrameMonitor.selected_segment(self)
        if segment is None:
            return
        self.editing_segment_index = self.segment_list.currentRow()
        self.editing_segment = segment
        self.in_position = segment.start_frame
        self.out_position = segment.end_frame
        self.position_slider.set_markers(self.in_position, self.out_position)
        self.in_marker_label.setText(self.timecode_for(self.in_position))
        self.in_marker_label.setToolTip(f"IN : image {self.in_position}")
        self.out_marker_label.setText(self.timecode_for(self.out_position))
        self.out_marker_label.setToolTip(f"OUT : image {self.out_position}")
        self.add_segment_button.setText("Appliquer")
        self.add_segment_button.setFixedSize(76, 30)
        self.add_segment_button.setToolTip(
            f"Appliquer les repères au segment {self.editing_segment_index + 1} (Entrée)"
        )
        self.show_frame(segment.start_frame)

    def go_to_segment_start(self):
        segment = MltFrameMonitor.selected_segment(
            self
        )

        if segment is None:
            return

        self.show_frame(
            segment.start_frame
        )

    def go_to_segment_end(self):
        segment = MltFrameMonitor.selected_segment(
            self
        )

        if segment is None:
            return

        self.show_frame(
            segment.end_frame
        )

    def select_segment(self, index):
        if self.export_status in {"running", "preflight", "confirming"}:
            return

        segments = self.trim_session.segments

        if not 0 <= index < len(segments):
            return

        segment = segments[index]

        if segment.source_id != self.source_id:
            if not self.activate_source(segment.source_id):
                return
            self.segment_list.selectRow(index)

        if getattr(self, "editing_segment_index", None) is not None and index != self.editing_segment_index:
            self.clear_active_markers()

        self.show_frame(
            segment.start_frame
        )

    def delete_segment(self, index):
        if self.export_status in {"running", "preflight", "confirming"}:
            return

        segments = self.trim_session.segments

        if not 0 <= index < len(segments):
            return

        segment = segments[index]

        answer = QtWidgets.QMessageBox.question(
            self,
            "Supprimer le segment",
            "Supprimer le segment "
            f"{index + 1} du montage ?",
            (
                QtWidgets.QMessageBox.StandardButton.Yes
                | QtWidgets.QMessageBox.StandardButton.No
            ),
            QtWidgets.QMessageBox.StandardButton.No
        )

        if (
            answer
            != QtWidgets.QMessageBox.StandardButton.Yes
        ):
            return

        self.trim_session.remove_segment(
            segment
        )
        self.set_project_modified()
        self.refresh_segment_list()

    def new_montage(self):
        if self.export_status in {"running", "preflight", "confirming"}:
            return
        if not self.confirm_unsaved_changes():
            return
        source = select_media_path()
        if source is None:
            return
        window = create_editor_window(source)
        if window is not None:
            self._new_montage_window = window
            window.show()
            self.close()

    def start_new_project_from_current_source(self):
        self.trim_session.clear_segments()
        self.trim_session.project_id = None
        self.trim_session.vidb = {}
        self.project_path = None
        self.clear_active_markers()
        self.refresh_segment_list()
        self.set_project_modified(False)

    def clear_all_segments(self):
        if self.export_status in {
            "running",
            "preflight",
            "confirming"
        }:
            return

        segment_count = len(
            self.trim_session.segments
        )

        if segment_count == 0:
            return

        suffix = "s" if segment_count > 1 else ""

        answer = QtWidgets.QMessageBox.question(
            self,
            "Supprimer tous les segments",
            (
                f"Supprimer les {segment_count} "
                f"segment{suffix} du montage ?\n\n"
                "Le fichier source ne sera pas modifié."
            ),
            (
                QtWidgets.QMessageBox.StandardButton.Yes
                | QtWidgets.QMessageBox.StandardButton.No
            ),
            QtWidgets.QMessageBox.StandardButton.No
        )

        if (
            answer
            != QtWidgets.QMessageBox.StandardButton.Yes
        ):
            return

        self.trim_session.clear_segments()
        self.set_project_modified()
        self.clear_active_markers()
        self.refresh_segment_list()

    def delete_source_segments(self):
        if self.export_status in {"running", "preflight", "confirming"}:
            return
        source_id = self.source_id
        count = sum(segment.source_id == source_id for segment in self.trim_session.segments)
        if not count:
            return
        answer = QtWidgets.QMessageBox.question(
            self, "Supprimer les segments de la source",
            f"Retirer du montage tous les segments de {self.source_path.name} ({count}) ?",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        )
        if answer != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        try:
            self.trim_session.remove_source_segments(source_id)
        except ValueError as error:
            QtWidgets.QMessageBox.warning(self, "Segments conservés", str(error))
            return
        self.clear_active_markers()
        self.set_project_modified()
        self.refresh_segment_list()

    def refresh_segment_list(self):
        if hasattr(self, "active_source_tracks"):
            self.active_source_tracks.show_source(self.source_path)

        segments = self.trim_session.segments

        rows = [
            (
                index + 1,
                segment.source_id,
                self.timecode_for(
                    segment.start_frame
                ),
                self.timecode_for(
                    segment.end_frame
                ),
                self.timecode_for(
                    segment.end_frame
                    - segment.start_frame
                    + 1
                )
            )
            for index, segment in enumerate(segments)
        ]

        source_colors = {
            source.identifier: source_color(index)
            for index, source in enumerate(
                self.trim_session.sources
            )
        }

        self.segment_list.set_rows(rows, source_colors=source_colors)
        if len(self.trim_session.sources) > 1:
            source_names = {source.identifier: str(source.path) for source in self.trim_session.sources}
            for row, segment in enumerate(segments):
                item = self.segment_list.item(row, 1)
                item.setText(Path(source_names[segment.source_id]).name)
                item.setToolTip(source_names[segment.source_id])
        if hasattr(self, "update_source_controls"):
            self.update_source_controls()

        self.segment_list.setVisible(True)
        busy = self.export_status in {
            "running",
            "preflight",
            "confirming"
        }
        self.clear_all_segments_action.setEnabled(
            bool(segments) and not busy
        )
        self.segment_list.set_source_delete_state(
            self.source_path.name, not busy and any(segment.source_id == self.source_id for segment in segments)
        )

        active_source_color = source_colors[
            self.source_id
        ]

        visible_segments = [
            (
                segment.start_frame,
                segment.end_frame,
                source_colors[segment.source_id],
            )
            for segment in segments
            if segment.source_id == self.source_id
        ]

        self.position_slider.set_segments(
            visible_segments,
            selection_color=active_source_color
        )

        self.update_segment_navigation_actions()

    def clear_active_markers(self):
        self.editing_segment_index = None
        self.editing_segment = None
        self.add_segment_button.setText("+")
        self.add_segment_button.setFixedSize(32, 30)
        self.add_segment_button.setToolTip(
            "Ajouter la plage IN/OUT au montage (Entrée)"
        )
        self.in_position = None
        self.out_position = None

        self.in_marker_label.setText(
            "--:--:--:--"
        )
        self.in_marker_label.setToolTip(
            "Repère IN non défini"
        )

        self.out_marker_label.setText(
            "--:--:--:--"
        )
        self.out_marker_label.setToolTip(
            "Repère OUT non défini"
        )

        self.position_slider.set_markers(
            None,
            None
        )
        if hasattr(self, "nudge_marker_selector"):
            blocker = QtCore.QSignalBlocker(self.nudge_marker_selector)
            self.nudge_marker_selector.setCurrentIndex(0)
            del blocker
            self.update_marker_edit_controls()

    def add_current_segment(self):
        if self.export_status in {"running", "preflight", "confirming"}:
            return

        if (
            self.in_position is None
            or self.out_position is None
        ):
            QtWidgets.QMessageBox.information(
                self,
                "Segment incomplet",
                "Pose les repères IN et OUT "
                "avant d’ajouter le segment."
            )
            return

        try:
            segment = SegmentSelection(
                source_id=self.source_id,
                start_frame=self.in_position,
                end_frame=self.out_position
            )
            editing_index = getattr(self, "editing_segment_index", None)
            if editing_index is None:
                self.trim_session.add_segment(segment)
            else:
                segments = self.trim_session.segments
                if (
                    not 0 <= editing_index < len(segments)
                    or segments[editing_index] is not self.editing_segment
                ):
                    raise ValueError(
                        "Le segment a changé. Sélectionne-le à nouveau puis clique sur Modifier."
                    )
                self.trim_session.replace_segment(editing_index, segment)
        except ValueError as error:
            QtWidgets.QMessageBox.warning(
                self,
                "Segment invalide",
                str(error)
            )
            return
        self.set_project_modified()
        self.refresh_segment_list()
        self.clear_active_markers()

    def set_in_marker(self):
        if self.export_status in {"running", "preflight", "confirming"}:
            return
        if getattr(self, "editing_segment_index", None) is not None:
            return

        position = self.current_position

        if (
            self.out_position is not None
            and position > self.out_position
        ):
            QtWidgets.QMessageBox.warning(
                self,
                "Repère IN invalide",
                "Le repère IN ne peut pas être "
                "placé après le repère OUT."
            )
            return

        self.in_position = position
        self.position_slider.set_markers(
            self.in_position,
            self.out_position
        )
        timecode = self.timecode_for(position)

        self.in_marker_label.setText(timecode)
        self.in_marker_label.setToolTip(
            f"IN : image {position}"
        )

    def preview_nudge_marker(self, _index=None):
        if self.export_status in {"running", "preflight", "confirming"}:
            return
        index = self.nudge_marker_selector.currentIndex()
        if index == 0 or getattr(self, "editing_segment_index", None) is None:
            return
        position = self.in_position if index == 1 else self.out_position
        if position is not None:
            self.show_frame(position)

    def nudge_marker(self, delta):
        if self.export_status in {"running", "preflight", "confirming"}:
            return
        index = self.nudge_marker_selector.currentIndex()
        if index == 0 or getattr(self, "editing_segment_index", None) is None:
            return
        adjusting_in = index == 1
        position = self.in_position if adjusting_in else self.out_position
        if position is None:
            self.statusBar().showMessage("Clique sur Modifier ou pose le repère choisi avant de le décaler.", 5000)
            return
        proposed = position + delta
        if not 0 <= proposed < self.frame_source.length:
            self.statusBar().showMessage("La borne ne peut pas dépasser les limites de la source.", 5000)
            return
        other = self.out_position if adjusting_in else self.in_position
        if other is not None and ((adjusting_in and proposed >= other) or (not adjusting_in and proposed <= other)):
            self.statusBar().showMessage("Le segment doit conserver au moins deux images.", 5000)
            return
        if adjusting_in:
            self.in_position = proposed
            label, name = self.in_marker_label, "IN"
        else:
            self.out_position = proposed
            label, name = self.out_marker_label, "OUT"
        self.position_slider.set_markers(self.in_position, self.out_position)
        label.setText(self.timecode_for(proposed))
        label.setToolTip(f"{name} : image {proposed}")
        self.show_frame(proposed)
        message = f"{name} : image {proposed}"
        if getattr(self, "editing_segment_index", None) is not None:
            message += " — clique sur Appliquer pour modifier le segment."
        self.statusBar().showMessage(message, 5000)

    def set_out_marker(self):
        if self.export_status in {"running", "preflight", "confirming"}:
            return
        if getattr(self, "editing_segment_index", None) is not None:
            return

        position = self.current_position

        if (
            self.in_position is not None
            and position < self.in_position
        ):
            QtWidgets.QMessageBox.warning(
                self,
                "Repère OUT invalide",
                "Le repère OUT ne peut pas être "
                "placé avant le repère IN."
            )
            return

        self.out_position = position
        self.position_slider.set_markers(
            self.in_position,
            self.out_position
        )

        timecode = self.timecode_for(position)

        self.out_marker_label.setText(timecode)
        self.out_marker_label.setToolTip(
            f"OUT : image {position}"
        )

    def show_trim_export_queue(self):
        self.trim_export_queue_controller.show()


    def show_source_information(self):
        try:
            inspected_sources = [
                self.media_inspection_client.inspect(
                    source.path
                )
                for source in self.trim_session.sources
            ]
        except MediaInspectionError as error:
            QtWidgets.QMessageBox.warning(
                self,
                "Inspection impossible",
                str(error),
            )
            return

        dialog = SourceInformationDialog(
            inspected_sources,
            self,
        )
        dialog.exec()

    def save_project(self):
        if self.export_status in {"running", "preflight", "confirming"}:
            return None
        if getattr(self, "_proposal_revised", False) and self.project_path is not None:
            self._proposal_revised = False
            return self.save_project_as()

        if self.project_path is None:
            suggested_path = (
                DEFAULT_VIDEO_DIRECTORY
                / self.source_path.with_suffix(".json").name
            )
            suggested_path = prepare_catalogue_destination(
                self, getattr(self, "trim_session", None), self.source_path,
                suggested_path, getattr(self, "trim_project_writer", None))
            if suggested_path is None:
                return None
            from .proposal_revision import choose_project_json

            selected_path = choose_project_json(self, "Enregistrer le projet", suggested_path.with_suffix(".json"))
            if not selected_path:
                return None
            return self.write_project(selected_path)

        if self.project_path.name == "proposal.json":
            return self.save_project_as()

        return self.write_project(self.project_path)

    def save_project_as(self):
        if self.export_status in {"running", "preflight", "confirming"}:
            return None

        if self.project_path is None or self.project_path.name == "proposal.json":
            suggested_path = (
                self.source_path.parent
                / self.source_path.with_suffix(".json").name
            )
        else:
            suggested_path = self.project_path

        suggested_path = prepare_catalogue_destination(
            self, getattr(self, "trim_session", None), self.source_path,
            suggested_path, getattr(self, "trim_project_writer", None))
        if suggested_path is None:
            return None
        suggested_path = suggested_path.with_suffix(".json")

        from .proposal_revision import choose_project_json

        selected_path = choose_project_json(self, "Enregistrer sous…", suggested_path)
        if not selected_path:
            return None

        destination = Path(selected_path)
        if not destination.suffix:
            destination = destination.with_suffix(".json")
        if destination.suffix.lower() != ".json":
            QtWidgets.QMessageBox.warning(
                self, "Destination invalide", "Choisis un fichier .json."
            )
            return None
        if destination.name == "proposal.json":
            QtWidgets.QMessageBox.warning(
                self,
                "Proposition protégée",
                "Choisis un autre nom pour préserver la proposition automatique.",
            )
            return None
        if destination.exists():
            answer = QtWidgets.QMessageBox.question(
                self,
                "Remplacer le projet ?",
                f"Le fichier existe déjà :\n{destination}\n\nLe remplacer ?",
                QtWidgets.QMessageBox.StandardButton.Yes
                | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No,
            )
            if answer != QtWidgets.QMessageBox.StandardButton.Yes:
                return None
        return self.write_project(destination)

    def write_project(self, destination):
        from .montage_duration import confirm_montage_duration

        if not confirm_montage_duration(self):
            return None

        try:
            destination = self.trim_project_writer.save(
                self.trim_session,
                destination
            )
        except (
            OSError,
            ValueError,
            TrimProjectBridgeError
        ) as error:
            QtWidgets.QMessageBox.critical(
                self,
                "Échec de l’enregistrement",
                str(error)
            )
            return None

        self.project_path = destination
        self._proposal_revised = False
        self.set_project_modified(False)
        self.statusBar().showMessage(
            f"Projet enregistré : {destination}",
            5_000
        )

        vidb_result = getattr(self.trim_project_writer, "vidb_result", None)
        if isinstance(vidb_result, dict) and vidb_result.get("status") == "identified":
            self.statusBar().showMessage(f"Projet enregistré · fiche vidb {vidb_result['record_id']}", 8_000)
        elif isinstance(vidb_result, dict) and vidb_result.get("status") != "disabled":
            self.statusBar().showMessage("Projet enregistré · identification vidb à compléter (menu Montage)", 8_000)

        if self.trim_project_writer.cleanup_warnings:
            QtWidgets.QMessageBox.warning(
                self, "Projet enregistré ; nettoyage différé",
                "Le montage est enregistré. Les intermédiaires suivants sont conservés :\n\n"
                + "\n".join(self.trim_project_writer.cleanup_warnings),
            )

        return destination

    def review_copy_condition(self, _checked=False, *, force=True):
        if self.export_status in {"running", "preflight", "confirming"} or not self.trim_session.segments:
            return False
        from .montage_condition_dialog import review_montage_condition

        return review_montage_condition(self, self.trim_session, force=force)

    def review_vidb_project(self):
        trace_vidb("identification action; editor status=" + str(self.export_status))
        if self.export_status in {"running", "preflight", "confirming"}:
            return
        if self.source_path is None:
            return
        if not self.review_copy_condition(force=False):
            return
        suggested = self.project_path
        if suggested is None or Path(suggested).name == "proposal.json":
            suggested = DEFAULT_VIDEO_DIRECTORY / self.source_path.with_suffix(".json").name
        if review_montage_identification(
                self, self.trim_session, self.source_path, suggested, self.trim_project_writer):
            self.export_project(queued=True, identified_review=True)

    def select_output_path(self, suggested, identified_review=False):
        self._destination_review_done = False
        if not self.review_copy_condition(force=False):
            return None
        if identified_review:
            result = getattr(getattr(self, "trim_project_writer", None), "vidb_result", None) or {}
            metadata = result.get("metadata", {})
            if metadata.get("record_kind") == "episode":
                from .catalogue_destination import confirm_episode_destination
                from .episode_destination import suggested_episode_output

                proposed = suggested_episode_output(metadata, suggested)
                while True:
                    selected = select_project_output(self, proposed, self.project_path)
                    if selected is not None:
                        self._destination_review_done = True
                        return selected
                    proposed = confirm_episode_destination(self, metadata, suggested, result.get("review_url"))
                    if proposed is None:
                        return None
            if result.get("status") == "identified" and metadata.get("record_kind") == "standalone_video":
                from .catalogue_destination import suggested_film_output

                proposed = suggested_film_output(metadata, suggested)
                self._destination_review_done = True
                return select_project_output(self, proposed, self.project_path)
        suggested = prepare_catalogue_destination(
            self, self.trim_session, self.source_path, suggested, getattr(self, "trim_project_writer", None),
            continue_export=True)
        if suggested is None:
            return None
        self._destination_review_done = True
        selected = select_project_output(self, suggested, self.project_path)
        result = getattr(getattr(self, "trim_project_writer", None), "vidb_result", None) or {}
        metadata = result.get("metadata", {})
        while selected is None and metadata.get("record_kind") == "episode":
            from .catalogue_destination import confirm_episode_destination

            suggested = confirm_episode_destination(self, metadata, suggested, result.get("review_url"))
            if suggested is None:
                return None
            selected = select_project_output(self, suggested, self.project_path)
        return selected

    def reencode_project(self):
        if (self.trim_project_exporter.is_running or self.audio_preflight_runner.is_running
                or self.pending_export is not None):
            return
        from .reencode_project import prepare_reencode
        if not self.review_copy_condition(force=False):
            return
        prepared = prepare_reencode(self)
        if prepared is None:
            return
        self.trim_session = prepared.session
        self.project_path = prepared.project_path
        self.set_project_modified(False)
        if not offer_vidb_review(self, self.trim_project_writer, before_encoding=True):
            return
        self.pending_export_mode = "queued"
        self.pending_export = (prepared.project_path, prepared.output_path)
        try:
            self.audio_preflight_runner.start(prepared.project_path)
        except RuntimeError as error:
            self.pending_export = None
            self.pending_export_mode = None
            self.export_status_changed("failed")
            QtWidgets.QMessageBox.warning(self, "Contrôle audio indisponible", str(error))

    def export_project(self, queued=False, identified_review=False):
        trace_vidb(f"export requested; queued={queued}; identified_review={identified_review}")
        if (
            self.trim_project_exporter.is_running
            or self.audio_preflight_runner.is_running
            or self.pending_export is not None
        ):
            trace_vidb("export deferred: exporter, audio preflight or pending export is active")
            return

        if not self.trim_session.segments:
            trace_vidb("export stopped: montage has no added segment")
            QtWidgets.QMessageBox.information(
                self,
                "Montage vide",
                "Ajoute au moins un segment avant "
                "de lancer l’export."
            )
            return

        suggested = self.project_path
        if suggested is None or Path(suggested).name == "proposal.json":
            suggested = DEFAULT_VIDEO_DIRECTORY / self.source_path.with_suffix(".json").name
        if identified_review:
            output_path = self.select_output_path(Path(suggested).with_suffix(".mkv"), identified_review=True)
        else:
            output_path = self.select_output_path(Path(suggested).with_suffix(".mkv"))
        if output_path is None:
            trace_vidb("destination selection returned no path")
            return
        project_path = self.write_project(Path(output_path).with_suffix(".json"))
        if project_path is None:
            return
        if not getattr(self, "_destination_review_done", False):
            if not offer_vidb_review(self, getattr(self, "trim_project_writer", None), before_encoding=True):
                return

        from .original_language_review import prepare_track_selection
        if not prepare_track_selection(self, project_path):
            return

        self.pending_export_mode = (
            "queued"
            if queued
            else "immediate"
        )

        self.pending_export = (project_path, output_path)

        try:
            self.audio_preflight_runner.start(project_path)
        except RuntimeError as error:
            self.export_status_changed("failed")
            self.pending_export = None
            self.pending_export_mode = None
            QtWidgets.QMessageBox.warning(
                self,
                "Contrôle audio indisponible",
                str(error)
            )

    def audio_preflight_status_changed(self, status):
        if status == "running":
            self.export_status_changed("preflight")
            return

        if status not in {"succeeded", "failed", "cancelled"}:
            return

        if self.close_after_preflight:
            self.pending_export = None
            self.pending_export_mode = None
            QtCore.QTimer.singleShot(0, self.close)
            return

        if status == "cancelled":
            self.pending_export = None
            self.pending_export_mode = None
            self.export_status_changed("cancelled")
        elif status == "succeeded":
            self.export_status_changed(
                "confirming"
                if self.pending_export is not None
                else "cancelled"
            )

    def confirm_audio_preflight(self, report, mode, output_path):
        text, details = audio_preflight_summary(report, output_path)
        message_box = QtWidgets.QMessageBox(self)
        message_box.setWindowTitle("Contrôle audio avant export")
        message_box.setIcon(QtWidgets.QMessageBox.Icon.NoIcon)
        message_box.setTextFormat(QtCore.Qt.TextFormat.RichText)
        message_box.setText(text)
        message_box.setDetailedText(details)

        cancel_button = message_box.addButton(
            "Annuler",
            QtWidgets.QMessageBox.ButtonRole.RejectRole,
        )
        action_button = message_box.addButton(
            (
                "Ajouter à la file"
                if mode == "queued"
                else "Exporter"
            ),
            QtWidgets.QMessageBox.ButtonRole.AcceptRole,
        )
        vf_button = None
        if report.get("vf_suggested") is True:
            message_box.setInformativeText(
                "VF suggérée : les pistes françaises et qaa sont identiques sur les segments retenus. "
                "Aucun paquet de sous-titres n’a été détecté dans les pistes sélectionnées."
            )
            vf_button = message_box.addButton("Utiliser VF pour cet export", QtWidgets.QMessageBox.ButtonRole.ActionRole)
            action_button.setText("Conserver VMST")
        message_box.setDefaultButton(cancel_button)
        message_box.exec()

        if vf_button is not None and message_box.clickedButton() is vf_button:
            return "use_vf"
        return message_box.clickedButton() is action_button

    def audio_preflight_succeeded(self, report):
        if self.audio_preflight_cancel_prompt_active:
            self.deferred_audio_preflight_result = (
                "succeeded",
                report,
            )
            return

        if self.pending_export is None:
            return

        pending_export = self.pending_export

        pending_export_mode = (
            self.pending_export_mode
        )

        _project_path, output_path = pending_export

        confirmed = self.confirm_audio_preflight(
            report,
            pending_export_mode,
            output_path,
        )

        if self.pending_export != pending_export:
            return

        if confirmed == "use_vf":
            self.run_vf_preflight(pending_export[0])
            return

        self.pending_export = None
        self.pending_export_mode = None

        if not confirmed:
            self.export_status_changed("cancelled")
            return

        project_path, output_path = pending_export

        try:
            project_path = (
                self.trim_project_archiver.archive(
                    project_path,
                    output_path,
                )
            )
        except OSError as error:
            self.export_status_changed("failed")
            QtWidgets.QMessageBox.warning(
                self,
                "Archivage du projet impossible",
                str(error),
            )
            return

        if pending_export_mode == "queued":
            try:
                self.trim_export_queue_client.enqueue(
                    project_path,
                    output_path,
                )
            except TrimExportQueueError as error:
                self.export_status_changed("failed")
                QtWidgets.QMessageBox.warning(
                    self,
                    "Mise en file impossible",
                    str(error),
                )
                return

            self.export_status_changed("queued")
            self.statusBar().showMessage(
                f"Montage ajouté à la file : {output_path}",
                5_000,
            )
            dialog = QtWidgets.QMessageBox(self)
            dialog.setWindowTitle("Montage ajouté à la file")
            dialog.setText("Le montage a été ajouté à la file.")
            new = dialog.addButton("Nouveau montage", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
            current = dialog.addButton("Revenir au montage actuel", QtWidgets.QMessageBox.ButtonRole.RejectRole)
            close = dialog.addButton("Fermer la fenêtre", QtWidgets.QMessageBox.ButtonRole.ActionRole)
            dialog.setDefaultButton(current)
            dialog.exec()
            if dialog.clickedButton() is new:
                self.new_montage()
            elif dialog.clickedButton() is close:
                self.close()
            else:
                # A queued job reads its project later. Further edits must be
                # saved under a new path, never over that queued project.
                self.project_path = None
                self.trim_session.project_id = None
                self.set_project_modified(True)
            return

        try:
            self.trim_project_exporter.start(
                project_path,
                output_path
            )
        except RuntimeError as error:
            self.export_status_changed("failed")
            QtWidgets.QMessageBox.warning(
                self,
                "Export indisponible",
                str(error)
            )

    def run_vf_preflight(self, project_path):
        from .original_language_review import use_vf_for_export

        try:
            use_vf_for_export(self, project_path)
            self.audio_preflight_runner.start(project_path)
        except (OSError, ValueError, RuntimeError) as error:
            self.audio_preflight_failed(str(error))

    def audio_preflight_failed(self, message):
        if self.audio_preflight_cancel_prompt_active:
            self.deferred_audio_preflight_result = (
                "failed",
                message,
            )
            return

        self.pending_export = None
        self.pending_export_mode = None

        if self.close_after_preflight:
            return

        self.export_status_changed("failed")
        QtWidgets.QMessageBox.warning(
            self,
            "Échec du contrôle audio",
            message
        )

    def export_status_changed(self, status):
        self.export_status = status
        running = status in {"running", "preflight", "confirming"}

        self.export_project_action.setEnabled(
            not running
        )
        self.queue_export_action.setEnabled(
            not running
        )
        self.save_project_action.setEnabled(
            not running
        )
        if hasattr(self, "save_project_as_action"):
            self.save_project_as_action.setEnabled(not running)

        self.clear_all_segments_action.setEnabled(
            bool(self.trim_session.segments)
            and not running
        )

        self.cancel_export_action.setEnabled(
            status in {"running", "preflight"}
        )

        self.in_button.setEnabled(
            not running
        )
        self.out_button.setEnabled(
            not running
        )
        self.add_segment_button.setEnabled(
            not running
        )
        self.segment_list.setEnabled(
            not running
        )

        self.update_segment_navigation_actions()
        if hasattr(self, "update_source_controls"):
            self.update_source_controls()


        if status in {"preflight", "confirming"}:
            message = (
                "Contrôle audio en cours…"
                if status == "preflight"
                else "Confirmation audio en attente…"
            )
            self.export_elapsed_timer.stop()

            if status in {
                "succeeded",
                "failed",
                "cancelled"
            }:
              self.export_progress_bar.setVisible(True)

            self.export_progress_bar.setRange(0, 0)
            self.export_progress_bar.setFormat(message)
            self.export_progress_bar.setVisible(True)
            self.statusBar().showMessage(message)
            return

        self.export_progress_bar.setRange(0, 100)

        if running:
            self.export_warnings.clear()
            self.export_warning_label.clear()
            self.export_warning_label.setToolTip("")
            self.export_warning_label.setVisible(False)

            self.export_stage = None
            self.export_step = 0
            self.export_total_steps = 0
            self.export_stage_label = ""

            self.export_progress_bar.setRange(
                0,
                100
            )
            self.export_progress_bar.setValue(0)
            self.export_progress_bar.setFormat(
                "Export : préparation…"
            )
            self.export_progress_bar.setVisible(True)

            self.export_elapsed_clock.start()
            self.export_elapsed_timer.start()
            self.update_export_elapsed()
            return

        self.export_elapsed_timer.stop()

        if status == "succeeded":
            self.export_progress_bar.setValue(100)
            self.export_progress_bar.setFormat(
                "Export terminé — %p %"
            )
        elif status == "failed":
            self.export_progress_bar.setFormat(
                "Échec de l’export — %p %"
            )
        elif status == "cancelled":
            self.export_progress_bar.setFormat(
                "Export annulé — %p %"
            )
        elif status == "queued":
            self.export_progress_bar.setValue(0)
            self.export_progress_bar.setFormat(
                "Montage ajouté à la file"
            )
            self.export_progress_bar.setVisible(False)

        messages = {
            "succeeded": "Export terminé",
            "failed": "Échec de l’export",
            "cancelled": "Export annulé",
            "queued": "Montage ajouté à la file"
        }

        message = messages.get(status, status)

        if self.export_elapsed_clock.isValid():
            message = (
                f"{message} — "
                f"{self.format_elapsed_time()}"
            )

        self.statusBar().showMessage(message)

    def export_warning_received(self, event):
        self.export_warnings.append(dict(event))

        count = len(self.export_warnings)
        suffix = "s" if count > 1 else ""

        self.export_warning_label.setText(
            f"⚠ {count} avertissement{suffix}"
        )

        messages = [
            str(item.get("message", "Avertissement d’export"))
            for item in self.export_warnings
        ]

        self.export_warning_label.setToolTip(
            "\n\n".join(messages)
        )
        self.export_warning_label.setVisible(True)

    def export_stage_changed(self, event):
        self.export_stage = event["stage"]
        self.export_step = event["step"]
        self.export_total_steps = event["total"]
        self.export_stage_label = (
            self.export_stage_name(event)
        )

        self.export_audio_parallel = bool(event.get("parallel"))
        measurable = self.export_stage in {
            "video",
            "audio"
        }

        self.export_progress_bar.setVisible(
            measurable
        )

        if self.export_audio_parallel:
            self.export_progress_bar.setRange(0, 0)
        elif measurable:
            self.export_progress_bar.setRange(
                0,
                100
            )
            self.export_progress_bar.setValue(0)

        self.update_export_progress_format()
        self.update_export_elapsed()

    def export_stage_name(self, event):
        stage = event["stage"]

        if stage == "video":
            return "Vidéo"

        if stage == "audio":
            if event.get("parallel"):
                return "Audio français + original (parallèle)"
            roles = {
                "french": "Audio français",
                "original": "Audio original"
            }

            return roles.get(
                event.get("role"),
                "Audio"
            )

        if stage == "subtitles":
            return "Sous-titres"

        if stage == "remux":
            return "Remuxage final"

        return stage

    def export_progress_changed(self, percentage):
        if getattr(self, "export_audio_parallel", False):
            return
        if self.export_stage not in {
            "video",
            "audio"
        }:
            return

        self.export_progress_bar.setValue(
            percentage
        )
        self.update_export_progress_format()

    def update_export_progress_format(self):
        prefix = (
            f"Export : Étape "
            f"{self.export_step}/"
            f"{self.export_total_steps} — "
            f"{self.export_stage_label}"
        )

        if self.export_stage in {
            "video",
            "audio"
        } and not getattr(self, "export_audio_parallel", False):
            text = f"{prefix} — %p %"
        else:
            text = f"{prefix}…"

        self.export_progress_bar.setFormat(text)

    def update_export_elapsed(self):
        if self.export_status != "running":
            return

        if self.export_step:
            message = (
                f"Export : Étape "
                f"{self.export_step}/"
                f"{self.export_total_steps} — "
                f"{self.export_stage_label}"
            )

            if self.export_stage not in {
                "video",
                "audio"
            }:
                message = (
                    f"{message} — "
                    "progression non mesurable"
                )

        else:
            message = "Export : préparation"

        self.statusBar().showMessage(
            (
                f"{message} — "
                f"{self.format_elapsed_time()}"
            )
        )

    def format_elapsed_time(self):
        elapsed_seconds = (
            self.export_elapsed_clock.elapsed()
            // 1_000
        )

        hours, remainder = divmod(
            elapsed_seconds,
            3_600
        )
        minutes, seconds = divmod(
            remainder,
            60
        )

        return (
            f"{hours:02d}:"
            f"{minutes:02d}:"
            f"{seconds:02d}"
        )

    def export_succeeded(self, output_path):
        title = "Export terminé"
        message = (
            "Le fichier a été créé :\n"
            f"{output_path}"
        )

        if self.export_warnings:
            title = "Export terminé avec avertissements"
            message += (
                "\n\nDes avertissements ont été signalés.\n"
                "Consulte leur détail en survolant "
                "la zone d’avertissement de la barre d’état."
            )

        QtWidgets.QMessageBox.information(
            self,
            title,
            message
        )

    def export_failed(self, message):
        self.last_export_error = message

        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                prefix="video_encoder_export_error_",
                suffix=".log",
                delete=False
            ) as error_log:
                error_log.write(message)
                log_path = error_log.name

            log_information = (
                "Le diagnostic complet a été conservé dans :\n"
                f"{log_path}"
            )
        except OSError as error:
            log_information = (
                "Le journal n’a pas pu être enregistré :\n"
                f"{error}\n\n"
                "Le diagnostic reste disponible en mémoire "
                "jusqu’à la fermeture de l’application."
            )

        details = message[-6_000:]

        if len(message) > 6_000:
            details = (
                "[Extrait : fin du diagnostic uniquement]\n\n"
                + details
            )

        dialog = QtWidgets.QMessageBox(self)
        dialog.setWindowTitle(
            "Échec de l’export"
        )
        dialog.setIcon(
            QtWidgets.QMessageBox.Icon.Critical
        )
        dialog.setTextFormat(
            QtCore.Qt.TextFormat.PlainText
        )
        dialog.setText(
            "L’export n’a pas abouti."
        )
        dialog.setInformativeText(
            "Le workspace est conservé pour le diagnostic.\n\n"
            + log_information
        )
        dialog.setDetailedText(details)
        dialog.setStandardButtons(
            QtWidgets.QMessageBox.StandardButton.Ok
        )
        dialog.setWindowModality(
            QtCore.Qt.WindowModality.NonModal
        )
        dialog.setAttribute(
            QtCore.Qt.WidgetAttribute.WA_DeleteOnClose,
            True
        )

        self.export_error_dialog = dialog
        dialog.show()
        dialog.raise_()

    def keyPressEvent(self, event):
        if event.isAutoRepeat():
            event.accept()
            return

        editing_keys = {
            QtCore.Qt.Key.Key_I,
            QtCore.Qt.Key.Key_O,
            QtCore.Qt.Key.Key_Return,
            QtCore.Qt.Key.Key_Enter
        }

        if (
            self.trim_project_exporter.is_running
            and event.key() in editing_keys
        ):
            event.accept()
            return

        actions = {
            QtCore.Qt.Key.Key_I: self.set_in_marker,
            QtCore.Qt.Key.Key_O: self.set_out_marker,
            QtCore.Qt.Key.Key_Return: self.add_current_segment,
            QtCore.Qt.Key.Key_Enter: self.add_current_segment,
            QtCore.Qt.Key.Key_J: self.accelerate_backward,
            QtCore.Qt.Key.Key_K: self.pause_transport,
            QtCore.Qt.Key.Key_L: self.accelerate_forward,
            QtCore.Qt.Key.Key_Left: self.show_previous_frame,
            QtCore.Qt.Key.Key_Right: self.show_next_frame,
        }

        action = actions.get(event.key())

        if action is None:
            super().keyPressEvent(event)
            return

        action()
        event.accept()

    def wheelEvent(self, event):
        angle = event.angleDelta()

        horizontal_steps = (
            self.accumulated_wheel_steps(
                "horizontal",
                angle.x()
            )
        )
        vertical_steps = (
            self.accumulated_wheel_steps(
                "vertical",
                angle.y()
            )
        )

        shift_pressed = bool(
            event.modifiers()
            & QtCore.Qt.KeyboardModifier.ShiftModifier
        )

        if horizontal_steps:
            self.schedule_wheel_move(
                -horizontal_steps
            )
            event.accept()
            return

        if not vertical_steps:
            event.ignore()
            return

        if shift_pressed:
            frame_count = -vertical_steps
        else:
            frame_count = (
                -vertical_steps
                * self.coarse_wheel_step(
                    event.timestamp()
                )
            )

        self.schedule_wheel_move(frame_count)
        event.accept()

    def shutdown(self):
        if hasattr(self, "active_source_tracks"):
            self.active_source_tracks.stop_inspection()
        self.scrub_timer.stop()
        self.wheel_timer.stop()
        self.transport_timer.stop()
        self.export_elapsed_timer.stop()

        if self.shuttle_reader is not None:
            self.shuttle_reader.close()
            self.shuttle_reader = None

        self.stop_audio_playback(
            synchronize=False
        )

        if self.audio_player is not None:
            self.audio_player.close()
            self.audio_player = None

        if self.frame_source is not None:
            self.frame_source.close()
            self.frame_source = None

    def cancel_audio_preflight(self, quitting=False):
        if self.audio_preflight_cancel_prompt_active:
            return False

        if not self.audio_preflight_runner.is_running:
            return True

        if quitting:
            question = (
                "Un contrôle audio est en cours.\n"
                "Veux-tu l’interrompre et quitter ?"
            )
        else:
            question = (
                "Un contrôle audio est en cours.\n"
                "Veux-tu réellement l’interrompre ?"
            )

        self.audio_preflight_cancel_prompt_active = True
        self.deferred_audio_preflight_result = None

        try:
            answer = QtWidgets.QMessageBox.question(
                self,
                "Interrompre le contrôle audio ?",
                question,
                (
                    QtWidgets.QMessageBox.StandardButton.Yes
                    | QtWidgets.QMessageBox.StandardButton.No
                ),
                QtWidgets.QMessageBox.StandardButton.No
            )
        finally:
            self.audio_preflight_cancel_prompt_active = False

        deferred_result = self.deferred_audio_preflight_result
        self.deferred_audio_preflight_result = None

        if answer == QtWidgets.QMessageBox.StandardButton.Yes:
            self.pending_export = None
            self.pending_export_mode = None

            if self.audio_preflight_runner.is_running:
                return self.audio_preflight_runner.cancel()

            self.export_status_changed("cancelled")
            return True

        if deferred_result is not None:
            status, payload = deferred_result

            if status == "succeeded":
                self.audio_preflight_succeeded(payload)
            else:
                self.audio_preflight_failed(payload)

        return False

    def cancel_export(self, quitting=False):
        if self.audio_preflight_runner.is_running:
            return self.cancel_audio_preflight(quitting=quitting)
        if not self.trim_project_exporter.is_running:
            return True

        if quitting:
            question = (
                "Un export est toujours en cours.\n"
                "Veux-tu l’interrompre et quitter ?"
            )
        else:
            question = (
                "Un export est toujours en cours.\n"
                "Veux-tu réellement l’interrompre ?"
            )

        answer = QtWidgets.QMessageBox.question(
            self,
            "Interrompre l’export ?",
            question,
            (
                QtWidgets.QMessageBox.StandardButton.Yes
                | QtWidgets.QMessageBox.StandardButton.No
            ),
            QtWidgets.QMessageBox.StandardButton.No
        )

        if (
            answer
            != QtWidgets.QMessageBox.StandardButton.Yes
        ):
            return False

        self.statusBar().showMessage(
            "Annulation de l’export…"
        )

        if self.trim_project_exporter.cancel():
            return True

        QtWidgets.QMessageBox.critical(
            self,
            "Annulation impossible",
            (
                "Le processus d’export n’a pas "
                "pu être arrêté."
            )
        )
        return False

    def confirm_unsaved_changes(self):
        if not self.project_modified:
            return True

        answer = QtWidgets.QMessageBox.question(
            self,
            "Modifications non enregistrées",
            (
                "Le projet de découpage a été modifié.\n\n"
                "Veux-tu enregistrer les modifications "
                "avant de continuer ?"
            ),
            (
                QtWidgets.QMessageBox.StandardButton.Save
                | QtWidgets.QMessageBox.StandardButton.Discard
                | QtWidgets.QMessageBox.StandardButton.Cancel
            ),
            QtWidgets.QMessageBox.StandardButton.Save
        )

        if (
            answer
            == QtWidgets.QMessageBox.StandardButton.Save
        ):
            return self.save_project() is not None

        return (
            answer
            == QtWidgets.QMessageBox.StandardButton.Discard
        )

    def closeEvent(self, event):
        queue_runner = getattr(
            self,
            "trim_export_queue_runner",
            None,
        )

        if (
            queue_runner is not None
            and queue_runner.is_running
            and not getattr(self, "queue_owned_by_home", False)
        ):
            event.ignore()

            QtWidgets.QMessageBox.information(
                self,
                "File en cours",
                (
                    "La file des montages est en cours "
                    "d’exécution.\n"
                    "Attends sa fin avant de fermer "
                    "video_encoder."
                ),
            )
            return

        if self.audio_preflight_runner.is_running:
            event.ignore()

            if self.close_after_preflight:
                return

            if not self.cancel_audio_preflight(quitting=True):
                return

            self.close_after_preflight = True

            if not self.audio_preflight_runner.is_running:
                QtCore.QTimer.singleShot(0, self.close)

            return

        if self.pending_export is not None:
            event.ignore()
            return

        if not self.cancel_export(quitting=True):
            self.close_after_preflight = False
            event.ignore()
            return

        if not self.confirm_unsaved_changes():
            event.ignore()
            return

        self.shutdown()
        super().closeEvent(event)

    def set_project_modified(
        self,
        modified=True
    ):
        self.project_modified = modified
        self.update_window_title()

    def update_window_title(self):
        title = (
            f"video_encoder — Source active : "
            f"{self.source_path.name}"
        )

        if self.project_path is not None:
            title += (
                f" — Découpage : "
                f"{self.project_path.name}"
            )

        if self.project_modified:
            title += " *"
        self.setWindowTitle(title)

def select_media_path():
    selected_path, _selected_filter = (
        QtWidgets.QFileDialog.getOpenFileName(
            None,
            "Nouveau montage",
            str(DEFAULT_SOURCE_DIRECTORY),
            (
                "Fichiers vidéo "
                "(*.m2t *.mts *.ts *.mkv *.mp4);;"
                "Tous les fichiers (*)"
            ),
        )
    )

    if not selected_path:
        return None

    return (
        Path(selected_path)
        .expanduser()
        .resolve()
    )

def select_quarantine_source_path():
    return select_quarantine_sources()

def select_project_path():
    selected_path, _selected_filter = (
        QtWidgets.QFileDialog.getOpenFileName(
            None,
            "Ouvrir un projet de découpage",
            str(DEFAULT_VIDEO_DIRECTORY),
            (
                "Projets de montage (*.json);;"
                "Tous les fichiers (*)"
            ),
        )
    )

    if not selected_path:
        return None

    return (
        Path(selected_path)
        .expanduser()
        .resolve()
    )

def select_source_path(arguments):
    if arguments:
        return (
            Path(arguments[0])
            .expanduser()
            .resolve()
        )

    source_path, _selected_filter = (
        QtWidgets.QFileDialog.getOpenFileName(
            None,
            "Ouvrir un enregistrement ou un projet",
            "",
            (
                "Enregistrements et projets "
                "(*.m2t *.mts *.ts *.mkv *.mp4 *.json);;"
                "Projets de montage (*.json);;"
                "Fichiers vidéo "
                "(*.m2t *.mts *.ts *.mkv *.mp4);;"
                "Tous les fichiers (*)"
            )
        )
    )

    if not source_path:
        return None

    return (
        Path(source_path)
        .expanduser()
        .resolve()
    )

def load_startup_selection(
    selected_path,
    reader=None
):
    selected_path = Path(selected_path)

    if selected_path.suffix.lower() != ".json":
        return selected_path, None, None

    reader = reader or TrimProjectFileReader()
    trim_session = reader.load(selected_path)
    sources = trim_session.sources

    if not sources:
        raise ValueError("Le projet ne contient aucune source")
    first_id = (trim_session.segments[0].source_id if len(sources) > 1 and trim_session.segments
                else sources[0].identifier)
    first_source = next((source for source in sources if source.identifier == first_id), sources[0])

    source_path = (
        first_source
        .path
        .expanduser()
        .resolve()
    )

    return (
        source_path,
        trim_session,
        selected_path
    )

def create_editor_window(
    selected_path,
    editor_class=MltFrameMonitor,
):
    selected_path = Path(selected_path)

    if not selected_path.is_file():
        QtWidgets.QMessageBox.critical(
            None,
            "Fichier introuvable",
            f"Fichier introuvable : {selected_path}",
        )
        return None

    try:
        (
            source_path,
            trim_session,
            project_path,
        ) = load_startup_selection(
            selected_path
        )
    except (
        KeyError,
        OSError,
        TypeError,
        ValueError,
    ) as error:
        QtWidgets.QMessageBox.critical(
            None,
            "Projet incompatible",
            str(error),
        )
        return None

    if not source_path.is_file():
        QtWidgets.QMessageBox.critical(
            None,
            "Source introuvable",
            (
                "La source vidéo du projet "
                "est introuvable :\n"
                f"{source_path}"
            ),
        )
        return None

    try:
        window = editor_class(source_path, trim_session=trim_session, project_path=project_path)
    except (OSError, ValueError, RuntimeError) as error:
        QtWidgets.QMessageBox.critical(None, "Montage non ouvert", str(error))
        return None

    window.setAttribute(
        QtCore.Qt.WidgetAttribute.WA_DeleteOnClose,
        True,
    )

    if (
        trim_session is not None
        and trim_session.segments
    ):
        initial_frame = (
            trim_session.segments[0].start_frame
        )
    else:
        initial_frame = INITIAL_FRAME

    QtCore.QTimer.singleShot(
        0,
        lambda: window.show_frame(
            initial_frame
        ),
    )

    place_initial_window(window, full_height=True)
    return window

def main():
    if len(sys.argv) > 2:
        print(
            (
                f"Usage: {Path(sys.argv[0]).name} "
                "[media-or-project | vidb-encoder://prepare?…]"
            ),
            file=sys.stderr,
        )
        return 2

    QtCore.QCoreApplication.setAttribute(QtCore.Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QtWidgets.QApplication(sys.argv)
    from .desktop_inbox import start_inbox

    launch_url = sys.argv[1] if len(sys.argv) == 2 and sys.argv[1].startswith("vidb-encoder:") else None
    try:
        desktop_inbox = start_inbox(app, launch_url)
        if desktop_inbox is None:
            return 0
    except (OSError, ValueError) as error:
        QtWidgets.QMessageBox.warning(None, "video_encoder", str(error))
        return 2
    start_window = StartWindow()

    queue_client = TrimExportQueueClient()
    queue_runner = TrimExportQueueRunner()

    def confirm_quarantine(source_path):
        return confirm_quarantine_sources(start_window, source_path)

    def report_source_batch(moved, failed):
        report_quarantine_batch(start_window, moved, failed)

    def report_quarantine_success(source_path):
        QtWidgets.QMessageBox.information(
            start_window,
            "Source mise en quarantaine",
            (
                "La source a été déplacée vers "
                "le dossier de quarantaine.\n\n"
                "Source traitée :\n"
                f"{source_path}"
            ),
        )

    def report_quarantine_failure(message):
        QtWidgets.QMessageBox.warning(
            start_window,
            "Mise en quarantaine impossible",
            message,
        )

    quarantine_controller = (
        SourceQuarantineController(
            client=SourceQuarantineClient(),
            select_source=(
                select_quarantine_source_path
            ),
            confirm=confirm_quarantine,
            report_batch=report_source_batch,
            report_success=(
                report_quarantine_success
            ),
            report_failure=(
                report_quarantine_failure
            ),
        )
    )

    queue_controller = TrimExportQueueController(
        client=queue_client,
        runner=queue_runner,
        dialog_class=TrimExportQueueDialog,
        parent=start_window,
    )

    queue_controller.attach(start_window)
    queue_controller.refresh(start_window)
    from .dvd_import_dialog import DvdImportDialog, reopen_dvd_project

    def prepare_dvd():
        dialog = DvdImportDialog(start_window, queue_client)
        dialog.exec()
        dialog.deleteLater()
        queue_controller.refresh(start_window)

    def change_copy_version(source=None, context=None, ticket=None, parent=None):
        from .copy_version_dialog import prepare_copy_version
        result = prepare_copy_version(parent or start_window, queue_client, source=source,
                                      context=context, ticket=ticket)
        queue_controller.refresh(start_window)
        return result

    def change_version(source=None, context=None, ticket=None):
        if source is None:
            selected, _ = QtWidgets.QFileDialog.getOpenFileName(
                start_window, "Changer de version — projet ou copie", "/videos", "Projet ou copie (*.json *.mkv)")
            if not selected:
                return False
            source = selected
        if Path(source).suffix.lower() == ".json":
            try:
                document = json.loads(Path(source).read_text(encoding="utf-8"))
                if document.get("format") == "video_encoder.copy_version":
                    source = document["sources"][0]["path"]
                elif document.get("format") == "video_encoder.dvd_project":
                    raise ValueError("Pour ce projet DVD, reprends la sélection des pistes dans Préparer un DVD.")
                else:
                    previous = editor_controller.editor_window
                    editor_controller.open(Path(source))
                    editor = editor_controller.editor_window
                    if editor is not None and editor is not previous:
                        editor.reencode_project()
                    return True
            except (OSError, ValueError, KeyError, TypeError) as error:
                QtWidgets.QMessageBox.warning(start_window, "Changement de version non préparé", str(error))
                return False
        return change_copy_version(source=source, context=context, ticket=ticket)

    start_window.version_requested.connect(change_version)
    start_window.dvd_requested.connect(prepare_dvd)
    start_window.relocate_requested.connect(queue_controller.relocate_project)
    from .project_removal_dialog import remove_project

    start_window.delete_project_requested.connect(lambda: remove_project(start_window, queue_client))
    from .project_trash_dialog import ProjectTrashDialog

    def show_project_trash():
        dialog = ProjectTrashDialog(start_window, queue_client)
        dialog.exec()
        dialog.deleteLater()

    start_window.project_trash_requested.connect(show_project_trash)

    source_completion = SourceCompletionController(start_window, queue_client, SourceQuarantineClient())
    source_completion.install_menu_bar(start_window.menu_bar)
    if not launch_url:
        QtCore.QTimer.singleShot(0, source_completion.start)

    mlt_factory = mlt.Factory()
    mlt_initialized = False

    def build_editor(selected_path):
        nonlocal mlt_initialized

        if Path(selected_path).suffix.lower() == ".json":
            try:
                document = json.loads(Path(selected_path).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                document = {}
            if document.get("format") == "video_encoder.copy_version":
                change_version(source=selected_path)
                return None
            if document.get("format") == "video_encoder.dvd_project":
                reopen_dvd_project(start_window, selected_path, queue_client)
                queue_controller.refresh(start_window)
                start_window.show()
                return None

        if not mlt_initialized:
            mlt_factory.init()
            mlt_initialized = True

        window = create_editor_window(selected_path)
        if window is not None:
            window.trim_export_queue_client = queue_client
            window.trim_export_queue_runner = queue_runner
            window.trim_export_queue_controller = queue_controller
            window.queue_owned_by_home = True
            window.new_montage_action.triggered.disconnect()
            window.new_montage_action.triggered.connect(application_controller.new_project)
            source_completion.install_menu_bar(window.editor_menu_bar)
            window.sources_menu.addAction(start_window.dvd_action)
            copy_version_action = window.version_menu.addAction("Depuis une copie encodée — VOST…")
            copy_version_action.triggered.connect(lambda checked=False, owner=window: change_copy_version(parent=owner))
            window.projects_menu.addAction(start_window.delete_project_action)
            window.projects_menu.addAction(start_window.project_trash_action)
            window.trim_project_exporter.succeeded.connect(
                lambda output, editor=window: source_completion.record_export(editor.project_path, output))
        return window

    editor_controller = EditorWindowController(
        start_window=start_window,
        editor_factory=build_editor,
    )

    application_controller = ApplicationController(
        start_window=start_window,
        select_source=select_media_path,
        select_project=select_project_path,
        open_editor=editor_controller.open,
        queue_controller=queue_controller,
            quarantine_controller=(
            quarantine_controller
        ),
    )

    from .desktop_launch import dispatch_from_vidb

    def select_launch_source(title):
        selected, _ = QtWidgets.QFileDialog.getOpenFileName(
            start_window, f"Source pour {title}", str(DEFAULT_SOURCE_DIRECTORY),
            "Vidéos (*.m2t *.ts *.mkv *.mp4 *.m4v *.avi *.mpeg *.mpg);;Tous les fichiers (*)")
        return selected or None

    def receive_launch(url):
        dispatch_from_vidb(
            url, link=VidbProjectLink(), editor_controller=editor_controller, select_source=select_launch_source,
            actions={"new_montage": application_controller.new_project,
                     "open_project": application_controller.open_project,
                     "encode_dvd": prepare_dvd, "show_queue": application_controller.show_queue,
                     "change_version": change_version},
            report=lambda message: QtWidgets.QMessageBox.warning(start_window, "Montage vidb non préparé", message))

    desktop_inbox.set_handler(receive_launch)

    try:
        if launch_url:
            application_controller.show()
            desktop_inbox.submit(launch_url)
        elif len(sys.argv) == 2:
            selected_path = select_source_path(
                sys.argv[1:]
            )
            editor_controller.open(
                selected_path
            )

            if (
                editor_controller.editor_window
                is None
                and not start_window.isVisible()
            ):
                return 2
        else:
            application_controller.show()

        return app.exec()
    finally:
        desktop_inbox.close()
        editor_window = (
            editor_controller.editor_window
        )

        if editor_window is not None:
            editor_window.shutdown()

        if mlt_initialized:
            mlt_factory.close()

if __name__ == "__main__":
    sys.exit(main())
