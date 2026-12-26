from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from core.files.enums import FilePurpose
from core.files.schemas import FileRule, FileRules
from core.finance.attachments.schemas import FinanceAttachmentConfig
from core.finance.schemas import FinanceReceiptLimits


class VaultConstants:
    recent_limit: int = 8
    activity_period_days: int = 30


class PathConstants:
    src_dir: Path = Path(__file__).resolve().parent.parent.parent
    root_dir: Path = src_dir.parent
    backend_env_file: Path = root_dir / ".env"
    repository_env_file: Path = root_dir.parent / ".env"
    env_file: Path = backend_env_file if backend_env_file.exists() else repository_env_file
    infra_dir: Path = src_dir / "infra"
    alembic_dir: Path = infra_dir / "postgresql" / "alembic"


class MinioBucketNamesConstants:
    media: Literal["media"] = "media"
    knowledge_private: Literal["knowledge-private"] = "knowledge-private"
    resume_private: Literal["resume-private"] = "resume-private"


class ValkeyDatabaseConstants:
    response_cache: int = 0
    taskiq_broker: int = 3
    taskiq_results: int = 4


class ValkeyNamespaceConstants:
    cache_warm_operations: str = "CACHE_WARM_OPERATIONS"
    framework: str = "LITESTAR"


class ValkeyConstants:
    databases: ValkeyDatabaseConstants = ValkeyDatabaseConstants()
    namespaces: ValkeyNamespaceConstants = ValkeyNamespaceConstants()
    missing_ttl_seconds: int = -2
    non_expiring_ttl_seconds: int = -1


class ResponseCacheConstants:
    store_name: Literal["litestar_cache"] = "litestar_cache"
    domain_key_separator: Literal[":"] = ":"
    default_ttl_seconds: int = 86_400
    status_scan_batch_size: int = 200
    json_content_type_header_name: bytes = b"content-type"
    json_content_type_header_value: bytes = b"application/json"


class TaskiqConstants:
    send_finance_notifications_task_name: str = "send_finance_notifications"
    prune_finance_notifications_task_name: str = "prune_finance_notifications"
    queue_name: Literal["personal_workspace_background"] = "personal_workspace_background"
    consumer_group_name: Literal["personal_workspace_background"] = "personal_workspace_background"
    result_prefix: Literal["personal_workspace_taskiq_results"] = (
        "personal_workspace_taskiq_results"
    )
    cache_warm_all_task_name: Literal["cache_warm_all"] = "cache_warm_all"
    cache_warm_domain_task_name: Literal["cache_warm_domain"] = "cache_warm_domain"
    manual_cache_warm_task_name: Literal["manual_cache_warm"] = "manual_cache_warm"
    cache_warm_operation_key_prefix: Literal["operation"] = "operation"
    cache_warm_latest_operation_key: Literal["latest"] = "latest"
    file_orphan_prune_task_name: Literal["file_orphan_prune"] = "file_orphan_prune"
    plan_reminders_task_name: Literal["plan_reminders"] = "plan_reminders"
    send_reminders_task_name: Literal["send_reminders"] = "send_reminders"
    prune_reminders_task_name: Literal["prune_reminders"] = "prune_reminders"
    sync_finance_rates_task_name: Literal["sync_finance_rates"] = "sync_finance_rates"


class TelegramConstants:
    delivery_lease_key_prefix: str = "telegram:delivery:"
    delivery_lease_ttl_seconds: int = 90
    delivery_lease_refresh_seconds: int = 15
    delivery_lease_retry_seconds: int = 5
    polling_timeout_seconds: int = 20
    allowed_updates: tuple[str, ...] = ("message", "callback_query")
    runtime_status_key_prefix: str = "telegram:runtime:"
    runtime_status_ttl_seconds: int = 90
    connection_timeout_seconds: int = 10
    connection_retry_seconds: int = 30
    connection_check_seconds: int = 30
    proxy_cooldown_seconds: int = 30
    runtime_store_timeout_seconds: int = 3
    redemption_attempt_limit: int = 10
    redemption_attempt_window_seconds: int = 900
    invitation_limit_per_hour: int = 5
    connection_limit_per_workspace: int = 20
    reminder_scan_interval_seconds: int = 60
    reminder_retry_interval_seconds: int = 900
    reminder_claim_lease_seconds: int = 300
    reminder_scan_batch_size: int = 100
    reminder_max_attempts: int = 3
    reminder_prune_interval_seconds: int = 3600
    reminder_retention_days: int = 90


class FilesConstants:
    orphan_cleanup_batch_size: int = 100
    resume_photo_max_size_bytes: int = 262_144
    resume_photo_max_dimension: int = 800
    attachment_mime_types: frozenset[str] = frozenset({"*/*"})
    attachment_max_size_bytes: int = 20 * 1024 * 1024
    multipart_overhead_max_size_bytes: int = 64 * 1024
    attachment_request_max_body_size_bytes: int = (
        attachment_max_size_bytes + multipart_overhead_max_size_bytes
    )
    original_name_max_length: int = 255
    stream_chunk_size_bytes: int = 64 * 1024
    rules: FileRules = FileRules(
        values={
            FilePurpose.ATTACHMENT: FileRule(
                folder="attachments",
                allowed_mime_types=attachment_mime_types,
                max_size_bytes=attachment_max_size_bytes,
            ),
        },
    )


