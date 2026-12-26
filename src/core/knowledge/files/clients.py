from abc import ABC, abstractmethod

from core.knowledge.files.schemas import KnowledgeFileUploadParams, ProcessedKnowledgePhoto


class KnowledgePhotoProcessor(ABC):
    @abstractmethod
    def process(self, *, params: KnowledgeFileUploadParams) -> ProcessedKnowledgePhoto:
        raise NotImplementedError
