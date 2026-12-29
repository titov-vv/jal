# Here reference goes from PYSIDE_DESIGNER_PLUGINS directory
from jal.widgets.custom.amount_edit import AmountEdit

from designer_plugins.plugin_icon import jal_widget_icon
from PySide6.QtDesigner import (QDesignerCustomWidgetInterface)


DOM_XML = """
<ui language='c++'>
    <widget class='AmountEdit' name='amountEdit'>
    </widget>
</ui>
"""


class AmountEditPlugin(QDesignerCustomWidgetInterface):
    def __init__(self):
        super().__init__()
        self._initialized = False

    def createWidget(self, parent):
        t = AmountEdit(parent)
        return t

    def domXml(self):
        return DOM_XML

    def group(self):
        return 'JAL widgets'

    def icon(self):
        return jal_widget_icon()

    def includeFile(self):
        return 'jal/widgets/custom/amount_edit.h'

    def initialize(self, form_editor):
        if self._initialized:
            return
        self._initialized = True

    def isContainer(self):
        return False

    def isInitialized(self):
        return self._initialized

    def name(self):
        return 'AmountEdit'

    def toolTip(self):
        return 'Field for an amount: a long number is shown from its first digit'

    def whatsThis(self):
        return self.toolTip()
