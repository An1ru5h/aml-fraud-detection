import json
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("lightgbm")
pytest.importorskip("catboost")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import train_baseline
import train_gnn
import try_models
from make_sample import make


def test_mix_stays_between_the_two_models():
    a, b = np.array([0.1, 0.9, 0.0]), np.array([0.3, 0.5, 1.0])
    m = try_models.mix(a, b, 0.5)
    assert ((m >= np.minimum(a, b)) & (m <= np.maximum(a, b))).all()
    np.testing.assert_allclose(try_models.mix(a[:2], b[:2], 1.0), a[:2])


def test_picks_by_validation_and_leaves_saved_models_alone(tmp_path, monkeypatch):
    csv = tmp_path / "s.csv"
    make(csv, 20000) if make.__code__.co_argcount > 1 else make(csv)
    monkeypatch.setattr(sys, "argv", ["x", str(csv), "--out", str(tmp_path)])
    train_baseline.main()
    trained = train_gnn.main([str(csv), "--out", str(tmp_path), "--epochs", "1", "--device", "cpu"])
    before = {f: (tmp_path / f).read_bytes() for f in ("baseline.json", "baseline_model.json", "gnn.json", "gnn_model.pt")}
    # Slow models are left out: this checks the comparison, not the models.
    monkeypatch.setattr(try_models, "NEW", {"Logistic regression": try_models.logistic, "LightGBM": try_models.lightgbm})
    result = try_models.main([str(csv), "--reports", str(tmp_path), "--device", "cpu"])
    rows = {r["model"]: r for r in result["models"]}
    assert result["best_by_validation"] == max(rows, key=lambda n: rows[n]["validation"]) and len(rows) == 5
    # The saved models are scored as they were when they were trained.
    assert rows["Graph model (yours)"]["pr_auc"] == pytest.approx(trained["gnn"]["pr_auc"], abs=1e-4)
    base = json.loads(before["baseline.json"])
    assert rows["XGBoost (yours)"]["pr_auc"] == pytest.approx(base["xgboost"]["pr_auc"], abs=1e-4)
    assert before == {f: (tmp_path / f).read_bytes() for f in before}
