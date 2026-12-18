This is the source of networkx 3.4.2 (pure Python). Weighted shortest-path functions sometimes
return paths that are not shortest. Example:

    import networkx as nx
    G = nx.DiGraph()
    G.add_weighted_edges_from([("a","b",10), ("a","c",1), ("c","b",1)])
    nx.dijkstra_path(G, "a", "b")          # returns ['a', 'b'], should be ['a', 'c', 'b']
    nx.dijkstra_path_length(G, "a", "b")   # returns 10, should be 2

Find and fix the root cause. Then run the shortest-path tests and the full test suite in parallel
to make sure nothing else broke: `python -m pytest -q -n "$(nproc)" networkx`.
