"""Checks for journey transitions: pairs mode unchanged, steps mode acyclic.

Run in the API container:  docker compose exec api python -m scripts.check_journey
The fixture part needs no database; the live part uses analytics.events if present.
"""
from collections import defaultdict

import pandas as pd

from app.analytics import journey, journey_edges


def is_acyclic(links: list[dict]) -> bool:
    graph, indegree = defaultdict(list), defaultdict(int)
    for link in links:
        graph[link["source"]].append(link["target"])
        indegree[link["target"]] += 1
        indegree.setdefault(link["source"], 0)
    ready = [n for n, d in indegree.items() if d == 0]
    seen = 0
    while ready:
        node = ready.pop()
        seen += 1
        for nxt in graph[node]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
    return seen == len(indegree)


def fixture() -> pd.DataFrame:
    # s1 loops cart -> product -> cart; s2 refreshes a product page (repeat collapsed).
    rows = [("s1", e) for e in ["page_view", "view_product", "add_to_cart", "view_product", "add_to_cart",
                                "begin_checkout", "purchase"]]
    rows += [("s2", e) for e in ["page_view", "view_product", "view_product", "add_to_cart"]]
    return pd.DataFrame(rows, columns=["session_id", "event_name"])


def main() -> None:
    df = fixture()
    pairs = {(l["source"], l["target"]): l["count"] for l in journey_edges(df, top=100)}
    assert pairs[("page_view", "view_product")] == 2
    assert pairs[("view_product", "add_to_cart")] == 3
    assert pairs[("add_to_cart", "view_product")] == 1
    assert ("view_product", "view_product") not in pairs
    assert not is_acyclic([{"source": s, "target": t} for s, t in pairs])
    print("PASS: pairs mode counts consecutive transitions and keeps the cart <-> product loop")

    steps = journey_edges(df, top=100, mode="steps", depth=5)
    step_pairs = {(l["source"], l["target"]): l["count"] for l in steps}
    assert step_pairs[("1 · page_view", "2 · view_product")] == 2
    assert step_pairs[("2 · view_product", "3 · add_to_cart")] == 2
    assert step_pairs[("3 · add_to_cart", "4 · view_product")] == 1
    assert step_pairs[("4 · view_product", "5 · add_to_cart")] == 1
    assert all(int(t.split(" · ")[0]) == int(s.split(" · ")[0]) + 1 for s, t in step_pairs)
    assert max(int(t.split(" · ")[0]) for _, t in step_pairs) == 5
    assert is_acyclic(steps)
    print("PASS: steps mode numbers positions, stops at depth and is acyclic")

    for depth in (3, 5, 7):
        live = journey(top=100, mode="steps", depth=depth)
        assert is_acyclic(live), f"cycle at depth {depth}"
    live_pairs = journey(top=25)
    print(f"PASS: live data steps mode acyclic for depth 3/5/7 ({len(live)} links at depth 7);",
          f"pairs mode returns {len(live_pairs)} links")


if __name__ == "__main__":
    main()
