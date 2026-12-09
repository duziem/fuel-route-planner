"""Place-name keys shared by the reference-data build, the loader and the place lookup.

Every spelling of a place that people or data sources use ("St. Louis", "Saint Louis",
"ST LOUIS", "Mc Calla" / "McCalla", "Cañon City" / "Canon City") must reduce to one key.
Standard library only: the build script imports this module outside Django.
"""

import re
import unicodedata

# Apostrophes join ("Lee's" is "lees", not "lee s" = "lee south"); periods separate words
# ("St.Louis" is "st louis").
_DROPPED = re.compile(r"['`]")
_SEPARATORS = re.compile(r"[^a-z0-9]+")
_ABBREVIATIONS = {
    "st": "saint",
    "ste": "sainte",
    "ft": "fort",
    "mt": "mount",
    "mtn": "mountain",
    "pt": "point",
    "twp": "township",
    "n": "north",
    "s": "south",
    "e": "east",
    "w": "west",
}
# Words people and the price list append to a place name that the gazetteers leave out
# ("New York City", "Jim Thorpe Borough").
_PLACE_TYPES = frozenset({"city", "town", "village", "borough"})


def place_key(name: str) -> str:
    """The lookup key for a place name: accents, case, punctuation and spacing removed and
    common abbreviations expanded."""
    return "".join(_words(name))


def lookup_keys(name: str) -> tuple[str, ...]:
    """Keys to try in order: the full name, then the name without a trailing place type."""
    words = _words(name)
    if not words:
        return ()
    keys = ["".join(words)]
    if len(words) > 1 and words[-1] in _PLACE_TYPES:
        keys.append("".join(words[:-1]))
    return tuple(keys)


def _words(name: str) -> list[str]:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    text = _DROPPED.sub("", ascii_name.lower().replace("&", " and "))
    return [_ABBREVIATIONS.get(word, word) for word in _SEPARATORS.sub(" ", text).split()]
