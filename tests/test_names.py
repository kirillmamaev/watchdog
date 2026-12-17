import pytest

from mamaev_watchdog.names import InvalidName, clean_name


def test_clean_name_tidies_spaces():
    assert clean_name("  Front   Door ") == "Front Door"


@pytest.mark.parametrize("bad", ['"Door', "'Door", "Door\\", 'Front "Door"', "it's", ""])
def test_names_that_could_confuse_the_settings_file_are_rejected(bad):
    with pytest.raises(InvalidName):
        clean_name(bad)
