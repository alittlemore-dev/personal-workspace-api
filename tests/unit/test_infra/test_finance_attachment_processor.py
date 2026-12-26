from io import BytesIO
from zipfile import ZipFile

import pytest

from core.files.exceptions import InvalidFileDataError
from infra.files.processors import FinanceAttachmentProcessor
from tests.test_cases import TestCase

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ODS = "application/vnd.oasis.opendocument.spreadsheet"


class TestFinanceFileValidation(TestCase):
    @pytest.mark.parametrize(
        ("name", "content"),
        [
            ("x.csv", b"<html>"),
            ("x.csv", b"\x00\xff"),
            ("x.jpg", b"xxx"),
            ("x.pdf", b"<!DOCTYPE html>"),
            ("x.svg", b"<svg/>"),
            ("x.xlsx", b"PK\x03\x04"),
            ("x.ods", b"<script>"),
        ],
    )
    def test_reject_bad_content(self, name: str, content: bytes) -> None:
        with pytest.raises(InvalidFileDataError):
            FinanceAttachmentProcessor().process(
                params=self.factory.core.file_upload(name, content),
            )

    @pytest.mark.parametrize(("name", "mime"), [("data.xlsx", XLSX), ("data.ods", ODS)])
    def test_recognize_spreadsheet_containers(self, name: str, mime: str) -> None:
        content = BytesIO()
        with ZipFile(content, "w") as archive:
            if mime == XLSX:
                archive.writestr("xl/workbook.xml", "<workbook/>")
                archive.writestr(
                    "[Content_Types].xml",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
                )
            else:
                archive.writestr("content.xml", "<spreadsheet/>")
                archive.writestr("mimetype", mime)
        processed = FinanceAttachmentProcessor().process(
            params=self.factory.core.file_upload(name, content.getvalue()),
        )
        assert processed.mime_type == mime
