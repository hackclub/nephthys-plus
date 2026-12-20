import re

REASONING_END = re.compile(r"</(?:think|thinking|thought|reasoning)\s*>", re.I)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def clean_title(title: str | None) -> str | None:
    if not title:
        return None
    title = str(REASONING_END.split(title)[-1]).strip().split("\n")[-1]
    return EMAIL.sub("[email]", title) or None
