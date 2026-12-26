from pydantic import BaseModel, ConfigDict

from core.finance.assets.schemas import AssetMovement, AssetMovementDraft, AssetMovementRecord


class AssetDraftSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)
    value: AssetMovementDraft


class AssetRevisionSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)
    value: AssetMovementRecord

    def to_domain_schema(self, attachment_count: int) -> AssetMovement:
        return AssetMovement(
            id=self.value.id,
            request_id=self.value.request_id,
            created_at=self.value.created_at,
            draft=self.value.draft,
            rate_set_id=self.value.rate_set_id,
            transaction_id=self.value.transaction_id,
            source=self.value.source,
            changed_at=self.value.changed_at,
            version=self.value.version,
            deleted=self.value.deleted,
            attachment_count=attachment_count,
        )
