"""Money that returns to where it started, through up to three more accounts."""
from datetime import timedelta

from checking import Fact, gap, money


def check(case):
    alert, day = case.alert, timedelta(days=1)
    origins = {alert.sender: [alert]}
    for p in case.money_in(alert.sender):
        if alert.time - day <= p.time <= alert.time:
            origins.setdefault(p.sender, [p, alert])
    paths, told = [[alert]], set()
    for _ in range(3):
        longer = []
        for path in paths:
            last = path[-1]
            for p in case.money_out(last.receiver)[:200]:
                if not last.time < p.time <= last.time + day or p.receiver in {x.receiver for x in path}:
                    continue
                if p.receiver in origins and p.receiver not in told:
                    told.add(p.receiver)
                    whole = origins[p.receiver] + path[1:] + [p]
                    names = [whole[0].sender] + [x.receiver for x in whole]
                    yield Fact(f"Money went {' to '.join(names)}, ending where it started, {gap(whole[0].time, p.time)}. It began with "
                               f"{money(whole[0].amount, whole[0].currency)} and {money(p.received, p.received_currency)} came back.",
                               [x.id for x in whole], "suspicious")
                elif len(longer) < 200:
                    longer.append(path + [p])
        paths = longer
