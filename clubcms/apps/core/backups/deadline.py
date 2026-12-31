"""How long a copy may take."""

from time import monotonic

from apps.core.backups.problems import BackupError, Problem


class Deadline:
    """Without ``seconds`` there is no limit, as from the command line."""

    def __init__(self, seconds=None):
        self.end = None if seconds is None else monotonic() + seconds

    @property
    def left(self):
        """Seconds for a program, or None."""
        return None if self.end is None else max(1, self.end - monotonic())

    def check(self):
        if self.end is not None and monotonic() > self.end:
            raise BackupError(Problem.SLOW)

    def over(self, chunks):
        for chunk in chunks:
            self.check()
            yield chunk
