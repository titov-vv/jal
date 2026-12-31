import json
import os
import zipfile
from datetime import date, datetime, time, timedelta, timezone

import pytest

from decimal import Decimal
from jal.data_import.receipt_inbox import JalrFile, ReceiptCode, scan_inbox, move_done, route, Route, is_fns_qr, \
    wrap_pdf
from jal.data_import.receipt import printed_moment
from tests.test_at_qr import LIDL
from tests.test_receipt_reading import rows_of

# Fabricated zero-value working document ('DC'), shaped like a fleet-card fuel delivery note
ZERO_DC = "A:500000000*B:999999990*C:PT*D:DC*E:F*F:20260924*G:DC 01/123*H:0*I1:0*N:0.00*O:0.00*Q:abcd*R:0000"
FNS = "t=20240115T1830&s=1234.50&fn=7380440700000000&i=12345&fp=1234567890&n=1"
BANANA = "40 BANANA | 520 11,94"


# A reading of page images as it is stored in a container; 'text' is the printed rows as rows_of() takes them
def reading_of(text: str, engine: str = "test") -> dict:
    return {"engine": engine, "fragments": [
        {"page": x.page, "text": x.text, "bbox": x.bbox, "corners": None,
         "words": [{"text": w.text, "confidence": w.confidence, "bbox": w.bbox} for w in x.words]}
        for x in rows_of(text)]}


# Writes a container the way the ReceiptScan app does (see receipt.schema.json 'jal.receipt/2'); 'text' is what the
# phone has read on the image, None if it hasn't read it
def make_jalr(folder, name, source="camera", codes=(), schema="jal.receipt/2",
              captured_at="2026-08-14T18:42:00+01:00", text=None, pdf=b"%PDF-1.4 fake", image=b"fake") -> str:
    page = {"page": 1} if source == "pdf" else {"page": 1, "file": "scan-1.jpg", "width": 10, "height": 20}
    data = {
        "schema": schema,
        "id": "8f2a1c44-6b3e-4d19-9a7c-2e5f0b81d3a6",
        "captured_at": captured_at,
        "device": {"model": "Pixel 9 Pro", "app_version": "0.4.0"},
        "source": source,
        "pages": [page],
        "codes": [{"format": "QR_CODE", "raw": x, "page": 1} for x in codes]
    }
    path = os.path.join(folder, name)
    with zipfile.ZipFile(path, 'w') as container:
        container.writestr("receipt.json", json.dumps(data))
        if source == "pdf":
            container.writestr("original.pdf", pdf)
        else:
            container.writestr("scan-1.jpg", image)
        if text is not None:
            container.writestr("readings/mlkit.json", json.dumps(reading_of(text)))
    return path


# ----------------------------------------------------------------------------------------------------------------------
def test_open_reads_what_jal_needs(tmp_path):
    jalr = JalrFile.open(make_jalr(tmp_path, "20260814-184200-8f2a1c44.jalr", codes=[LIDL]))
    assert jalr.name == "20260814-184200-8f2a1c44.jalr"
    assert jalr.source == JalrFile.CAMERA
    assert jalr.captured_at == datetime(2026, 8, 14, 18, 42, tzinfo=timezone(timedelta(hours=1)))
    assert jalr.images == [(1, "scan-1.jpg")]
    assert len(jalr.codes) == 1
    assert jalr.codes[0].format == "QR_CODE" and jalr.codes[0].raw == LIDL and jalr.codes[0].page == 1


def test_pdf_bytes_come_back_untouched(tmp_path):
    jalr = JalrFile.open(make_jalr(tmp_path, "a.jalr", source="pdf"))
    assert jalr.pdf_bytes() == b"%PDF-1.4 fake"
    assert jalr.images == [] and not jalr.text_to_read and not jalr.codes_to_search


def test_utc_capture_time_written_as_z(tmp_path):
    # The phone's 'XXX' pattern writes 'Z' for a zero offset - Portugal in winter
    jalr = JalrFile.open(make_jalr(tmp_path, "a.jalr", captured_at="2026-01-10T09:05:00Z"))
    assert jalr.captured_at == datetime(2026, 1, 10, 9, 5, tzinfo=timezone.utc)


def test_minor_versions_are_accepted(tmp_path):
    jalr = JalrFile.open(make_jalr(tmp_path, "a.jalr", schema="jal.receipt/2.3"))
    assert jalr is not None


