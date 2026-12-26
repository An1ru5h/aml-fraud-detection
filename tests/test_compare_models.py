import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import compare_models


def save(folder, name, validation, test, **settings):
    (folder / f"{name}.json").write_text(json.dumps({
        "data": {"file": "x.csv", "rows": 10}, "settings": settings, "history": [{"val_pr_auc": 0.1}, {"val_pr_auc": validation}],
        "gnn": {"pr_auc": test, "alerts": 5, "precision": 0.6, "recall": 0.4, "false_alarms": 2}}))


def test_picks_by_validation_not_test(tmp_path, capsys):
    with pytest.raises(SystemExit):
        compare_models.main(["--reports", str(tmp_path)])
    save(tmp_path, "gnn", 0.48, 0.50)  # trained before the window setting existed
    save(tmp_path, "gnn_7d", 0.52, 0.45, window_hours=168)
    save(tmp_path, "gnn_no_format", 0.90, 0.90, drop=["payment_format"])
    models = compare_models.rows(tmp_path)
    assert compare_models.best(models)["name"] == "gnn_7d"
    assert next(m for m in models if m["name"] == "gnn")["window_hours"] == 24
    compare_models.main(["--reports", str(tmp_path)])
    assert "Best by validation: gnn_7d" in capsys.readouterr().out
