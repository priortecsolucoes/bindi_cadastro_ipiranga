"""Comparação de textos entre o Portal Bindi Log e a Ipiranga."""

import unicodedata


def normalize_text(text: str) -> str:
    """Maiúsculas, sem acentos e com espaços simples: "João  da Silva" -> "JOAO DA SILVA".
    O Portal Bindi Log e a Ipiranga nem sempre escrevem os nomes do mesmo jeito."""
    without_accents = "".join(
        char for char in unicodedata.normalize("NFKD", text or "") if not unicodedata.combining(char)
    )
    return " ".join(without_accents.upper().split())
