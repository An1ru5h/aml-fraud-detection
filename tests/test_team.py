import json
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("lightgbm")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import ledger
import live
import team
import train_gnn
from data import drop_thin_tail, load, time_split
from features import build
from make_sample import make
from try_models import mix, saved_graph


def test_live_team_scores_equal_offline_scores(tmp_path, capsys):
    csv = tmp_path / "s.csv"
    make(csv, 20000)
    ledger.build(csv, tmp_path / "ledger.db")
    train_gnn.main([str(csv), "--out", str(tmp_path), "--epochs", "1", "--device", "cpu"])
    result = team.main([str(csv), "--reports", str(tmp_path), "--device", "cpu"])

    live.main(["replay", "--reports", str(tmp_path), "--ledger", str(tmp_path / "ledger.db"), "--speed", "0", "--device", "cpu"])
    assert "graph model + LightGBM" in capsys.readouterr().out  # the team is the default once it is set up
    alerts = [json.loads(x) for x in (tmp_path / "live" / "alerts.jsonl").read_text().splitlines()]
    assert len(alerts) == result["alerts"] > 0

    import lightgbm as lgb
    df, _ = drop_thin_tail(load(csv))
    X = build(df)
    train, _, test = time_split(df)
    setup = json.loads((tmp_path / "team_live.json").read_text())
    expected = mix(saved_graph(df, X, train, tmp_path, "cpu")(test),
                   lgb.Booster(model_file=str(tmp_path / "team_lightgbm.txt")).predict(X[test]), setup["team"]["graph_weight"])
    first = int(np.flatnonzero(test)[0])
    for a in alerts:
        assert a["model_score"] == pytest.approx(expected[int(a["id"][1:]) - first], abs=2e-4)

    live.main(["prepare", str(csv), "--reports", str(tmp_path)])
    live.main(["replay", "--name", "gnn", "--reports", str(tmp_path), "--ledger", str(tmp_path / "ledger.db"), "--speed", "0",
               "--hours", "1", "--device", "cpu"])
    assert "graph model alone" in capsys.readouterr().out
