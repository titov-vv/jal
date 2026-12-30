import logging
from PySide6.QtCore import Qt, QRectF, QSize
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QApplication
from jal.constants import IconOwner
from jal.db.cache import DbCache
from jal.db.icon import JalIcons
from jal.widgets.icons import JalIcon
from jal.widgets.theme import Theme


# WCAG contrast ratio of two opaque colours, 1.0 (identical) to 21.0 (black on white). The same formula
# jal.widgets.theme derives every colour with - repeated here because this module measures rather than derives.
def _luminance(color: QColor) -> float:
    def channel(value: int) -> float:
        value = value / 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4
    return 0.2126 * channel(color.red()) + 0.7152 * channel(color.green()) + 0.0722 * channel(color.blue())


def _contrast(first: QColor, second: QColor) -> float:
    lighter, darker = max(_luminance(first), _luminance(second)), min(_luminance(first), _luminance(second))
    return (lighter + 0.05) / (darker + 0.05)


# ----------------------------------------------------------------------------------------------------------------------
# Paints the icon of one particular element (an account, a listing, a tag) that JalIcons stores.
# Everything here is a classmethod, as a grid that is being painted must not create an object per row.
class ElementIcons:
    _pixmaps = {}       # (entity, item_id, size) -> QPixmap, decoded once and painted many times
    _palette = None     # the palette the pixmaps above were made for: they carry a ground-dependent treatment

    # A picture that can't be told from the ground it is painted on is given a plate to sit on, and nothing else
    # is touched. The measurement below decides which is which, on the pixmap that will actually be drawn.
    #
    # 'Told from the ground' is not lightness alone: an orange logo on white has a WCAG contrast of 2.2 and is
    # perfectly visible, because the eye separates it by COLOUR. Both are therefore allowed to count as ink, and
    # that is what keeps every saturated logo off the plate - measured over the live collection at the size a row
    # paints, 14 pictures of 201 need one on a dark row and none does on a light one.
    _INK_CONTRAST = 3.0        # WCAG ratio at which ink is told from its ground by lightness
    _INK_DISTANCE = 90         # ... or by colour, across the RGB cube (of 441)
    _INK_MINIMUM = 0.02        # less ink than this share of the box and there is nothing to see at all
    # A cut-out (opaque over less of its box than a round logo's ~0.79) that shows less than half of itself is
    # plated too: a black lock with a coloured body loses its outline on a dark row even though the body shows.
    _CUTOUT_OPAQUE = 0.7       # below this opaque share of the box a picture is a cut-out
    _CUTOUT_SHOWING = 0.5      # ... and needs a plate when less than this share of its opaque part is ink

    # Drops every picture, as they belong to the database that was open
    @classmethod
    def _forget(cls) -> None:
        cls._pixmaps = {}

    # Drops the pictures decoded from the image this element used to have
    @classmethod
    def _forget_element(cls, entity: int, item_id: int) -> None:
        cls._pixmaps = {key: value for key, value in cls._pixmaps.items() if key[:2] != (entity, item_id)}

    # The icon of one element scaled to the given square size, or an empty QIcon if it has none. Images are
    # stored at Setup.ICON_STORED_SIZE and painted much smaller, so the result is cached per element and size:
    # a grid asks for the same picture once per row on every repaint.
    @classmethod
    def icon(cls, entity: int, item_id: int, size: int) -> QIcon:
        if not JalIcons.has_image(entity, item_id):
            return QIcon()
        cls._forget_stale_palette()
        key = (entity, item_id, size)
        if key not in cls._pixmaps:
            pixmap = QPixmap()
            if not pixmap.loadFromData(JalIcons.image(entity, item_id)):
                logging.warning(f"Can't decode the icon stored for element {item_id} of kind {entity}")
                return QIcon()
            pixmap = pixmap.scaled(QSize(size, size), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            cls._pixmaps[key] = pixmap if cls._is_readable(pixmap) else cls._on_plate(pixmap, size)
        return QIcon(cls._pixmaps[key])

    # Everything cached above was made to be painted on one particular ground, so a change of palette - the user
    # switching the desktop between light and dark - drops it all.
    @classmethod
    def _forget_stale_palette(cls) -> None:
        palette = QApplication.palette().cacheKey()
        if cls._palette != palette:
            cls._palette = palette
            cls._pixmaps = {}

    # True if enough of this picture can be told from the ground a row paints it on. Measured on the pixmap that
    # will be drawn - a few hundred pixels, once per picture and size - and never on the stored image, which is
    # larger and is not what the eye gets.
    @classmethod
    def _is_readable(cls, pixmap: QPixmap) -> bool:
        ground = QApplication.palette().base().color()
        image = pixmap.toImage()
        area = image.width() * image.height()
        if not area:
            return True
        ink = opaque = 0
        for y in range(image.height()):
            for x in range(image.width()):
                pixel = image.pixelColor(x, y)
                weight = pixel.alphaF()
                if weight >= 0.5:
                    opaque += 1
                blended = QColor(round(pixel.red() * weight + ground.red() * (1 - weight)),
                                 round(pixel.green() * weight + ground.green() * (1 - weight)),
                                 round(pixel.blue() * weight + ground.blue() * (1 - weight)))
                distance = ((blended.red() - ground.red()) ** 2 + (blended.green() - ground.green()) ** 2
                            + (blended.blue() - ground.blue()) ** 2) ** 0.5
                if _contrast(blended, ground) >= cls._INK_CONTRAST or distance >= cls._INK_DISTANCE:
                    ink += 1
        if ink / area < cls._INK_MINIMUM:
            return False
        return not (opaque < cls._CUTOUT_OPAQUE * area and ink < cls._CUTOUT_SHOWING * opaque)

    # The same picture on a plate of the ground's opposite, rounded so that it reads as a chip rather than a patch.
    # The picture keeps its size - the plate is the box the row already reserved, and the row does not grow.
    @classmethod
    def _on_plate(cls, pixmap: QPixmap, size: int) -> QPixmap:
        plated = QPixmap(QSize(size, size))
        plated.fill(Qt.transparent)
        painter = QPainter(plated)
        painter.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, size, size), size / 5, size / 5)
        painter.fillPath(path, Theme.plate())
        inset = max(1, size // 8)
        picture = pixmap.scaled(QSize(size - 2 * inset, size - 2 * inset), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        painter.drawPixmap(round((size - picture.width()) / 2), round((size - picture.height()) / 2), picture)
        painter.end()
        return plated

    # The sign a currency listing wears where no picture is stored for it.
    @classmethod
    def _currency_sign(cls, entity: int, item_id: int) -> QIcon:
        if entity != IconOwner.Symbol or (entity, item_id) in JalIcons.declined():
            return QIcon()
        ticker = JalIcons.currency_ticker(item_id)
        return JalIcon.money_glyph(ticker) if ticker else QIcon()

    # What a cell of an icon-carrying column shows: the icon of this element, the sign of the currency it is if it
    # is one and has no icon, or the empty space of an icon - and nothing at all if the user asked for no such
    # space (see JalIcons.rows_are_indented).
    @classmethod
    def decoration(cls, entity: int, item_id: int, size: int):
        icon = cls.icon(entity, item_id, size)
        if icon.isNull():
            icon = cls._currency_sign(entity, item_id)
        return icon if not icon.isNull() else cls.spacer(size)

    # The place an icon would take, for a row that has none to show: an invisible pixmap while rows are indented,
    # and nothing when they are not.
    @classmethod
    def spacer(cls, size: int):
        return cls.blank(size) if JalIcons.rows_are_indented() else None

    # The size a grid paints an icon at: the height of the application font, which is the number
    # set_grids_metrics() gives every view as its icon size. Asked by the models, which see no view of their own -
    # a view whose font is not the application's gets an icon smaller than the space it reserved, never a larger
    # one, so a row can't grow because of this.
    @classmethod
    def grid_size(cls) -> int:
        return QFontMetrics(QApplication.font()).height()

    # An empty square of the given size, cached like the images beside it. The key can't collide with a real
    # element's - those are keyed by an integer kind and an integer id.
    @classmethod
    def blank(cls, size: int) -> QIcon:
        key = (None, None, size)
        if key not in cls._pixmaps:
            pixmap = QPixmap(QSize(size, size))
            pixmap.fill(Qt.transparent)
            cls._pixmaps[key] = pixmap
        return QIcon(cls._pixmaps[key])


DbCache.also_clear(ElementIcons._forget)
JalIcons.when_changed(ElementIcons._forget_element)