def test_unreadable_files_are_refused(tmp_path):
    part = tmp_path / "b.jalr"
    part.write_bytes(b"PK\x03\x04 half an upload")
    assert JalrFile.open(str(part)) is None
    assert JalrFile.open(make_jalr(tmp_path, "c.jalr", schema="jal.receipt/1")) is None
    assert JalrFile.open(make_jalr(tmp_path, "d.jalr", schema="other/1")) is None
    assert JalrFile.open(make_jalr(tmp_path, "e.jalr", source="fax")) is None
    assert JalrFile.open(make_jalr(tmp_path, "f.jalr", captured_at="2026-08-14T18:42:00")) is None  # no zone
    no_json = tmp_path / "g.jalr"
    with zipfile.ZipFile(no_json, 'w') as container:
        container.writestr("scan-1.jpg", b"fake")
    assert JalrFile.open(str(no_json)) is None


def test_scan_lists_finished_files_oldest_first(tmp_path):
    make_jalr(tmp_path, "20260922-114518-1fe3ae17.jalr")
    make_jalr(tmp_path, "20260922-104646-193cf0e1.jalr")
    make_jalr(tmp_path, "20260922-120000-00000000.jalr.part")           # still being written by the phone
    (tmp_path / "20260922-120100-11111111.jalr").write_bytes(b"PK\x03")  # still being uploaded
    (tmp_path / "notes.txt").write_text("not a receipt")
    os.makedirs(tmp_path / "done")
    make_jalr(tmp_path / "done", "20260901-000000-22222222.jalr")
    assert [x.name for x in scan_inbox(str(tmp_path))] == ["20260922-104646-193cf0e1.jalr",
                                                           "20260922-114518-1fe3ae17.jalr"]


def test_scan_of_a_missing_folder_is_empty(tmp_path):
    assert scan_inbox('') == []
    assert scan_inbox(str(tmp_path / "absent")) == []


def test_move_done(tmp_path):
    path = make_jalr(tmp_path, "a.jalr")
    target = move_done(path)
    assert target == os.path.join(tmp_path, "done", "a.jalr")
    assert os.path.isfile(target) and not os.path.exists(path)
    path = make_jalr(tmp_path, "a.jalr")
    with pytest.raises(FileExistsError):
        move_done(path)
    assert os.path.isfile(path)


# ----------------------------------------------------------------------------------------------------------------------
def test_fns_qr_detection():
    assert is_fns_qr(FNS)
    assert not is_fns_qr(LIDL)
    assert not is_fns_qr(FNS.replace("&fp=1234567890", ""))


def test_route_fns_from_any_source(tmp_path):
    for source in (JalrFile.CAMERA, JalrFile.IMAGE, JalrFile.PDF):
        jalr = JalrFile.open(make_jalr(tmp_path, f"{source}.jalr", source=source, codes=["7123529", FNS]))
        result = route(jalr)
        assert result.kind == Route.FNS and result.code == FNS


def test_route_pt_qr_from_paper_and_images(tmp_path):
    for source in (JalrFile.CAMERA, JalrFile.IMAGE):
        jalr = JalrFile.open(make_jalr(tmp_path, f"{source}.jalr", source=source, codes=["7123529", LIDL]))
        result = route(jalr)
        assert result.kind == Route.PT_QR
        assert result.at_qr.number == "503340855:FS 0421/000317"


def test_route_pdf_with_and_without_qr(tmp_path):
    result = route(JalrFile.open(make_jalr(tmp_path, "a.jalr", source="pdf", codes=["888049542088", LIDL])))
    assert result.kind == Route.PDF and result.at_qr.nif == "503340855"
    result = route(JalrFile.open(make_jalr(tmp_path, "b.jalr", source="pdf")))
    assert result.kind == Route.PDF and result.at_qr is None


def test_route_credit_note(tmp_path):
    credit_note = LIDL.replace("D:FS", "D:NC")
    result = route(JalrFile.open(make_jalr(tmp_path, "a.jalr", codes=[credit_note])))
    assert result.kind == Route.PT_QR and result.at_qr.is_return


def test_route_unsupported(tmp_path):
    cases = [([], Route.NO_CODE),
             (["7123529"], Route.UNKNOWN_CODE),
             ([LIDL.replace("D:FS", "D:GR")], Route.DOCUMENT_TYPE),      # delivery note, not a sale
             ([LIDL.replace("E:N", "E:A")], Route.DOCUMENT_STATUS)]      # annulled
    for i, (codes, reason) in enumerate(cases):
        result = route(JalrFile.open(make_jalr(tmp_path, f"{i}.jalr", source="image", codes=codes)))
        assert (result.kind, result.reason) == (Route.UNSUPPORTED, reason)


