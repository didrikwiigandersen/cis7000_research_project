Implement csvstats.py. `column_stats(path)` must read a CSV file with a header and return a dict
mapping each *numeric* column name to {"mean", "median", "min", "max"} (floats). Columns with any
non-numeric value are skipped. Running `python csvstats.py file.csv` must print that dict as JSON.
Make the tests in tests/ pass.
