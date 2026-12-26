from dishka import Provider, Scope, provide

from core.files.clients import (
    PrivateFileClient,
    PrivateFileObjectCleaner,
    PrivateFileRollbackRegistrar,
)
from infra.config.constants import constants
from infra.post_commit_actions import RollbackActions
from infra.private_file_actions import RequestPrivateFileRollbackRegistrar
from infra.s3.clients import S3ClientBundle, S3PrivateFileClient


class PrivateFilesProvider(Provider):
    @provide(scope=Scope.APP)
    def provide_private_file_client(
        self,
        s3_clients: S3ClientBundle,
    ) -> PrivateFileClient:
        return S3PrivateFileClient(
            internal_client=s3_clients.internal,
            bucket_name=constants.minio_buckets.knowledge_private,
            stream_chunk_size_bytes=constants.files.stream_chunk_size_bytes,
        )

    @provide(scope=Scope.APP)
    def provide_private_file_object_cleaner(
        self,
        client: PrivateFileClient,
    ) -> PrivateFileObjectCleaner:
        return client

    @provide(scope=Scope.REQUEST)
    def provide_private_file_rollback_registrar(
        self,
        object_cleaner: PrivateFileObjectCleaner,
        rollback_actions: RollbackActions,
    ) -> PrivateFileRollbackRegistrar:
        return RequestPrivateFileRollbackRegistrar(
            object_cleaner=object_cleaner,
            rollback_actions=rollback_actions,
        )
