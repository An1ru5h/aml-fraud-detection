"""Other payments of the same two accounts that also have an alert."""
from checking import Fact


def check(case):
    for account in (case.alert.sender, case.alert.receiver):
        near = [p for p in case.payments(account) if p.id != case.alert.id]
        flagged = [p for p in near if p.has_alert]
        if near:
            yield Fact(f"{len(flagged)} of {account}'s {len(near)} other payments within {case.days} days also have an alert.",
                       [p.id for p in flagged] or [case.alert.id])
