from collections.abc import Iterable

from dishka import Provider
from dishka.integrations.litestar import LitestarProvider

from infra.ioc.prodivers.account_time_zone_provider import AccountTimeZoneProvider
from infra.ioc.prodivers.calendar_provider import CalendarProvider
from infra.ioc.prodivers.database_provider import DatabaseProvider
from infra.ioc.prodivers.events_provider import EventsProvider
from infra.ioc.prodivers.files_provider import FilesProvider
from infra.ioc.prodivers.finance_provider import FinanceProvider
from infra.ioc.prodivers.general_provider import GeneralProvider
from infra.ioc.prodivers.healthcheck_provider import HealthcheckProvider
from infra.ioc.prodivers.important_info_provider import ImportantInfoProvider
from infra.ioc.prodivers.knowledge import (
    KnowledgeDatesProvider,
    KnowledgeFilesProvider,
    KnowledgeItemsProvider,
    KnowledgePeopleProvider,
    KnowledgeRecipesProvider,
)
from infra.ioc.prodivers.notifications_provider import NotificationsProvider
from infra.ioc.prodivers.private_files_provider import PrivateFilesProvider
from infra.ioc.prodivers.response_cache_warm_provider import ResponseCacheWarmProvider
from infra.ioc.prodivers.resumes_provider import ResumesProvider
from infra.ioc.prodivers.telegram_provider import TelegramProvider
from infra.ioc.prodivers.vault_provider import VaultProvider
from infra.ioc.prodivers.wiki_links_provider import WikiLinksProvider


def get_providers() -> Iterable[Provider]:
    return (
        GeneralProvider(),
        FilesProvider(),
        PrivateFilesProvider(),
        DatabaseProvider(),
        LitestarProvider(),
        AccountTimeZoneProvider(),
        CalendarProvider(),
        EventsProvider(),
        FinanceProvider(),
        ImportantInfoProvider(),
        ResumesProvider(),
        VaultProvider(),
        TelegramProvider(),
        NotificationsProvider(),
        KnowledgeItemsProvider(),
        KnowledgeFilesProvider(),
        KnowledgeDatesProvider(),
        KnowledgePeopleProvider(),
        KnowledgeRecipesProvider(),
        WikiLinksProvider(),
        ResponseCacheWarmProvider(),
        HealthcheckProvider(),
    )
