from django.db import models


class GeocodeSource(models.TextChoices):
    CENSUS = "census"
    GEONAMES = "geonames"
    MANUAL = "manual"


class Place(models.Model):
    """A US place name, for offline geocoding of station cities and typed locations."""

    name_key = models.CharField(max_length=255)
    state = models.CharField(max_length=2)
    display_name = models.CharField(max_length=255)
    lat = models.FloatField()
    lng = models.FloatField()
    rank = models.BigIntegerField()
    source = models.CharField(max_length=10, choices=GeocodeSource)

    class Meta:
        constraints = [  # noqa: RUF012 - Django reads Meta options as plain class attributes
            models.UniqueConstraint(fields=["name_key", "state"], name="place_unique_key_state")
        ]

    def __str__(self) -> str:
        return f"{self.display_name}, {self.state}"


class Station(models.Model):
    """A truck stop from the price list, located at its city's coordinates."""

    id = models.PositiveIntegerField(primary_key=True)  # OPIS truck stop id
    name = models.CharField(max_length=255)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=255)
    state = models.CharField(max_length=2)
    lat = models.FloatField()
    lng = models.FloatField()
    price = models.DecimalField(max_digits=12, decimal_places=8)
    geocode_source = models.CharField(max_length=10, choices=GeocodeSource)

    def __str__(self) -> str:
        return f"{self.name} ({self.id})"
