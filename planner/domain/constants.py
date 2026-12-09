"""Vehicle facts fixed by the brief, and the planning cost of a stop. Every gallon and money
formula relies on these exact values, so they are constants rather than settings."""

from decimal import Decimal

MAX_RANGE_MILES = 500
MILES_PER_GALLON = 10

# Distances inside the optimizer are integer hundredths of a mile, so comparisons are exact.
HUNDREDTHS_PER_MILE = 100
HUNDREDTHS_PER_GALLON = HUNDREDTHS_PER_MILE * MILES_PER_GALLON
TANK_CAPACITY = MAX_RANGE_MILES * HUNDREDTHS_PER_MILE

# Dollars charged for each fuel stop when choosing a plan, never reported as money spent:
# about 15 minutes of truck and driver time. Without it the cheapest plan splits fuel into
# many small purchases to save cents.
STOP_COST = Decimal("20.00")
