"""D47: the two errors every writer and the config loader share. Their own
module so a writer can raise them without importing the registry."""


class EditionConfigError(ValueError):
    """A config file that cannot be used. The message names the file."""

    def __init__(self, path, why):
        super().__init__(f"{path}: {why}")
        self.path = path


class WriterError(RuntimeError):
    """A writer could not produce card text. The channel goes stale or
    unavailable (R36); the edition still builds."""