def test_route_no_value_by_qr_total(tmp_path):
    for source in (JalrFile.CAMERA, JalrFile.IMAGE):
        result = route(JalrFile.open(make_jalr(tmp_path, f"{source}.jalr", source=source, codes=[ZERO_DC])))
        assert (result.kind, result.reason) == (Route.UNSUPPORTED, Route.NO_VALUE)
        assert result.at_qr.total == Decimal('0.00')


def test_route_currency_comes_from_the_fiscal_code(tmp_path):
    assert route(JalrFile.open(make_jalr(tmp_path, "a.jalr", codes=[LIDL]))).currency == "EUR"
    assert route(JalrFile.open(make_jalr(tmp_path, "b.jalr", source="pdf", codes=[LIDL]))).currency == "EUR"
    assert route(JalrFile.open(make_jalr(tmp_path, "c.jalr", codes=[FNS]))).currency == "RUB"
    assert route(JalrFile.open(make_jalr(tmp_path, "d.jalr", source="pdf"))).currency == ''
    assert route(JalrFile.open(make_jalr(tmp_path, "e.jalr", codes=[ZERO_DC]))).currency == "EUR"


# ----------------------------------------------------------------------------------------------------------------------
def test_readings_of_the_images(tmp_path):
    jalr = JalrFile.open(make_jalr(tmp_path, "a.jalr", codes=[LIDL], text="40 BANANA | 520 1,41"))
    reading = jalr.readings()[0]
    assert jalr.has_text and reading['engine'] == "test"
    assert [w.text for x in reading['fragments'] for w in x.words] == ["BANANA", "1,41"]
    assert reading['fragments'][0].words[1].bbox == (520, 50, 72, 40)
    jalr = JalrFile.open(make_jalr(tmp_path, "b.jalr", codes=[LIDL]))
    assert not jalr.has_text and jalr.readings() == []


def test_malformed_reading_leaves_the_others_readable(tmp_path):
    path = make_jalr(tmp_path, "a.jalr", codes=[LIDL], text="40 BANANA | 520 1,41")
    with zipfile.ZipFile(path, 'a') as container:
        container.writestr("readings/mlkit-clean.json", '{"engine": "test", "fragments": [{"page": 1}]}')
    assert len(JalrFile.open(path).readings()) == 1


# The second reading joins the phone's one in the container
def test_reading_made_by_jal_is_kept_in_the_file(tmp_path):
    path = make_jalr(tmp_path, "a.jalr", text="40 BANANA | 520 1,41")
    jalr = JalrFile.open(path)
    assert jalr.text_to_read
    jalr.store_reading(reading_of("40 BANANA | 520 1,47", engine="second"))
    for jalr in (jalr, JalrFile.open(path)):
        assert not jalr.text_to_read and [x['engine'] for x in jalr.readings()] == ["test", "second"]


# A scan without a fiscal code is imported on confirmation only, a file with nothing read isn't at all
def test_route_scan_without_a_code_is_unverified(tmp_path):
    result = route(JalrFile.open(make_jalr(tmp_path, "a.jalr", codes=[LIDL.replace("A:", "A:PT")], text=BANANA)))
    assert result.kind == Route.PT_QR and result.at_qr.number == "503340855:FS 0421/000317"
    for source, codes in (("camera", []), ("camera", ["7123529"]), ("image", [])):
        result = route(JalrFile.open(make_jalr(tmp_path, "b.jalr", source=source, codes=codes, text=BANANA)))
        assert result.kind == Route.UNVERIFIED and result.at_qr is None and result.currency == ''
    result = route(JalrFile.open(make_jalr(tmp_path, "c.jalr")))
    assert (result.kind, result.reason) == (Route.UNSUPPORTED, Route.NO_CODE)
    jalr = JalrFile.open(make_jalr(tmp_path, "d.jalr", codes=[LIDL.replace("E:N", "E:A")], text=BANANA))
    assert route(jalr).reason == Route.DOCUMENT_STATUS


