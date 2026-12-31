import math
from dataclasses import dataclass
from jal.data_import.receipts.stitch import Frame

TOLERANCE = 0.03     # share of the page's width that right edges of one column may differ by


# A column of amounts: the row index -> its Token
@dataclass
class Column:
    right: int
    amounts: dict


# The columns of amounts by their right edges, the longest first. Which of them was paid isn't told here: a pharmacy
# ends its rows with another figure. 'frames' take x of each page to x of the first one.
def find_columns(rows: list, frames: dict) -> list:
    width = max((x.right for row in rows for x in row.tokens), default=None)
    if width is None:
        return []
    tolerance = max(int(width * TOLERANCE), 4)
    placed = sorted(((math.floor(frames.get(row.line.page, Frame()).x(x.right) + 0.5), row.index, x)
                     for row in rows for x in row.amounts), key=lambda x: x[0])
    clusters = []
    for entry in placed:
        if clusters and entry[0] - clusters[-1][-1][0] <= tolerance:
            clusters[-1].append(entry)
        else:
            clusters.append([entry])
    # Of two amounts of a row in one column the right one is kept
    columns = [Column(cluster[-1][0], {index: token for _, index, token in cluster}) for cluster in clusters]
    return sorted(columns, key=lambda x: -len(x.amounts))
