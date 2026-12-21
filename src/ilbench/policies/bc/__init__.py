from .plugin import Plugin

__all__ = ['BC', 'Plugin']


def __getattr__(name: str):
    if name == 'BC':
        from .model import BC
        return BC
    raise AttributeError(name)
