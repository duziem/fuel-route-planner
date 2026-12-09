"""Failures of the application layer that are not domain rules."""


class ServiceNotReadyError(Exception):
    """Reference data is not available yet (not loaded, or the database is unreachable)."""

    def __init__(self) -> None:
        super().__init__("Station data is not loaded.")
