"""Region codes. The service covers the 50 states and DC; territories are out of scope."""

import unicodedata

US_STATE_CODES = frozenset(
    {
        "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI", "ID", "IL", "IN",
        "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH",
        "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT",
        "VT", "VA", "WA", "WV", "WI", "WY",
    }
)  # fmt: skip

CANADIAN_PROVINCE_CODES = frozenset(
    {"AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT"}
)

US_TERRITORY_CODES = frozenset({"PR", "GU", "VI", "AS", "MP"})

# Names are stored folded (see fold_region) so typed variants match.
US_STATE_NAMES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "district of columbia": "DC",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL",
    "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY", "louisiana": "LA",
    "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR",
    "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC", "south dakota": "SD",
    "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA",
    "washington": "WA", "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
}  # fmt: skip

US_TERRITORY_NAMES = frozenset(
    {
        "puerto rico", "guam", "virgin islands", "us virgin islands",
        "united states virgin islands", "american samoa", "northern mariana islands",
    }
)  # fmt: skip

CANADIAN_PROVINCE_NAMES = frozenset(
    {
        "alberta", "british columbia", "manitoba", "new brunswick", "newfoundland",
        "newfoundland and labrador", "nova scotia", "northwest territories", "nunavut",
        "ontario", "prince edward island", "quebec", "saskatchewan", "yukon",
    }
)  # fmt: skip

# Mexican states by name or ISO 3166-2 code. Their two-letter abbreviations are never matched:
# several (CO, MI, MO) are also US state codes.
MEXICAN_STATE_NAMES = frozenset(
    {
        "aguascalientes", "baja california", "baja california sur", "campeche", "chiapas",
        "chihuahua", "ciudad de mexico", "mexico city", "coahuila", "coahuila de zaragoza",
        "colima", "durango", "guanajuato", "guerrero", "hidalgo", "jalisco", "estado de mexico",
        "michoacan", "michoacan de ocampo", "morelos", "nayarit", "nuevo leon", "oaxaca",
        "puebla", "queretaro", "quintana roo", "san luis potosi", "sinaloa", "sonora", "tabasco",
        "tamaulipas", "tlaxcala", "veracruz", "veracruz de ignacio de la llave", "yucatan",
        "zacatecas",
    }
)  # fmt: skip
MEXICAN_STATE_CODES = frozenset(
    {
        "agu", "bcn", "bcs", "cam", "chp", "chh", "cmx", "coa", "col", "dur", "gua", "gro",
        "hid", "jal", "mex", "mic", "mor", "nay", "nle", "oax", "pue", "que", "roo", "slp",
        "sin", "son", "tab", "tam", "tla", "ver", "yuc", "zac",
    }
)  # fmt: skip

FOREIGN_COUNTRY_NAMES = frozenset({"canada", "can", "mexico", "mex", "united mexican states"})

_FOLD_DROPPED = str.maketrans("", "", ".")


def fold_region(text: str) -> str:
    """Lower case, no accents or periods, single spaces: "U.S. Virgin Islands" and
    "us virgin islands" fold alike, as do "Querétaro" and "Queretaro"."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return " ".join(ascii_text.translate(_FOLD_DROPPED).casefold().split())
