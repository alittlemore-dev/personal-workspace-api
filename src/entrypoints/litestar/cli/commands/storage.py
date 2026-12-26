from dishka import make_async_container

from core.files.clients import FileClient, PrivateFileClient
from infra.ioc.registry import get_providers
from infra.s3.clients import S3PrivateResumeFileClient


async def init_buckets_command() -> None:
    command_container = make_async_container(*get_providers())
    try:
        file_client = await command_container.get(FileClient)
        private_file_client = await command_container.get(PrivateFileClient)
        resume_photo_client = await command_container.get(S3PrivateResumeFileClient)
        await file_client.init_storage()
        await private_file_client.init_storage()
        await resume_photo_client.init_storage()
    finally:
        await command_container.close()
