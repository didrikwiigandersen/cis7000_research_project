from lru import LRUCache

def test_basic_eviction():
    c = LRUCache(2); c.put(1, 1); c.put(2, 2)
    assert c.get(1) == 1
    c.put(3, 3)
    assert c.get(2) == -1 and c.get(3) == 3

def test_update_refreshes():
    c = LRUCache(2); c.put(1, 1); c.put(2, 2); c.put(1, 10); c.put(3, 3)
    assert c.get(1) == 10 and c.get(2) == -1

def test_many():
    c = LRUCache(100)
    for i in range(1000):
        c.put(i, i * i)
    assert c.get(899) == -1 and c.get(950) == 950 * 950
