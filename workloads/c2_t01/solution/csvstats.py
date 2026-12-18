import csv, json, statistics, sys

def column_stats(path):
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    out = {}
    for col in (rows[0].keys() if rows else []):
        try:
            vals = [float(r[col]) for r in rows]
        except ValueError:
            continue
        out[col] = {"mean": statistics.mean(vals), "median": float(statistics.median(vals)),
                    "min": min(vals), "max": max(vals)}
    return out

if __name__ == "__main__":
    print(json.dumps(column_stats(sys.argv[1])))
