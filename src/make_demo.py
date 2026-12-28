"""Cut a small demo out of the full data, so other people can try the live screen in minutes.

Usage: python src/make_demo.py      (needs data/ledger.db, and reports/ after team.py and a full replay)
Writes demo/ledger.db.gz and copies the trained models beside it.

It keeps the first 24 hours of the test period plus the two days before. Accounts are chosen by the
model's alerts, right or wrong, never by the true answers: every payment that touches an account in an
alert, or an account one step away. Those payments keep the history the model needs, so the alerts get
the same scores as in the full data. Alerts are therefore far more common here than in the full data.
"""
import argparse
import gzip
import json
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from ledger import DB, ROOT
from live import Feed, to_minute


def cut(ledger, alerts, start, hours, out):
    with closing(Feed(ledger)) as feed:
        first, last = feed._first_at(start - 2880), feed._first_at(start + hours * 60)
    ids = [int(a["id"][1:]) for a in alerts]
    ids = [i for i in ids if i < last]
    out = Path(out)
    out.unlink(missing_ok=True)
    with closing(sqlite3.connect(out)) as con:
        con.execute("ATTACH ? AS full", (str(Path(ledger).resolve()),))
        con.executescript("CREATE TEMP TABLE near (a INTEGER PRIMARY KEY); CREATE TEMP TABLE pick (id INTEGER PRIMARY KEY);")
        con.executemany("INSERT INTO pick VALUES (?)", [(i,) for i in ids])
        con.execute("INSERT OR IGNORE INTO near SELECT sender FROM full.tx JOIN pick USING (id) UNION SELECT receiver FROM full.tx JOIN pick USING (id)")
        for _ in range(2):  # the accounts in alerts, then the accounts one step away
            con.execute("DELETE FROM pick")
            for side in ("sender", "receiver"):
                con.execute(f"INSERT OR IGNORE INTO pick SELECT id FROM full.tx WHERE id >= ? AND id < ? AND {side} IN (SELECT a FROM near)", (first, last))
            con.execute("INSERT OR IGNORE INTO near SELECT sender FROM full.tx JOIN pick USING (id) UNION SELECT receiver FROM full.tx JOIN pick USING (id)")
        n = con.execute("SELECT COUNT(*) FROM pick").fetchone()[0]
        con.executescript("""
            CREATE TABLE account (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE info (base TEXT, n INTEGER);
            CREATE TABLE tx (id INTEGER PRIMARY KEY, t INTEGER, sender INTEGER, receiver INTEGER, paid REAL, paid_currency TEXT,
                             received REAL, received_currency TEXT, format TEXT);
            CREATE TEMP TABLE new AS SELECT id AS old, ROW_NUMBER() OVER (ORDER BY id) - 1 AS id FROM
                (SELECT sender AS id FROM full.tx JOIN pick USING (id) UNION SELECT receiver FROM full.tx JOIN pick USING (id));
            CREATE UNIQUE INDEX temp.new_old ON new (old);
            INSERT INTO account SELECT new.id, name FROM new JOIN full.account f ON f.id = new.old;
            INSERT INTO tx SELECT ROW_NUMBER() OVER (ORDER BY x.id) - 1, t, s.id, r.id, paid, paid_currency, received, received_currency,
                                  format FROM pick JOIN full.tx x USING (id) JOIN new s ON s.old = x.sender JOIN new r ON r.old = x.receiver
                                  ORDER BY x.id;
            CREATE UNIQUE INDEX account_name ON account (name);
            CREATE INDEX tx_out ON tx (sender, t); CREATE INDEX tx_in ON tx (receiver, t);""")
        con.execute("INSERT INTO info SELECT base, ? FROM full.info", (n,))
        con.commit()
        con.execute("DETACH full")
        con.execute("VACUUM")
    return n, len(ids)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--reports", default=str(ROOT / "reports"))
    ap.add_argument("--ledger", default=str(DB))
    ap.add_argument("--out", default=str(ROOT / "demo"))
    ap.add_argument("--hours", type=int, default=24)
    args = ap.parse_args(argv)
    reports, out = Path(args.reports), Path(args.out)
    out.mkdir(exist_ok=True)
    status = json.loads((reports / "live" / "status.json").read_text())
    setup = json.loads((reports / "team_live.json").read_text())
    start = to_minute(setup["start"])
    if status["state"] != "finished" and to_minute(status["time"]) < start + args.hours * 60:
        raise SystemExit("Run a full replay first: python src/live.py replay --speed 0")
    alerts = [json.loads(x) for x in (reports / "live" / "alerts.jsonl").read_text().splitlines()]
    small = out / "ledger.db"
    n, kept = cut(args.ledger, alerts, start, args.hours, small)
    with open(small, "rb") as a, gzip.GzipFile(out / "ledger.db.gz", "wb", 9, mtime=0) as b:
        shutil.copyfileobj(a, b)
    os.remove(small)
    shutil.copyfile(reports / f"{setup['graph']}_model.pt", out / "gnn_model.pt")
    shutil.copyfile(reports / "team_lightgbm.txt", out / "team_lightgbm.txt")
    (out / "team_live.json").write_text(json.dumps({**setup, "graph": "gnn"}))
    print(f"{n:,} payments, {kept} alerts; {(out / 'ledger.db.gz').stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
