from enum import StrEnum


class RecipeAction(StrEnum):
    CREATED = "created"
    EDITED = "edited"
    CONFIRMED = "confirmed"
    FAVORITED = "favorited"
    UNFAVORITED = "unfavorited"
