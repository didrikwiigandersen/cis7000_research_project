import json, subprocess, sys
import csvstats

def _write(tmp_path, text):
    p = tmp_path / "d.csv"; p.write_text(text); return str(p)

def test_basic(tmp_path):
    s = csvstats.column_stats(_write(tmp_path, "a,b\n1,10\n2,20\n3,30\n"))
    assert s["a"] == {"mean": 2.0, "median": 2.0, "min": 1.0, "max": 3.0}
    assert s["b"]["mean"] == 20.0

def test_even_median_and_floats(tmp_path):
    s = csvstats.column_stats(_write(tmp_path, "x\n1.5\n2.5\n3.5\n10\n"))
    assert s["x"]["median"] == 3.0 and s["x"]["max"] == 10.0

def test_skips_non_numeric(tmp_path):
    s = csvstats.column_stats(_write(tmp_path, "name,v\nann,1\nbob,3\n"))
    assert "name" not in s and s["v"]["mean"] == 2.0

def test_cli(tmp_path):
    p = _write(tmp_path, "a\n4\n6\n")
    out = subprocess.run([sys.executable, csvstats.__file__, p], capture_output=True, text=True, check=True)
    assert json.loads(out.stdout)["a"]["mean"] == 5.0
