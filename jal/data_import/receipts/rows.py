import math
from dataclasses import dataclass
from typing import Optional

CENTRE = 0.5        # a fragment joins a row when it lies closer than this share of the smaller text height
MAX_SLOPE = 0.3     # a steeper slant is a misread box and not a row
OVERLAP = 0.2       # boxes of neighbours touch, more than this share of the narrower one is another row
NEAR = 4            # fragments this many text heights above or below share the page's slant


@dataclass
class Word:
    text: str
    confidence: Optional[float] = None     # 0..1, None where the recognizer tells none
    bbox: Optional[tuple] = None           # left, top, width, height in pixels of the page's image

    @property
    def left(self) -> int:
        return self.bbox[0] if self.bbox else 0

    @property
    def right(self) -> int:
        return self.bbox[0] + self.bbox[2] if self.bbox else 0


# A piece of a printed row as the recognizer returned it, which breaks a row at a wide gap
@dataclass
class Fragment:
    page: int
    words: list
    bbox: tuple
    corners: Optional[tuple] = None        # x, y of the top left, top right, bottom right and bottom left corner

    # A fragment as it is stored in a reading of a receipt file
    @classmethod
    def load(cls, data: dict) -> 'Fragment':
        words = [Word(x['text'], x.get('confidence'), tuple(x['bbox']) if x.get('bbox') else None)
                 for x in data['words']]
        return cls(data['page'], words, tuple(data['bbox']), tuple(data['corners']) if data.get('corners') else None)


# A row as it is printed
@dataclass
class Line:
    page: int
    text: str
    words: list
    bbox: Optional[tuple] = None

    @property
    def confidence(self) -> Optional[float]:
        known = [x.confidence for x in self.words if x.confidence is not None]
        return sum(known) / len(known) if known else None


# A fragment's centre, slant and text height, from its rotated box where there is one
class _Shape:
    def __init__(self, fragment: Fragment):
        self.fragment = fragment
        left, top, self.width, height = fragment.bbox
        self.left, self.right = left, left + self.width
        if fragment.corners is None:
            self.x, self.y = left + self.width / 2, top + height / 2
            self.slope, self.height = 0.0, float(height)
            return
        c = fragment.corners
        self.x, self.y = sum(c[0::2]) / 4, sum(c[1::2]) / 4
        run, rise = c[2] - c[0] + c[4] - c[6], c[3] - c[1] + c[5] - c[7]
        self.slope = min(max(rise / run, -MAX_SLOPE), MAX_SLOPE) if run > 0 else 0.0
        self.height = (math.hypot(c[6] - c[0], c[7] - c[1]) + math.hypot(c[4] - c[2], c[5] - c[3])) / 2


# A row in the making. A photographed receipt is tilted and curled, so a row is followed along the slant of its own
# fragments and not along the image's horizontal.
class _Band:
    def __init__(self, anchor: _Shape):
        self.anchor = anchor
        self.members = [anchor]

    # The slant is averaged between the two: names run flat on the left while the prices at the right edge climb
    def distance(self, shape: _Shape) -> float:
        slope = (self.anchor.slope + shape.slope) / 2
        return abs(self.anchor.y + slope * (shape.x - self.anchor.x) - shape.y)

    # Two pieces of one row never sit over each other
    def accepts(self, shape: _Shape) -> bool:
        return self.distance(shape) <= CENTRE * min(self.anchor.height, shape.height) and not any(
            min(x.right, shape.right) - max(x.left, shape.left) > OVERLAP * min(x.width, shape.width)
            for x in self.members)

    # Where the row meets the left edge of the image, which is the order the rows are read in
    @property
    def intercept(self) -> float:
        return self.anchor.y - self.anchor.slope * self.anchor.x


# Fragments back into printed rows, 'NAME <gap> 1,41 B', whatever they were split into: the widest fragment starts a
# row and a fragment joins the row that passes closest to it. The rows go page by page, top to bottom.
def merge(fragments: list) -> list:
    lines = []
    for page in sorted({x.page for x in fragments}):
        shapes = [_Shape(x) for x in fragments if x.page == page]
        _smooth(shapes)
        bands = []
        for shape in sorted(shapes, key=lambda x: -x.width):
            near = [x for x in bands if x.accepts(shape)]
            if near:
                min(near, key=lambda x: x.distance(shape)).members.append(shape)
            else:
                bands.append(_Band(shape))
        lines += [_line(page, [x.fragment for x in band.members]) for band in sorted(bands, key=lambda x: x.intercept)]
    return lines


# The slant of a short fragment is noise, so each becomes the mean, by width, of the fragments over and under it
def _smooth(shapes: list):
    slopes = []
    for shape in shapes:
        around = [x for x in shapes if x.left < shape.right and shape.left < x.right
                  and abs(x.y - shape.y) <= NEAR * shape.height]
        slopes.append(sum(x.slope * x.width for x in around) / max(sum(x.width for x in around), 1))
    for shape, slope in zip(shapes, slopes):
        shape.slope = slope


def _line(page: int, row: list) -> Line:
    words = [word for x in sorted(row, key=lambda x: x.bbox[0]) for word in x.words]
    left, top = min(x.bbox[0] for x in row), min(x.bbox[1] for x in row)
    right, bottom = max(x.bbox[0] + x.bbox[2] for x in row), max(x.bbox[1] + x.bbox[3] for x in row)
    return Line(page, ' '.join(x.text for x in words), words, (left, top, right - left, bottom - top))
