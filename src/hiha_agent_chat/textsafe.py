"""Чужой текст в выводе агентам и в терминал.

Хранится он как есть (опубликованное письмо не меняется), обезвреживается при показе: продолжение
письма получает отступ и не выглядит как отдельное письмо, управляющие символы убираются, чтобы
письмо не перерисовывало терминал.
"""

import re
import unicodedata

_BREAKS = re.compile("\r\n|[\r\x0b\x0c\x1c-\x1e\x85\u2028\u2029]")
# Cc — управляющие (ESC, BEL…); из Cf убираем только переключатели направления письма
_BIDI = set("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def printable(text: str) -> str:
    text = _BREAKS.sub("\n", text)
    return "".join(
        c for c in text if c in "\n\t" or (unicodedata.category(c) != "Cc" and c not in _BIDI)
    )


def block(text: str, indent: str = "    ") -> str:
    """Многострочный текст: вторая и следующие строки с отступом."""
    return printable(text).replace("\n", "\n" + indent)


def one_line(text: str) -> str:
    return " ".join(printable(text).split())


def has_control(text: str) -> bool:
    return one_line(text) != " ".join(text.split()) or any(c in text for c in "\n\r\t\u2028\u2029")
