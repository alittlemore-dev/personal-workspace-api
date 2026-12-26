from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from io import BytesIO

from core.files.schemas import FileUploadResult


class FileClient(ABC):
    @abstractmethod
    async def ensure_namespace_exists(self, namespace: str) -> None:
        raise NotImplementedError

    @abstractmethod
    async def upload_file(
        self,
        file_data: BytesIO,
        object_name: str,
        namespace: str,
        content_type: str,
    ) -> FileUploadResult:
        raise NotImplementedError

    @abstractmethod
    async def delete_file(self, object_name: str, namespace: str) -> None:
        raise NotImplementedError

    @abstractmethod
    async def download_file(self, object_name: str, namespace: str) -> bytes:
        raise NotImplementedError

    @abstractmethod
    async def init_storage(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def get_access_url(self, object_name: str, namespace: str) -> str:
        raise NotImplementedError


class PrivateFileObjectCleaner(ABC):
    @abstractmethod
    async def cleanup_objects(self, *, object_names: tuple[str, ...]) -> None:
        raise NotImplementedError


class PrivateFileClient(PrivateFileObjectCleaner):
    @abstractmethod
    async def upload_file(
        self,
        *,
        content: bytes,
        object_name: str,
        content_type: str,
    ) -> None:
        raise NotImplementedError

    @abstractmethod
    def stream_file(self, *, object_name: str) -> AsyncIterator[bytes]:
        raise NotImplementedError

    @abstractmethod
    async def init_storage(self) -> None:
        raise NotImplementedError


class PrivateFileRollbackRegistrar(ABC):
    @abstractmethod
    def register_new_object(self, *, object_name: str) -> None:
        raise NotImplementedError
