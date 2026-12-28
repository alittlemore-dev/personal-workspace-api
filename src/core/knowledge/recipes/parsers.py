import re
import unicodedata
from fractions import Fraction

from core.knowledge.recipes.schemas import RecipeIngredient


class IngredientParser:
    number = r"(?:\d{1,9}\s+)?\d{1,9}/\d{1,9}|\d{1,9}(?:[.,]\d{1,9})?|[¼½¾⅓⅔⅛⅜⅝⅞]"
    amount = re.compile(
        rf"(?<![\d/.,])(?:от\s+|from\s+)?(?P<low>{number})(?![\d/])"
        rf"(?:\s*(?:до|to|[-–—])\s*(?P<high>{number})(?![\d/]))?"
        r"\s*(?P<unit>ст\.?\s*л|ч\.?\s*л|кг|мг|г|гр|мл|л|шт|стакан(?:а|ов)?|"
        r"kg|mg|g|ml|l|tsp|tbsp|cups?|oz|lb)?(?!\w)\.?",
        re.IGNORECASE,
    )
    to_taste = re.compile(r"\b(?:по вкусу|to taste)\b", re.IGNORECASE)

    @classmethod
    def parse(cls, original: str) -> RecipeIngredient:
        line, _, note = original.partition(", ")
        match = cls.amount.search(line)
        low = high = unit = ""
        product = line.strip()
        if match:
            try:
                low = cls.quantity(match["low"])
                high = cls.quantity(match["high"]) if match["high"] else ""
            except ValueError, ZeroDivisionError:
                low = high = ""
            else:
                unit = (match["unit"] or "").strip()
                product = (line[: match.start()] + " " + line[match.end() :]).strip(" -–—,")
        elif taste := cls.to_taste.search(line):
            product = (line[: taste.start()] + line[taste.end() :]).strip(" -–—,")
            note = ", ".join(filter(None, [taste[0], note]))
        return RecipeIngredient(
            original=original,
            product=product,
            quantity=low,
            upper_quantity=high,
            unit=unit,
            note=note,
        )

    @staticmethod
    def quantity(value: str) -> str:
        normalized = unicodedata.normalize("NFKC", value).replace("⁄", "/").replace(",", ".")
        return str(sum(Fraction(part) for part in normalized.split()))
