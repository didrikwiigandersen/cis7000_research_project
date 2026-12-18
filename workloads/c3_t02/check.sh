#!/bin/bash
# Pass = the example is fixed and the shortest-path + flow + traversal tests pass.
set -e; cd "$1"; export PYTHONPATH="$1"
python3 - <<'PY'
import networkx as nx
G = nx.DiGraph(); G.add_weighted_edges_from([("a","b",10), ("a","c",1), ("c","b",1)])
assert nx.dijkstra_path(G, "a", "b") == ["a", "c", "b"]
assert nx.dijkstra_path_length(G, "a", "b") == 2
PY
python3 -m pytest -q -p no:cacheprovider -n "$(nproc)" networkx/algorithms/shortest_paths \
    networkx/algorithms/flow networkx/algorithms/traversal >/dev/null
