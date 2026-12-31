import math
from collections import Counter
from dataclasses import dataclass
from typing import Optional
from jal.data_import.receipts.rows import Line

MIN_RUN = 3           # rows that must read alike for two pages to be joined, and more for every row passed over
SIMILAR = 0.8         # two shots of the same row are read slightly differently
ALIKE = 0.65          # the same row read badly in one shot: it holds the alignment and proves nothing
MAX_STEP = 2          # rows passed over at once, on either page
WINDOW = 40           # rows of a page's end and of the next one's head to search
SKIP = 3              # badly read rows allowed at the head of a page
SLACK = 2             # ... and at the end of the one before it
MIN_HALF = 4          # characters of a row's half, less is noise
OUTLIER = 40.0        # pixels, about a character
MIN_SPREAD = 200.0    # pixels of deviation across the row that a scale can be told from


# How x of a page turns into x of the first page: the photos are framed and zoomed differently, and columns of amounts
# are found by x
@dataclass(frozen=True)
class Frame:
    scale: float = 1.0
    offset: float = 0.0

    def x(self, x: float) -> float:
        return x * self.scale + self.offset

    # The nearest one of few digits, half goes up
    def rounded(self) -> 'Frame':
        return Frame(math.floor(self.scale * 10000 + 0.5) / 10000, float(math.floor(self.offset + 0.5)))


@dataclass
class Join:
    pages: tuple                         # the two pages
    rows: int                            # rows of the later page up to the end of the overlap, 0 if there is none
    similarity: Optional[float] = None


@dataclass
class Stitched:
    lines: list
    joins: list
    frames: dict                         # page -> Frame, a page without one has x of its own


# The best alignment found: rows to drop from the end of the earlier page and from the head of the next one, and
# (row, row) pairs that both shots read
@dataclass
class _Overlap:
    rows: int
    similarity: float
    drop_before: int
    drop_after: int
    pairs: list


# Pages of a long receipt as one, joined as text: the end of a page and the head of the next one are aligned row by row,
# passing over rows that only one shot has or both read badly. Pages that show no overlap just follow each other.
def join(lines: list) -> Stitched:
    pages = [[x for x in lines if x.page == page] for page in sorted({x.page for x in lines})]
    if len(pages) < 2:
        return Stitched(lines, [], {})
    joined, joins, frames = list(pages[0]), [], {pages[0][0].page: Frame()}
    for previous, following in zip(pages, pages[1:]):
        numbers = (previous[0].page, following[0].page)
        overlap = _overlap(joined, following)
        if overlap is None:
            joins.append(Join(numbers, 0))
            joined += following
            continue
        joins.append(Join(numbers, overlap.rows, overlap.similarity))
        frame = _frame(overlap.pairs, frames)
        if frame is not None:
            frames[numbers[1]] = frame
        # A shot reads the rows at its own edge worst: the first half of the overlap is kept from the earlier page,
        # the rest from the next one. Rows after the overlap are cut off by the edge and go too.
        del joined[len(joined) - overlap.drop_before:]
        joined += following[overlap.drop_after:]
    del frames[pages[0][0].page]
    return Stitched(joined, joins, frames)


# Fitted on the words that both shots of the overlap read alike
def _frame(pairs: list, frames: dict) -> Optional[Frame]:
    points = []      # (x on the next page, the same edge on the first one) of either edge of each word
    for before, after in pairs:
        frame = frames.get(before.page)
        if frame is None:
            continue
        once = _single_words(after)
        for text, word in _single_words(before).items():
            if text in once and word.bbox and once[text].bbox:
                points += [(once[text].left, frame.x(word.left)), (once[text].right, frame.x(word.right))]
    fitted = _fit(points)
    if fitted is None:
        return None
    # A word misread alike in both shots but elsewhere on the row: fitted again without it
    return _fit([(x, y) for x, y in points if abs(fitted.x(x) - y) <= OUTLIER]) or fitted


def _single_words(line: Line) -> dict:
    count = Counter(x.text for x in line.words)
    return {x.text: x for x in line.words if count[x.text] == 1}


# Least squares, or a shift alone if there is too little spread for a scale
def _fit(points: list) -> Optional[Frame]:
    if not points:
        return None
    mean_x, mean_y = sum(x for x, _ in points) / len(points), sum(y for _, y in points) / len(points)
    spread = sum((x - mean_x) ** 2 for x, _ in points)
    if spread / len(points) < MIN_SPREAD ** 2:
        return Frame(1.0, mean_y - mean_x).rounded()
    scale = sum((x - mean_x) * (y - mean_y) for x, y in points) / spread
    return Frame(scale, mean_y - scale * mean_x).rounded()


