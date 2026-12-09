"""Failures of the application layer that are not domain rules."""


class ServiceNotReadyError(Exception):
    """Reference data is not available yet (not loaded, or the database is unreachable)."""

    def __init__(self) -> None:
        super().__init__("Station data is not loaded.")


class UpstreamError(Exception):
    """An external service failed, or answered with something unusable."""

    def __init__(self, service: str) -> None:
        self.service = service
        super().__init__(f"The {service} service returned an unusable answer.")


class UpstreamTimeoutError(Exception):
    """An external service did not answer before the request's deadline."""

    def __init__(self, service: str) -> None:
        self.service = service
        super().__init__(f"The {service} service did not answer in time.")


class UpstreamUnavailableError(Exception):
    """An external service cannot be used now: our call budget is spent, or the provider
    rate-limited or refused us. `retry_after` is a hint in seconds when one is known."""

    def __init__(self, service: str, retry_after: int | None = None) -> None:
        self.service = service
        self.retry_after = None if retry_after is None else max(1, retry_after)
        super().__init__(f"The {service} service is not available right now.")


class GeocoderUnavailableError(Exception):
    """The fallback geocoder failed; offline forms of input still work."""

    def __init__(self) -> None:
        super().__init__("The address search is unavailable. Use 'City, ST' or 'lat,lng' instead.")
