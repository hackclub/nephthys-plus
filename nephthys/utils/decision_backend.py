from nephthys.utils.env import env

BACKENDS = ("local", "jev")


async def get_decision_backend() -> str:
    return env.decision_backend if env.decision_backend in BACKENDS else "jev"