# A chain of row pairs in reading order. A pair may take two rows on one side: one shot split a row the other read whole
class _Chain:
    def __init__(self, tail_from: int, tail: int, head_from: int, head: int, score: float,
                 previous: Optional['_Chain']):
        self.tail_from, self.tail, self.head_from, self.head = tail_from, tail, head_from, head
        self.score, self.previous = score, previous
        self.strong = (previous.strong if previous else 0) + (score >= SIMILAR)
        weak = (previous.weak if previous else 0) + (score < SIMILAR)
        passed = previous.passed + max(tail_from - previous.tail, head_from - previous.head) - 1 if previous else 0
        self.weak, self.passed = weak, passed
        # Rows that read alike less what each doubt costs: a row passed over two of them, a badly read one one
        self.proof = self.strong - MIN_RUN - 2 * passed - weak

    @property
    def whole(self) -> bool:
        return self.tail_from == self.tail and self.head_from == self.head

    def pairs(self) -> list:
        chain, pairs = self, []
        while chain is not None:
            pairs.insert(0, chain)
            chain = chain.previous
        return pairs


# The best alignment of the end of 'before' with the head of 'after', None if there is none that can be trusted. The
# worst read rows of a crumpled receipt are at the edges, so it needn't reach either of them.
def _overlap(before: list, after: list) -> Optional[_Overlap]:
    tail, head = before[-WINDOW:], after[:WINDOW]
    chains = [[None] * len(head) for _ in tail]
    best = None
    for t in range(len(tail)):
        for h in range(len(head)):
            chain = _longest(tail, head, t, h, chains)
            if chain is None:
                continue
            chains[t][h] = chain
            if chain.score < SIMILAR or t < len(tail) - 1 - SLACK or chain.proof < 0:
                continue
            if best is None or (chain.proof, chain.head) > (best.proof, best.head):
                best = chain
    if best is None:
        return None
    pairs = best.pairs()
    split = pairs[len(pairs) // 2]
    return _Overlap(rows=pairs[-1].head + 1, similarity=sum(x.score for x in pairs) / len(pairs),
                    drop_before=len(tail) - split.tail_from, drop_after=split.head_from,
                    pairs=[(tail[x.tail], head[x.head]) for x in pairs if x.whole])


# The best chain that ends with the row 't' of the tail and the row 'h' of the head
def _longest(tail: list, head: list, t: int, h: int, chains: list) -> Optional[_Chain]:
    plain = similarity(tail[t].text, head[h].text)
    shapes = [(t, h, plain)]
    if plain < SIMILAR and t > 0 and _halves(tail[t - 1], tail[t]):
        shapes.append((t - 1, h, similarity(tail[t - 1].text + ' ' + tail[t].text, head[h].text)))
    if plain < SIMILAR and h > 0 and _halves(head[h - 1], head[h]):
        shapes.append((t, h - 1, similarity(tail[t].text, head[h - 1].text + ' ' + head[h].text)))
    best = None
    for tail_from, head_from, score in shapes:
        whole = tail_from == t and head_from == h
        if score < (ALIKE if whole else SIMILAR):
            continue
        candidates = []
        if head_from <= SKIP and score >= SIMILAR:
            candidates.append(_Chain(tail_from, t, head_from, h, score, None))
        for dt in range(1, MAX_STEP + 2):
            for dh in range(1, MAX_STEP + 2):
                if tail_from >= dt and head_from >= dh and chains[tail_from - dt][head_from - dh] is not None:
                    previous = chains[tail_from - dt][head_from - dh]
                    candidates.append(_Chain(tail_from, t, head_from, h, score, previous))
        for x in candidates:
            if best is None or (x.proof, x.strong) > (best.proof, best.strong):
                best = x
    return best


def _halves(a: Line, b: Line) -> bool:
    return len(a.text.strip()) >= MIN_HALF and len(b.text.strip()) >= MIN_HALF


# 1.0 for the same text, less the share of characters to change. Texts that can't reach ALIKE by their lengths and
# letters aren't compared, what they get is below it.
def similarity(a: str, b: str) -> float:
    a, b = ' '.join(a.upper().split()), ' '.join(b.upper().split())
    if not a or not b:
        return 0.0
    longest = max(len(a), len(b))
    common = sum((Counter(a) & Counter(b)).values())
    if common / longest < ALIKE:
        return common / longest
    return 1.0 - _distance(a, b) / longest


# Levenshtein
def _distance(a: str, b: str) -> int:
    previous = list(range(len(b) + 1))
    for i, x in enumerate(a, start=1):
        current = [i]
        for j, y in enumerate(b, start=1):
            current.append(min(previous[j - 1] + (x != y), previous[j] + 1, current[j - 1] + 1))
        previous = current
    return previous[-1]
