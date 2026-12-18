import pytest
from roman import to_roman, from_roman

def test_known():
    assert to_roman(1994) == "MCMXCIV" and to_roman(3999) == "MMMCMXCIX" and to_roman(4) == "IV"
    assert from_roman("MCMXCIV") == 1994

def test_roundtrip():
    for n in range(1, 4000):
        assert from_roman(to_roman(n)) == n

@pytest.mark.parametrize("n", [0, 4000, -1])
def test_range(n):
    with pytest.raises(ValueError):
        to_roman(n)

@pytest.mark.parametrize("s", ["IIII", "VV", "IC", "", "ABC"])
def test_invalid(s):
    with pytest.raises(ValueError):
        from_roman(s)
