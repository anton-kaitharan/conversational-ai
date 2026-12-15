"""Normalize decorative emoji and typography for spoken output."""

import re

_EMOJI = re.compile(
    r"(?:[\U0001F1E6-\U0001F1FF]{2}|[0-9#*]\ufe0f?\u20e3|"
    r"[\U0001F000-\U0001FAFF\u2600-\u27bf][\ufe0e\ufe0f]?[\U0001F3FB-\U0001F3FF]?"
    r"(?:\u200d[\U0001F000-\U0001FAFF\u2600-\u27bf][\ufe0e\ufe0f]?[\U0001F3FB-\U0001F3FF]?)*"
    r"[\U000E0020-\U000E007F]*)"
)
_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})


def normalize_speech(text: str) -> str:
    normalized = " ".join(_EMOJI.sub(" ", text).translate(_QUOTES).split())
    return re.sub(r"\s+([,.!?;:])", r"\1", normalized)
