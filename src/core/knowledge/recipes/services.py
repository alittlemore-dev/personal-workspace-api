import hashlib
from dataclasses import dataclass

from core.files.clients import PrivateFileRollbackRegistrar
from core.generators import HexUuidIdGenerator
from core.knowledge.exceptions import KnowledgeConflictError
from core.knowledge.files.enums import KnowledgeFileKind, KnowledgeFileProcessing
from core.knowledge.files.schemas import KnowledgeFileUploadParams
from core.knowledge.files.services import KnowledgeFileCrudService
from core.knowledge.files.storages import KnowledgeFilesStorage
from core.knowledge.recipes.schemas import CreateRecipeParams, RecipeData, UpdateRecipeParams


@dataclass(kw_only=True, slots=True, frozen=True)
class RecipePhotosService:
    file_service: KnowledgeFileCrudService
    file_storage: KnowledgeFilesStorage
    id_generator: HexUuidIdGenerator
    rollback_registrar: PrivateFileRollbackRegistrar

    async def upload(
        self,
        item_id: str,
        params: CreateRecipeParams | UpdateRecipeParams,
        data: RecipeData,
    ) -> RecipeData:
        if not params.photos:
            return data
        uploaded = {}
        for index, photo in enumerate(params.photos):
            file = await self.file_service.create_file(
                params=KnowledgeFileUploadParams(
                    id=self.id_generator.get_next(),
                    item_id=item_id,
                    author_username=params.actor.author_username,
                    kind=KnowledgeFileKind.ATTACHMENT,
                    name=photo.name,
                    original_name=photo.name,
                    mime_type=photo.mime_type,
                    content=photo.content,
                ),
                processing=KnowledgeFileProcessing.NORMALIZED_RASTER_IMAGE,
                now=params.now,
                rollback_registrar=self.rollback_registrar,
            )
            uploaded[f"upload:{index}"] = file.id
        return data.resolve_photos(uploaded)

    async def verify_retry(
        self,
        params: UpdateRecipeParams,
        data: RecipeData,
        previous: RecipeData,
    ) -> None:
        if params.photos:
            files = await self.file_storage.list_item_files(
                item_id=params.recipe_id,
                author_username=params.actor.author_username,
            )
            hashes = {file.id: file.original_sha256 for file in files}
            expected = previous.photo_positions
            positions = {photo: pos for pos, photo in data.photo_positions.items()}
            uploaded = {}
            for i, photo in enumerate(params.photos):
                token = f"upload:{i}"
                existing = expected.get(positions[token])
                if (
                    not existing
                    or hashes.get(existing) != hashlib.sha256(photo.content).hexdigest()
                ):
                    raise KnowledgeConflictError
                uploaded[token] = existing
            data = data.resolve_photos(uploaded)
        if data != previous:
            raise KnowledgeConflictError

    async def remove_replaced(
        self,
        params: UpdateRecipeParams,
        data: RecipeData,
        previous: RecipeData,
    ) -> tuple[str, ...]:
        removed = set(previous.photo_ids) - set(data.photo_ids)
        if not removed:
            return ()
        files = await self.file_storage.list_item_files(
            item_id=params.recipe_id,
            author_username=params.actor.author_username,
        )
        return await self.file_service.delete_files(files=[f for f in files if f.id in removed])
