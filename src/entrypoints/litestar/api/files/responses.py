from collections.abc import AsyncIterator
from urllib.parse import quote

from litestar.response import Stream

from infra.config.constants import constants


def private_download(content: AsyncIterator[bytes], filename: str) -> Stream:
    safe_ascii_name = (
        "".join(
            character
            if character.isascii() and (character.isalnum() or character in " ._-")
            else "_"
            for character in filename
        ).strip()
        or "download"
    )
    content_disposition = (
        f"attachment; filename=\"{safe_ascii_name}\"; filename*=UTF-8''{quote(filename, safe='')}"
    )
    return Stream(
        content,
        media_type="application/octet-stream",
        headers={
            constants.private_response.content_disposition_header_name: content_disposition,
            constants.private_response.content_type_options_header_name: (
                constants.private_response.content_type_options_header_value
            ),
            constants.private_response.cache_control_header_name: (
                constants.private_response.no_store_header_value
            ),
        },
    )
