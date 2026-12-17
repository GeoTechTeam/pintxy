import re

from qgis.PyQt.QtWidgets import (
    QAction, QDialog, QVBoxLayout, QFormLayout,
    QLineEdit, QLabel, QDialogButtonBox, QMessageBox, QComboBox
)
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtCore import QVariant
from qgis.core import (
    QgsProject, QgsPointXY, QgsGeometry, QgsFeature, QgsField,
    QgsCoordinateTransform, QgsCoordinateReferenceSystem,
    QgsVectorLayer, Qgis
)
from qgis.gui import QgsProjectionSelectionWidget

FORMAT_PROJECTED = 0   # X, Y в проекционных координатах (СК проекта)
FORMAT_DD = 1          # десятичные градусы
FORMAT_DMS = 2         # градусы, минуты, секунды


def parse_number(text):
    try:
        return float(text.strip().replace(",", "."))
    except (ValueError, AttributeError):
        return None


def parse_dms(text):
    """Понимает 55°45'12.3", 55 45 12.3, 55°45,5', N55°45'12.3" и т. п.
    Возвращает десятичные градусы или None."""
    t = text.strip().upper().replace(",", ".")
    if not t:
        return None

    sign = 1.0
    hemi = None
    m = re.match(r"^([NSEWСЮВЗ])(.*)$", t)
    if m:
        hemi, t = m.group(1), m.group(2)
    else:
        m = re.match(r"^(.*?)([NSEWСЮВЗ])$", t)
        if m:
            hemi, t = m.group(2), m.group(1)

    if hemi in ("S", "Ю", "W", "З"):
        sign = -1.0

    if t.strip().startswith("-"):
        sign = -1.0

    nums = re.findall(r"\d+(?:\.\d+)?", t)
    if not nums or len(nums) > 3:
        return None

    d = float(nums[0])
    mn = float(nums[1]) if len(nums) > 1 else 0.0
    s = float(nums[2]) if len(nums) > 2 else 0.0
    if mn >= 60 or s >= 60:
        return None
    return sign * (d + mn / 60.0 + s / 3600.0)


class PointDialog(QDialog):
    def __init__(self, project_crs, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Добавить точку по координатам")

        self.format_combo = QComboBox()
        self.format_combo.addItem("Проекционные координаты (СК проекта)", FORMAT_PROJECTED)
        self.format_combo.addItem("Десятичные градусы (DD.dddddd)", FORMAT_DD)
        self.format_combo.addItem("Градусы минуты секунды (DD MM SS.ss)", FORMAT_DMS)

        self.x_edit = QLineEdit()
        self.x_edit.setPlaceholderText("X или долгота")
        self.y_edit = QLineEdit()
        self.y_edit.setPlaceholderText("Y или широта")

        # выбор исходной СК для угловых координат
        self.src_crs_widget = QgsProjectionSelectionWidget(self)
        self.src_crs_widget.setCrs(QgsCoordinateReferenceSystem("EPSG:4326"))

        form = QFormLayout()
        form.addRow("Формат:", self.format_combo)
        form.addRow("X / Долгота:", self.x_edit)
        form.addRow("Y / Широта:", self.y_edit)
        form.addRow("Исходная СК:", self.src_crs_widget)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel
        )
        self.buttons.button(QDialogButtonBox.Ok).setText("Добавить")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.buttons.button(QDialogButtonBox.Ok).setDefault(True)

        self.info = QLabel("СК проекта: —")
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.info)
        lay.addWidget(self.buttons)

        # Enter в поле X — переход к Y, Enter в поле Y — добавление точки
        self.x_edit.returnPressed.connect(self.y_edit.setFocus)
        self.y_edit.returnPressed.connect(self.accept)

        self.format_combo.currentIndexChanged.connect(self.on_format_changed)
        self.on_format_changed()
        self.x_edit.setFocus()

    def on_format_changed(self):
        fmt = self.format_combo.currentData()
        if fmt == FORMAT_PROJECTED:
            self.x_edit.setPlaceholderText("X (СК проекта)")
            self.y_edit.setPlaceholderText("Y (СК проекта)")
            self.src_crs_widget.setVisible(False)
        else:
            self.x_edit.setPlaceholderText("Долгота, например 73 25 18.5")
            self.y_edit.setPlaceholderText("Широта, например 61 15 40")
            self.src_crs_widget.setVisible(True)

    def source_crs(self):
        return self.src_crs_widget.crs()


class AddPointPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.action = None
        self.layer_name = "Точки по координатам"

    def initGui(self):
        icon = QIcon()
        self.action = QAction(icon, "Точка по координатам", self.iface.mainWindow())
        self.action.triggered.connect(self.run)
        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToMenu("&Вектор", self.action)

    def unload(self):
        self.iface.removeToolBarIcon(self.action)
        self.iface.removePluginMenu("&Вектор", self.action)

    def run(self):
        project_crs = self.iface.mapCanvas().mapSettings().destinationCrs()
        dlg = PointDialog(project_crs, self.iface.mainWindow())
        dlg.info.setText("СК проекта: " + project_crs.authid())

        while True:
            if not dlg.exec_():
                return
            if self.add_point(
                dlg.format_combo.currentData(),
                dlg.x_edit.text(),
                dlg.y_edit.text(),
                dlg.source_crs(),
                project_crs,
            ):
                dlg.x_edit.selectAll()
                dlg.x_edit.setFocus()
            else:
                continue

    def parse_input(self, fmt, x_text, y_text):
        if fmt == FORMAT_DMS:
            x = parse_dms(x_text)
            y = parse_dms(y_text)
        else:
            x = parse_number(x_text)
            y = parse_number(y_text)
        if x is None or y is None:
            QMessageBox.warning(
                None, "Ошибка",
                "Не удалось разобрать координаты.\n"
                "Для градусов-минут-секунд годится, например: 61 15 40 или 61 15 40."
            )
            return None
        if fmt == FORMAT_DMS and not (-180.0 <= x <= 180.0 and -90.0 <= y <= 90.0):
            QMessageBox.warning(
                None, "Ошибка",
                "Долгота должна быть от -180 до 180, широта — от -90 до 90."
            )
            return None
        return x, y

    def add_point(self, fmt, x_text, y_text, src_crs, project_crs):
        parsed = self.parse_input(fmt, x_text, y_text)
        if parsed is None:
            return False
        x, y = parsed

        point = QgsPointXY(x, y)

        # из исходной СК в СК проекта
        if fmt in (FORMAT_DD, FORMAT_DMS) and src_crs != project_crs:
            try:
                tr = QgsCoordinateTransform(
                    src_crs, project_crs, QgsProject.instance()
                )
                point = tr.transform(point)
            except Exception:
                QMessageBox.warning(
                    None, "Ошибка",
                    "Не удалось пересчитать координаты из " + src_crs.authid()
                    + " в " + project_crs.authid() + "."
                )
                return False

        layer = self.get_target_layer(project_crs)
        if layer is None:
            return False

        # из СК проекта в СК слоя, если они различаются
        if layer.crs() != project_crs:
            try:
                tr = QgsCoordinateTransform(
                    project_crs, layer.crs(), QgsProject.instance()
                )
                point = tr.transform(point)
            except Exception:
                QMessageBox.warning(
                    None, "Ошибка",
                    "Не удалось перепроецировать координаты в СК слоя."
                )
                return False

        # включаем редактирование, если слой ещё не в нём
        started_editing = False
        if not layer.isEditable():
            if not layer.startEditing():
                QMessageBox.warning(
                    None, "Ошибка", "Не удалось включить редактирование слоя."
                )
                return False
            started_editing = True

        feature = QgsFeature(layer.fields())
        feature.setGeometry(QgsGeometry.fromPointXY(point))

        ok = self.iface.openFeatureForm(layer, feature, True)
        if not ok:
            if started_editing:
                layer.rollBack()
            return False

        if not layer.addFeature(feature):
            if started_editing:
                layer.rollBack()
            QMessageBox.warning(
                None, "Ошибка", "Не удалось добавить объект в слой."
            )
            return False

        if started_editing:
            layer.commitChanges()

        layer.triggerRepaint()
        self.iface.messageBar().pushMessage(
            "Точка добавлена",
            "X: {:.6f}, Y: {:.6f}".format(point.x(), point.y()),
            level=Qgis.Info,
            duration=2,
        )
        return True

    def get_target_layer(self, project_crs):
        layer = self.iface.activeLayer()
        if isinstance(layer, QgsVectorLayer) \
                and layer.geometryType() == Qgis.GeometryType.Point:
            return layer

        for lyr in QgsProject.instance().mapLayers().values():
            if isinstance(lyr, QgsVectorLayer) and lyr.name() == self.layer_name:
                return lyr

        layer = QgsVectorLayer(
            "Point?crs=" + project_crs.authid(), self.layer_name, "memory"
        )
        layer.dataProvider().addAttributes(
            [QgsField("X", QVariant.Double), QgsField("Y", QVariant.Double)]
        )
        layer.updateFields()
        if not layer.isValid():
            QMessageBox.warning(None, "Ошибка", "Не удалось создать точечный слой.")
            return None
        QgsProject.instance().addMapLayer(layer)
        return layer