# Codes jal has found are kept in the container beside the phone's part, which stays as it was
def test_codes_found_by_jal_are_kept_in_the_file(tmp_path):
    path = make_jalr(tmp_path, "a.jalr", codes=["7123529"], text=BANANA)
    with zipfile.ZipFile(path) as container:
        before = {x: container.read(x) for x in container.namelist()}
    jalr = JalrFile.open(path)
    assert jalr.codes_to_search and route(jalr).kind == Route.UNVERIFIED
    jalr.store_codes([ReceiptCode("QR_CODE", LIDL, 1)])
    for jalr in (jalr, JalrFile.open(path)):
        assert not jalr.codes_to_search and [x.raw for x in jalr.codes] == ["7123529", LIDL]
        assert route(jalr).kind == Route.PT_QR
    with zipfile.ZipFile(path) as container:
        assert {x: container.read(x) for x in before} == before and set(container.namelist()) - set(before) == {"jal/codes.json"}
    assert os.listdir(tmp_path) == ["a.jalr"]


def test_file_that_cant_be_changed_stays_as_it_was(tmp_path, monkeypatch):
    path = make_jalr(tmp_path, "a.jalr", text=BANANA)
    before = open(path, 'rb').read()
    def refuse(*args):
        raise PermissionError("read-only")
    monkeypatch.setattr("jal.data_import.receipt_inbox.os.replace", refuse)
    with pytest.raises(OSError):
        JalrFile.open(path).store_codes([])
    assert os.listdir(tmp_path) == ["a.jalr"] and open(path, 'rb').read() == before


@pytest.mark.parametrize("rows, day, captured, expected", [
    (["26-09- 23 17:23:58"], None, date(2026, 9, 26), (date(2026, 9, 23), time(17, 23, 58))),     # not 26 Sep 2023
    (["Data: 23/09/2026", "Hora 10:00"], None, date(2026, 9, 26), (date(2026, 9, 23), None)),
    (["2.49 EUR expiram a 31/12/2026"], None, date(2026, 9, 26), None),                             # not printed yet
    (["13/11/2026 16: 25", "26-11-13 16: 25: 09 Per088"], date(2026, 11, 13), None, (date(2026, 11, 13), time(16, 25, 9))),
    (["13/11/2026 16:25"], date(2026, 11, 14), None, None),
    (["Seg-Dom: 08:00 - 21:00", "31/02/2026"], None, date(2026, 9, 26), None),
])
def test_printed_moment(rows, day, captured, expected):
    assert printed_moment(rows, day, captured) == expected


def test_wrapped_pdf_is_read_back_like_a_phone_file(tmp_path):
    captured_at = datetime(2026, 10, 13, 9, 5, 7, tzinfo=timezone(timedelta(hours=1)))
    path = wrap_pdf(str(tmp_path), b"%PDF-1.4 fake", [ReceiptCode("QR_CODE", LIDL, 1)], 2, captured_at)
    assert os.listdir(tmp_path) == [os.path.basename(path)]
    assert os.path.basename(path).startswith("20261013-090507-") and path.endswith(".jalr")
    jalr = scan_inbox(str(tmp_path))[0]
    assert (jalr.source, jalr.images, jalr.captured_at) == (JalrFile.PDF, [], captured_at)
    assert jalr.pdf_bytes() == b"%PDF-1.4 fake"
    assert jalr.codes == [ReceiptCode("QR_CODE", LIDL, 1)]
    result = route(jalr)
    assert result.kind == Route.PDF and result.at_qr.total == Decimal('11.94')


def test_wrapped_pdf_with_a_russian_code_goes_to_fns(tmp_path):
    captured_at = datetime(2024, 1, 15, 18, 40, tzinfo=timezone.utc)
    jalr = JalrFile.open(wrap_pdf(str(tmp_path), b"%PDF-1.4 fake", [ReceiptCode("QR_CODE", FNS, 1)], 1, captured_at))
    result = route(jalr)
    assert result.kind == Route.FNS and result.code == FNS
    assert route(JalrFile.open(wrap_pdf(str(tmp_path), b"%PDF-1.4 fake", [], 1, captured_at))).kind == Route.PDF


def test_page_images_come_in_page_order(tmp_path):
    jalr = JalrFile.open(make_jalr(tmp_path, "a.jalr", codes=[LIDL], image=b"pixels"))
    assert jalr.page_images() == [(1, b"pixels")]
    assert JalrFile.open(make_jalr(tmp_path, "b.jalr", source="pdf")).page_images() == []
