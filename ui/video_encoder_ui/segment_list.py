from PySide6 import QtCore, QtGui, QtWidgets


class SegmentListWidget(QtWidgets.QTableWidget):
    segment_selected = QtCore.Signal(int)
    delete_requested = QtCore.Signal(int)
    delete_source_requested = QtCore.Signal()
    move_requested = QtCore.Signal(int, int)

    SEGMENT_MIME = "application/x-video-encoder-segment-row"

    HEADERS = (
        "Segment",
        "Source",
        "IN",
        "OUT",
        "Durée",
        ""
    )

    def __init__(self):
        super().__init__(0, len(self.HEADERS))

        self.setHorizontalHeaderLabels(
            self.HEADERS
        )
        self.verticalHeader().setVisible(False)

        self.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.setAlternatingRowColors(True)
        self.setMaximumHeight(150)

        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QtWidgets.QAbstractItemView.DragDropMode.InternalMove)

        header = self.horizontalHeader()

        header.setSectionResizeMode(
            QtWidgets.QHeaderView.ResizeMode.ResizeToContents
        )
        header.setSectionResizeMode(
            1,
            QtWidgets.QHeaderView.ResizeMode.Stretch
        )
        header.setSectionResizeMode(
            5,
            QtWidgets.QHeaderView.ResizeMode.Fixed
        )
        self.setColumnWidth(5, 36)

        self.source_delete_button = QtWidgets.QToolButton(header.viewport())
        icon = self.style().standardIcon(QtWidgets.QStyle.StandardPixmap.SP_TrashIcon)
        pixmap = icon.pixmap(QtCore.QSize(16, 16))
        painter = QtGui.QPainter(pixmap)
        painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(pixmap.rect(), QtGui.QColor("#A51C40"))
        painter.end()
        icon.addPixmap(pixmap, QtGui.QIcon.Mode.Normal)
        self.source_delete_button.setIcon(icon)
        self.source_delete_button.setIconSize(QtCore.QSize(16, 16))
        self.source_delete_button.setAutoRaise(True)
        self.source_delete_button.setAccessibleName("Supprimer tous les segments de la source active")
        self.source_delete_button.setEnabled(False)
        self.source_delete_button.clicked.connect(lambda _checked=False: self.delete_source_requested.emit())
        header.geometriesChanged.connect(self.position_source_delete_button)
        self.horizontalScrollBar().valueChanged.connect(self.position_source_delete_button)

        self.cellClicked.connect(
            self.emit_selected_segment
        )

    def position_source_delete_button(self):
        header = self.horizontalHeader()
        width = 28
        height = min(24, header.height())
        x = header.sectionViewportPosition(5) + (header.sectionSize(5) - width) // 2
        y = (header.height() - height) // 2
        self.source_delete_button.setGeometry(x, y, width, height)

    def set_source_delete_state(self, source_name, enabled):
        self.source_delete_button.setEnabled(enabled)
        self.source_delete_button.setToolTip(f"Supprimer tous les segments de {source_name}")
        self.position_source_delete_button()

    def startDrag(self, _supported_actions):
        row = self.currentRow()
        if row < 0 or self.rowCount() < 2:
            return
        drag = QtGui.QDrag(self)
        mime = QtCore.QMimeData()
        mime.setData(self.SEGMENT_MIME, str(row).encode("ascii"))
        drag.setMimeData(mime)
        drag.exec(QtCore.Qt.DropAction.MoveAction)

    def dragEnterEvent(self, event):
        self.dragMoveEvent(event)

    def dragMoveEvent(self, event):
        if event.source() is self and event.mimeData().hasFormat(self.SEGMENT_MIME):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        if event.source() is not self or not event.mimeData().hasFormat(self.SEGMENT_MIME):
            event.ignore()
            return
        source = int(bytes(event.mimeData().data(self.SEGMENT_MIME)))
        point = event.position().toPoint()
        row = self.rowAt(point.y())
        boundary = self.rowCount()
        if row >= 0:
            midpoint = self.rowViewportPosition(row) + self.rowHeight(row) / 2
            boundary = row + int(point.y() >= midpoint)
        target = boundary - int(source < boundary)
        if target != source:
            self.move_requested.emit(source, target)
        event.acceptProposedAction()

    def set_rows(
        self,
        rows,
        source_colors=None
    ):
        source_colors = source_colors or {}

        self.blockSignals(True)

        try:
            self.clearContents()
            self.setRowCount(len(rows))

            for row_index, values in enumerate(rows):
                for column_index, value in enumerate(values):
                    item = QtWidgets.QTableWidgetItem(
                        str(value)
                    )

                    if column_index == 0:
                        item.setToolTip("Glisser le segment pour changer son ordre dans le montage")

                    if column_index == 1:
                        color = source_colors.get(value)

                        if color:
                            item.setForeground(
                                QtGui.QColor(color)
                            )
                            font = item.font()
                            font.setBold(True)
                            item.setFont(font)

                    self.setItem(
                        row_index,
                        column_index,
                        item
                    )

                delete_button = QtWidgets.QToolButton()
                delete_button.setIcon(
                    self.style().standardIcon(
                        QtWidgets.QStyle.StandardPixmap.SP_TrashIcon
                    )
                )
                delete_button.setToolTip(
                    f"Supprimer le segment {row_index + 1}"
                )
                delete_button.setAccessibleName(
                    f"Supprimer le segment {row_index + 1}"
                )
                delete_button.setAutoRaise(True)
                delete_button.clicked.connect(
                    lambda _checked=False, index=row_index: (
                        self.delete_requested.emit(index)
                    )
                )

                delete_button.setIconSize(QtCore.QSize(16, 16))
                delete_button.setFixedSize(28, 24)
                cell = QtWidgets.QWidget()
                layout = QtWidgets.QHBoxLayout(cell)
                layout.setContentsMargins(0, 0, 0, 0)
                layout.addWidget(delete_button, alignment=QtCore.Qt.AlignmentFlag.AlignCenter)
                self.setCellWidget(row_index, 5, cell)
        finally:
            self.blockSignals(False)

    def emit_selected_segment(
        self,
        row,
        _column
    ):
        self.segment_selected.emit(row)

    def wheelEvent(self, event):
        super().wheelEvent(event)
        event.accept()

    def keyPressEvent(self, event):
        if (
            event.key()
            == QtCore.Qt.Key.Key_Delete
        ):
            row = self.currentRow()

            if row >= 0:
                self.delete_requested.emit(row)
                event.accept()
                return

        super().keyPressEvent(event)
