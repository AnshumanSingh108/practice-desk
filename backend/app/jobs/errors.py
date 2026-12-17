class PermanentError(Exception):
    """Retrying cannot help (corrupt file, too many pages). Fails the job at once."""


class TransientError(Exception):
    """Might work next time (timeout, dependency blip). Retried with backoff up to max_attempts."""
