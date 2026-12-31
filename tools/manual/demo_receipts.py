# Invented receipts in the form the phone app gives them, for the picture of the receipt window
import json
import os
import zipfile
from PySide6.QtCore import QBuffer, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter

WIDTH, MARGIN, ROW = 640, 40, 34
AMOUNT, CODE = 500, 570                # where the columns of amounts and of VAT codes are

MARKET = """MERCADO DO LARGO
NIF: 123456789
Fatura Simplificada FS 1/2041
2026-08-28 18:12
PAO DE CENTEIO|1,80|A
QUEIJO CURADO|6,40|A
AZEITE 750ML|7,90|A
VINHO TINTO|5,20|C
TOTAL|21,30
Taxa Base IVA
A 6%  15,19  0,91
C 23%  4,23  0,97
CARTAO: ****3092"""
MARKET_CODE = "A:123456789*B:999999990*C:PT*D:FS*E:N*F:20260828*G:FS 1/2041*H:DEMO1234-2041*I1:PT*I3:15.19*I4:0.91*" \
              "I7:4.23*I8:0.97*N:1.88*O:21.30*Q:demo*R:0000"
BAKERY = """PADARIA CENTRAL
NIF: 987654321
Fatura Simplificada FS 3/877
2026-08-29 09:05
CROISSANT|2,60|A
CAFE EXPRESSO|1,70|A
TOTAL|4,30
Taxa Base IVA
A 6%  4,06  0,24
CARTAO: ****3092"""
BAKERY_CODE = "A:987654321*B:999999990*C:PT*D:FS*E:N*F:20260829*G:FS 3/877*H:DEMO5678-877*I1:PT*I3:4.06*I4:0.24*" \
              "N:0.24*O:4.30*Q:demo*R:0000"
MISREAD = MARKET.replace("7,90", "7,00").replace("FS 1/2041", "FS 1/2077").replace("08-28 18:12", "08-30 11:40")
MISREAD_CODE = MARKET_CODE.replace("FS 1/2041", "FS 1/2077").replace("20260828", "20260830")
SLIP = """RESTAURANTE MIRADOURO
LISBOA
Ident. TPA: 01234567
26-08-29 21:47:12
Per:097 Tr:005 Mg713
CARTAO: ****3092
A0000000031010
COMPRA  34,50
Id.Estab. :0001234567
AUT:123456
PROCESSADO POR SIBS"""


# Draws the printed rows and tells where every word of them is: (image, reading as the phone gives it)
def _draw(text: str) -> tuple:
    rows = text.splitlines()
    image = QImage(WIDTH, ROW * (len(rows) + 2), QImage.Format_RGB32)
    image.fill(QColor(246, 246, 242))
    font = QFont("monospace")
    font.setStyleHint(QFont.Monospace)
    font.setPixelSize(24)
    metrics, painter, fragments = QFontMetrics(font), QPainter(image), []
    painter.setFont(font)
    painter.setPen(Qt.black)
    for i, row in enumerate(rows):
        top = ROW * (i + 1)
        for left, part in zip((MARGIN, AMOUNT - MARGIN, CODE), row.split('|')):
            painter.drawText(left, top + metrics.ascent(), part)
            words = []
            for word in part.split():
                x = left + metrics.horizontalAdvance(part[:part.index(word)])
                words.append({"text": word, "confidence": 0.95,
                              "bbox": [x, top, metrics.horizontalAdvance(word), metrics.height()]})
            fragments.append({"page": 1, "text": part, "corners": None, "words": words,
                              "bbox": [left, top, metrics.horizontalAdvance(part), metrics.height()]})
    painter.end()
    buffer = QBuffer()
    buffer.open(QBuffer.WriteOnly)
    image.save(buffer, "jpg", 90)
    return bytes(buffer.data().data()), {"engine": "demo", "fragments": fragments}


# Fills the folder with receipts of every kind the manual tells of
def make_inbox(folder: str) -> None:
    os.makedirs(folder, exist_ok=True)
    for name in os.listdir(folder):
        if name.endswith(".jalr"):
            os.remove(os.path.join(folder, name))
    for i, (captured, text, code) in enumerate([("2026-08-28T19:30:12", MARKET, MARKET_CODE),
                                                ("2026-08-29T09:31:40", BAKERY, BAKERY_CODE),
                                                ("2026-08-29T22:10:05", SLIP, ''),
                                                ("2026-08-30T12:15:51", MISREAD, MISREAD_CODE),
                                                ("2026-08-30T12:16:20", MARKET, MARKET_CODE)]):
        image, reading = _draw(text)
        content = {"schema": "jal.receipt/2", "id": f"00000000-0000-4000-8000-00000000000{i}",
                   "captured_at": captured + "+02:00", "device": {"model": "demo"}, "source": "camera",
                   "pages": [{"page": 1, "file": "scan-1.jpg"}],
                   "codes": [{"format": "QR_CODE", "raw": code, "page": 1}] if code else []}
        name = captured.replace('-', '').replace(':', '').replace('T', '-')
        with zipfile.ZipFile(os.path.join(folder, f"{name}-0000000{i}.jalr"), 'w') as container:
            container.writestr("receipt.json", json.dumps(content))
            container.writestr("scan-1.jpg", image)
            container.writestr("readings/mlkit.json", json.dumps(reading))
