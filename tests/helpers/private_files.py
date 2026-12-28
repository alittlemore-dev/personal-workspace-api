from collections.abc import AsyncIterator

from core.files.clients import PrivateFileClient


class PrivateBucket(PrivateFileClient):
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    async def init_storage(self) -> None:
        pass

    async def upload_file(self, *, content: bytes, object_name: str, content_type: str) -> None:
        self.objects[object_name] = content

    async def stream_file(self, *, object_name: str) -> AsyncIterator[bytes]:
        yield self.objects[object_name]

    async def cleanup_objects(self, *, object_names: tuple[str, ...]) -> None:
        for name in object_names:
            del self.objects[name]
