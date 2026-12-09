"""Vehicle facts fixed by the brief. Every gallon and money formula relies on these exact
values, so they are constants rather than settings."""

MAX_RANGE_MILES = 500
MILES_PER_GALLON = 10

# Distances inside the optimizer are integer hundredths of a mile, so comparisons are exact.
HUNDREDTHS_PER_MILE = 100
TANK_CAPACITY = MAX_RANGE_MILES * HUNDREDTHS_PER_MILE
