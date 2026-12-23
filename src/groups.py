"""Group alerts that share an account close together in time, so one ring is one case."""
from collections import defaultdict
from datetime import datetime

HOURS = 24


def group_alerts(packs, hours=HOURS):
    """Join two alerts when they share a sender or receiver and are at most `hours` apart.
    Returns lists of alert ids, oldest first; the group with the highest score comes first."""
    if hours <= 0:
        raise ValueError("hours must be more than 0")
    time = {p["alert_id"]: datetime.strptime(p["transaction"]["time"], "%Y-%m-%d %H:%M") for p in packs}
    score = {p["alert_id"]: p["model"]["score"] for p in packs}
    parent = {a: a for a in time}

    def root(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    by_account = defaultdict(list)
    for p in packs:
        for account in {p["transaction"]["from"], p["transaction"]["to"]}:
            by_account[account].append(p["alert_id"])
    for ids in by_account.values():
        ids.sort(key=lambda a: time[a])
        for a, b in zip(ids, ids[1:]):
            if (time[b] - time[a]).total_seconds() <= hours * 3600:
                parent[root(a)] = root(b)

    groups = defaultdict(list)
    for a in time:
        groups[root(a)].append(a)
    groups = [sorted(g, key=lambda a: (time[a], a)) for g in groups.values()]
    return sorted(groups, key=lambda g: (-max(score[a] for a in g), g[0]))
