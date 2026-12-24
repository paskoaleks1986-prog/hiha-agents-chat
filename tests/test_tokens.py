from hiha_agent_chat.tokens import estimate_tokens


def test_estimate_tokens() -> None:
    assert estimate_tokens("a") == 1  # не меньше одного
    assert estimate_tokens("a" * 40) == 10  # латиница: 4 символа на токен
    assert estimate_tokens("я" * 40) == 20  # кириллица плотнее: 2 символа на токен
    assert estimate_tokens("привет world") > estimate_tokens("hello world")