class FinanceConstants:
    receipt_limits: FinanceReceiptLimits = FinanceReceiptLimits(
        max_items=500,
        max_product_name_length=255,
        max_barcode_length=128,
        max_taxes=20,
        max_tax_name_length=80,
    )
    product_search_limit: int = 20
    attachment_media_types: Mapping[str, str] = MappingProxyType(
        {
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".webp": "image/webp",
            ".gif": "image/gif",
            ".pdf": "application/pdf",
            ".csv": "text/csv",
            ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ".ods": "application/vnd.oasis.opendocument.spreadsheet",
        },
    )
    attachments: FinanceAttachmentConfig = FinanceAttachmentConfig(
        namespace=MinioBucketNamesConstants.knowledge_private,
        folder="finance",
        max_size_bytes=FilesConstants.attachment_max_size_bytes,
        max_name_length=FilesConstants.original_name_max_length,
        max_files=5,
    )
    bank_of_russia_url: str = "https://www.cbr.ru/scripts/XML_daily.asp"
    http_timeout_seconds: int = 10
    sync_interval_seconds: int = 14_400
    draft_ttl_seconds: int = 1800
    event_lifetime_seconds: int = 86_400


class KnowledgeFilesConstants:
    attachment_mime_types: frozenset[str] = frozenset({"*/*"})
    photo_mime_types: frozenset[str] = frozenset(
        {"image/jpeg", "image/png", "image/webp"},
    )
    photo_max_size_bytes: int = 5 * 1024 * 1024
    photo_request_max_body_size_bytes: int = (
        photo_max_size_bytes + FilesConstants.multipart_overhead_max_size_bytes
    )
    mime_type_max_length: int = 255
    photo_max_width_px: int = 2048
    photo_max_height_px: int = 2048
    photo_max_source_pixels: int = 4096 * 4096
    photo_webp_quality: int = 82
    photo_webp_method: int = 6
    attachment_folder: str = "attachments"
    editor_image_folder: str = "editor-images"
    person_photo_folder: str = "person-photos"


class PrivateResponseConstants:
    content_disposition_header_name: Literal["Content-Disposition"] = "Content-Disposition"
    content_type_options_header_name: Literal["X-Content-Type-Options"] = "X-Content-Type-Options"
    content_type_options_header_value: Literal["nosniff"] = "nosniff"
    cache_control_header_name: Literal["Cache-Control"] = "Cache-Control"
    no_store_header_value: Literal["no-store"] = "no-store"


class RequestLoggingConstants:
    private_path_prefixes: tuple[str, ...] = ("/api/knowledge", "/api/finance/attachments")


class ResumeExportConstants:
    fonts_dir: Path = PathConstants.infra_dir / "resume_export" / "fonts"
    font_regular_path: Path = fonts_dir / "NotoSans-Regular.ttf"
    font_bold_path: Path = fonts_dir / "NotoSans-Bold.ttf"
    font_license_path: Path = fonts_dir / "OFL.txt"
    font_regular_name: Literal["NotoSans"] = "NotoSans"
    font_bold_name: Literal["NotoSans-Bold"] = "NotoSans-Bold"
    content_disposition_header_name: Literal["Content-Disposition"] = "Content-Disposition"
    pdf_media_type: Literal["application/pdf"] = "application/pdf"
    docx_media_type: Literal[
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    ] = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    pdf_extension: Literal["pdf"] = "pdf"
    docx_extension: Literal["docx"] = "docx"


class SearchConstants:
    min_trigram_fuzzy_query_length: int = 6


class ApiValidationConstants:
    short_text_max_length: int = 255
    url_max_length: int = 2_048
    email_max_length: int = 254
    resume_long_text_max_length: int = 10_000
    knowledge_description_max_length: int = 100_000
    knowledge_relationship_note_max_length: int = 10_000


class Constants:
    path: PathConstants = PathConstants()
    minio_buckets: MinioBucketNamesConstants = MinioBucketNamesConstants()
    valkey: ValkeyConstants = ValkeyConstants()
    response_cache: ResponseCacheConstants = ResponseCacheConstants()
    taskiq: TaskiqConstants = TaskiqConstants()
    finance: FinanceConstants = FinanceConstants()
    telegram: TelegramConstants = TelegramConstants()
    files: FilesConstants = FilesConstants()
    knowledge_files: KnowledgeFilesConstants = KnowledgeFilesConstants()
    vault: VaultConstants = VaultConstants()
    private_response: PrivateResponseConstants = PrivateResponseConstants()
    request_logging: RequestLoggingConstants = RequestLoggingConstants()
    resume_export: ResumeExportConstants = ResumeExportConstants()
    search: SearchConstants = SearchConstants()
    api_validation: ApiValidationConstants = ApiValidationConstants()


constants = Constants()
