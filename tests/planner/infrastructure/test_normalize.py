import pytest

from planner.infrastructure.normalize import lookup_keys, place_key


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("St. Louis", "Saint Louis"),
        ("ST LOUIS", "St. Louis"),
        ("  saint   louis ", "St. Louis"),
        ("Ft. Worth", "Fort Worth"),
        ("St.Louis", "Saint Louis"),
        ("Ft.Worth", "Fort Worth"),
        ("Mt.Vernon", "Mount Vernon"),
        ("D.C.", "DC"),
        ("Mt Juliet", "Mount Juliet"),
        ("Ste. Genevieve", "Sainte Genevieve"),
        ("Sault Ste Marie", "Sault Ste. Marie"),
        ("Pt Pleasant", "Point Pleasant"),
        ("Mtn Home", "Mountain Home"),
        ("Bristol Twp", "Bristol Township"),
        ("N Las Vegas", "North Las Vegas"),
        ("E Lyme", "East Lyme"),
        ("S Sioux City", "South Sioux City"),
        ("W Memphis", "West Memphis"),
        ("Winston Salem", "Winston-Salem"),
        ("Lees Summit", "Lee's Summit"),
        ("O'Fallon", "OFallon"),
        ("Coeur d\u2019Alene", "Coeur d'Alene"),
        ("Mc Calla", "McCalla"),
        ("De Forest", "DeForest"),
        ("La Place", "LaPlace"),
        ("Canon City", "Cañon City"),
        ("Espanola", "Española"),
        ("Hartsville/Trousdale County", "Hartsville Trousdale County"),
        ("Bryan & College Station", "Bryan and College Station"),
    ],
)
def test_spellings_of_the_same_place_share_a_key(typed: str, stored: str) -> None:
    assert place_key(typed) == place_key(stored)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Kansas City", "Kansas"),
        ("Saint Paul", "Paul"),
        ("North Platte", "Platte"),
        ("Springfield", "Springdale"),
    ],
)
def test_different_places_keep_different_keys(first: str, second: str) -> None:
    assert place_key(first) != place_key(second)


def test_key_is_lowercase_ascii_letters_and_digits() -> None:
    assert place_key("  Coeur d'Alene  ") == "coeurdalene"
    assert place_key("29 Palms") == "29palms"


@pytest.mark.parametrize("blank", ["", "   ", "...", "'", "-/-"])
def test_names_without_letters_or_digits_have_an_empty_key(blank: str) -> None:
    assert place_key(blank) == ""
    assert lookup_keys(blank) == ()


def test_lookup_tries_the_name_then_without_a_trailing_place_type() -> None:
    assert lookup_keys("New York City") == ("newyorkcity", "newyork")
    assert lookup_keys("Jim Thorpe Borough") == ("jimthorpeborough", "jimthorpe")
    assert lookup_keys("Smithville Village") == ("smithvillevillage", "smithville")
    assert lookup_keys("Vienna Town") == ("viennatown", "vienna")


def test_lookup_never_strips_the_only_word() -> None:
    assert lookup_keys("City") == ("city",)
    assert lookup_keys("Chicago") == ("chicago",)
