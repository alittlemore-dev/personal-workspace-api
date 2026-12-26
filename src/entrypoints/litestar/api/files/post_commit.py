from functools import partial

from core.files.clients import PrivateFileObjectCleaner
from infra.post_commit_actions import PostCommitActions


def register_private_object_cleanup(
    *,
    object_names: tuple[str, ...],
    object_cleaner: PrivateFileObjectCleaner,
    post_commit_actions: PostCommitActions,
) -> None:
    if not object_names:
        return
    post_commit_actions.add(
        action=partial(
            object_cleaner.cleanup_objects,
            object_names=object_names,
        ),
    )
