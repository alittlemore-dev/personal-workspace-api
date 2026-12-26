import re
import zlib
from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import PurePath
from warnings import catch_warnings, simplefilter
from zipfile import BadZipFile, ZipFile

from PIL import Image, ImageOps

from core.files.exceptions import FileImageOptimizationError, InvalidFileDataError
from core.files.processors import FileContentProcessor
from core.files.schemas import FileUploadParams
from core.knowledge.files.clients import KnowledgePhotoProcessor
from core.knowledge.files.schemas import (
    KnowledgeFileUploadParams,
    ProcessedKnowledgePhoto,
)
from infra.config.constants import constants

_PDF_TRAILER_BYTES = 1024
_CONTENT_TYPES_PROBE_BYTES = 64 * 1024
_MIME_TYPE_BY_IMAGE_FORMAT = {
    "GIF": "image/gif",
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}


@dataclass(frozen=True, slots=True, kw_only=True)
class AttachmentContentProcessor(FileContentProcessor):
    def process(self, *, params: FileUploadParams) -> FileUploadParams:
        return params


@dataclass(frozen=True, slots=True, kw_only=True)
class ResumePhotoContentProcessor(FileContentProcessor):
    max_dimension: int

    def process(self, *, params: FileUploadParams) -> FileUploadParams:
        try:
            with catch_warnings():
                simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(BytesIO(params.content)) as image:
                    if image.format != "JPEG" or max(image.size) > self.max_dimension:
                        raise FileImageOptimizationError
                    image.verify()
        except (
            OSError,
            ValueError,
            Image.DecompressionBombError,
            Image.DecompressionBombWarning,
        ) as error:
            raise FileImageOptimizationError from error
        return params


@dataclass(frozen=True, slots=True, kw_only=True)
class PersonPhotoContentProcessor(KnowledgePhotoProcessor):
    max_width_px: int
    max_height_px: int
    max_source_pixels: int
    webp_quality: int
    webp_method: int

    def process(self, *, params: KnowledgeFileUploadParams) -> ProcessedKnowledgePhoto:
        try:
            with catch_warnings():
                simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(BytesIO(params.content)) as source_image:
                    if source_image.width * source_image.height > self.max_source_pixels:
                        raise FileImageOptimizationError
                    source_image.load()
                    detected_mime_type = Image.MIME.get(source_image.format or "")
                    if detected_mime_type != params.mime_type:
                        raise FileImageOptimizationError
                    if bool(getattr(source_image, "is_animated", False)):
                        raise FileImageOptimizationError
                    image = ImageOps.exif_transpose(source_image).copy()
            image.thumbnail(
                (self.max_width_px, self.max_height_px),
                Image.Resampling.LANCZOS,
            )
            if image.mode not in {"RGB", "RGBA"}:
                if image.mode in {"LA", "P"} or "transparency" in image.info:
                    image = image.convert("RGBA")
                else:
                    image = image.convert("RGB")
            output = BytesIO()
            image.save(
                output,
                format="WEBP",
                quality=self.webp_quality,
                method=self.webp_method,
            )
            return ProcessedKnowledgePhoto(
                content=output.getvalue(),
                mime_type="image/webp",
            )
        except (
            OSError,
            ValueError,
            Image.DecompressionBombError,
            Image.DecompressionBombWarning,
        ) as error:
            raise FileImageOptimizationError from error


class FinanceAttachmentProcessor(FileContentProcessor):
    def process(self, *, params: FileUploadParams) -> FileUploadParams:
        mime = constants.finance.attachment_media_types.get(
            PurePath(params.original_name).suffix.lower(),
        )
        if not mime:
            raise InvalidFileDataError
        accepted = {mime, "application/octet-stream"}
        if mime == "text/csv":
            accepted.update({"text/plain", "application/vnd.ms-excel"})
        if params.mime_type.partition(";")[0].lower() not in accepted:
            raise InvalidFileDataError
        if mime.startswith("image/"):
            self.verify_image(params.content, mime)
        elif mime == "application/pdf":
            if (
                not params.content.startswith(b"%PDF-")
                or b"%%EOF" not in params.content[-_PDF_TRAILER_BYTES:]
            ):
                raise InvalidFileDataError
        elif mime == "text/csv":
            self.verify_csv(params.content)
        else:
            self.verify_spreadsheet(params.content, mime)
        return replace(params, mime_type=mime)

    @staticmethod
    def verify_image(content: bytes, mime: str) -> None:
        try:
            with catch_warnings():
                simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(
                    BytesIO(content),
                    formats=list(_MIME_TYPE_BY_IMAGE_FORMAT),
                ) as image:
                    if _MIME_TYPE_BY_IMAGE_FORMAT.get(image.format or "") != mime:
                        raise InvalidFileDataError
                    image.verify()
        except (
            OSError,
            ValueError,
            SyntaxError,
            Image.DecompressionBombError,
            Image.DecompressionBombWarning,
        ) as error:
            raise InvalidFileDataError from error

    @staticmethod
    def verify_csv(content: bytes) -> None:
        try:
            text = content.decode("utf-8-sig").strip()
        except UnicodeDecodeError as error:
            raise InvalidFileDataError from error
        if (
            not text
            or text.startswith(("<", "%PDF-"))
            or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", text)
        ):
            raise InvalidFileDataError

    @staticmethod
    def verify_spreadsheet(content: bytes, mime: str) -> None:
        if not content.startswith(b"PK\x03\x04"):
            raise InvalidFileDataError
        try:
            with ZipFile(BytesIO(content)) as archive:
                if mime == constants.finance.attachment_media_types[".xlsx"]:
                    archive.getinfo("xl/workbook.xml")
                    with archive.open("[Content_Types].xml") as types:
                        if b"spreadsheetml.sheet.main+xml" not in types.read(
                            _CONTENT_TYPES_PROBE_BYTES,
                        ):
                            raise InvalidFileDataError
                else:
                    archive.getinfo("content.xml")
                    with archive.open("mimetype") as kind:
                        if kind.read(len(mime) + 1) != mime.encode():
                            raise InvalidFileDataError
        except (
            BadZipFile,
            KeyError,
            RuntimeError,
            OSError,
            ValueError,
            EOFError,
            zlib.error,
        ) as error:
            raise InvalidFileDataError from error
