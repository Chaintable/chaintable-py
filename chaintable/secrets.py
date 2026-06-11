import os

__all__ = ['get']


def get(name: str, default: str | None = None) -> str | None:
    """Return the secret `name` (an environment variable), or `default` if unset."""
    return os.environ.get(name, default)
