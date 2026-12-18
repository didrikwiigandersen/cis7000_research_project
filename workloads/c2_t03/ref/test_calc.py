import pytest, inspect
import calc
from calc import evaluate

def test_precedence():
    assert evaluate("2 + 3 * 4") == 14.0
    assert evaluate("(2 + 3) * 4") == 20.0

def test_unary_and_decimals():
    assert evaluate("-3 + 5") == 2.0
    assert evaluate("-(1.5 * 2)") == -3.0
    assert evaluate("10 / 4") == 2.5

def test_nested():
    assert evaluate("((1+2)*(3+4))/7") == 3.0

@pytest.mark.parametrize("bad", ["", "1 +", "(1 + 2", "2 * * 3", "abc"])
def test_errors(bad):
    with pytest.raises(ValueError):
        evaluate(bad)

def test_no_eval():
    src = inspect.getsource(calc)
    assert "eval(" not in src.replace("evaluate(", "") and "exec(" not in src
