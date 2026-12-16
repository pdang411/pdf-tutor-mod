NEXT_COMMANDS = frozenset(
    {
        "next question",
        "next",
        "skip",
        "skip question",
        "go next",
        "move on",
        "continue",
        "next one",
    }
)


def is_next_command(text: str) -> bool:
    return text.lower().strip().rstrip(".?!") in NEXT_COMMANDS
