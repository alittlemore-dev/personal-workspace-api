from litestar.openapi.spec import OpenAPIHeader, Schema
from litestar.openapi.spec.enums import OpenAPIType

from entrypoints.litestar.openapi_responses import BinaryResponseMetadata
from infra.config.constants import constants

FINANCE_CONTENT_OPENAPI_RESPONSE = BinaryResponseMetadata(
    media_types=("application/octet-stream",),
    description="Private download of the original file with an ASCII and UTF-8 filename.",
    headers={
        constants.private_response.content_disposition_header_name: OpenAPIHeader(
            description="Attachment with the original filename.",
            schema=Schema(type=OpenAPIType.STRING, examples=['attachment; filename="receipt.pdf"']),
        ),
        constants.private_response.cache_control_header_name: OpenAPIHeader(
            description="Private content must not be stored in caches.",
            schema=Schema(
                type=OpenAPIType.STRING,
                examples=[constants.private_response.no_store_header_value],
            ),
        ),
        constants.private_response.content_type_options_header_name: OpenAPIHeader(
            description="Disable MIME sniffing.",
            schema=Schema(
                type=OpenAPIType.STRING,
                examples=[constants.private_response.content_type_options_header_value],
            ),
        ),
    },
)
