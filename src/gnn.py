"""A graph neural network that scores each transaction from its recent neighbourhood."""
import torch
from torch import nn


class TxEncoder(nn.Module):
    """Encode one transaction from its numbers and categories."""

    def __init__(self, n_num, cat_sizes, d):
        super().__init__()
        self.num = nn.Linear(n_num, d)
        self.cats = nn.ModuleList(nn.Embedding(n, d) for n in cat_sizes)
        self.out = nn.Sequential(nn.ReLU(), nn.Linear(d, d))

    def forward(self, num, cat):
        h = self.num(num)
        for i, emb in enumerate(self.cats):
            h = h + emb(cat[..., i])
        return self.out(h)


class NeighbourhoodGNN(nn.Module):
    """One round of message passing from a transaction's recent neighbours to it.

    Neighbours are encoded like the transaction itself, tagged with how long ago they
    happened and whether they involve the transaction's other account, then pooled
    separately for each kind of neighbour, with attention (the transaction asks which
    neighbours matter) and with a plain mean. The number of neighbours is added too,
    since only the newest K are looked at.
    """

    def __init__(self, n_num, cat_sizes, n_sets=4, d=64, dropout=0.1):
        super().__init__()
        self.d = d
        self.enc = TxEncoder(n_num, cat_sizes, d)
        self.msg = nn.ModuleList(
            nn.Sequential(nn.Linear(d + 2, d), nn.ReLU(), nn.Linear(d, d)) for _ in range(n_sets))
        self.query = nn.ModuleList(nn.Linear(d, d) for _ in range(n_sets))
        self.head = nn.Sequential(
            nn.Linear(d + n_sets * (2 * d + 1), 2 * d), nn.ReLU(), nn.Dropout(dropout),
            nn.Linear(2 * d, d), nn.ReLU(), nn.Linear(d, 1))

    def forward(self, num, cat, sets):
        h = self.enc(num, cat)
        parts = [h]
        for s, msg, query in zip(sets, self.msg, self.query):
            m = msg(torch.cat([self.enc(s["num"], s["cat"]),
                               s["gap"][..., None], s["pair"][..., None]], -1))
            valid = s["valid"]
            w = valid[..., None].float()
            mean = (m * w).sum(1) / w.sum(1).clamp(min=1)
            score = (m @ query(h)[..., None]).squeeze(-1) / self.d ** 0.5
            score = score.masked_fill(~valid, -1e9)
            att = (torch.softmax(score, 1)[..., None] * m).sum(1) * w.amax(1)
            parts += [att, mean, s["count"][:, None]]
        return self.head(torch.cat(parts, -1)).squeeze(-1)
