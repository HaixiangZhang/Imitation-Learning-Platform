from ..base import PolicyPlugin


class Plugin(PolicyPlugin):
    def train(self, c):
        from .trainer import train
        train(c)

    def runtime(self, c):
        from .runtime import load_runtime
        return load_runtime(c)
