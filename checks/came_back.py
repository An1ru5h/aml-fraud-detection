"""Money that returns to where it started, through up to three more accounts."""
from datetime import timedelta

from checking import Fact, gap, money


def tell(path):
    names = [path[0].sender] + [x.receiver for x in path]
    return Fact(f"Money went {' to '.join(names)}, ending where it started, {gap(path[0].time, path[-1].time)}. It began with "
                f"{money(path[0].amount, path[0].currency)} and {money(path[-1].received, path[-1].received_currency)} came back.",
                [x.id for x in path], "suspicious")


def closed_by(case, alert, day):
    """Is the alert itself the payment that brings the money back? Follow it backwards to see."""
    paths = [[alert]]
    for _ in range(3):
        longer = []
        for path in paths:
            for p in reversed(case.money_in(path[0].sender)[-200:]):
                if not path[0].time - day <= p.time < path[0].time or p.sender in {x.sender for x in path}:
                    continue
                if p.sender == alert.receiver:
                    yield tell([p] + path)
                    return
                if len(longer) < 200:
                    longer.append([p] + path)
        paths = longer


def check(case):
    alert, day = case.alert, timedelta(days=1)
    yield from closed_by(case, alert, day)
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
                    yield tell(whole)
                elif len(longer) < 200:
                    longer.append(path + [p])
        paths = longer
