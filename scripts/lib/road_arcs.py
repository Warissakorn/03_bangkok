"""Build a road routing matrix and its matching physical edge IDs."""

import numpy as np
from scipy.sparse import csr_matrix


class RoadArcs:
    """Store topology once and select the cheapest parallel arc at each update."""

    def __init__(self, starts, ends, one_way, node_count):
        starts = np.asarray(starts, dtype=np.intp)
        ends = np.asarray(ends, dtype=np.intp)
        one_way = np.asarray(one_way)
        self.node_count = node_count
        self.edge_count = starts.size

        forward = one_way >= 0
        backward = one_way <= 0
        rows = np.r_[starts[forward], ends[backward]]
        cols = np.r_[ends[forward], starts[backward]]
        edges = np.r_[np.flatnonzero(forward), np.flatnonzero(backward)]
        order = np.lexsort((edges, cols, rows))
        rows, cols, edges = rows[order], cols[order], edges[order]
        different = (rows[1:] != rows[:-1]) | (cols[1:] != cols[:-1])
        group_starts = np.r_[0, np.flatnonzero(different) + 1] if edges.size else np.empty(0, dtype=np.intp)
        group_sizes = np.diff(np.r_[group_starts, edges.size])
        self._parallel_groups = [
            (i, edges[start:start + group_sizes[i]])
            for i, start in enumerate(group_starts) if group_sizes[i] > 1
        ]
        self._default_edges = edges[group_starts]
        self._cols = cols[group_starts]
        self._indptr = np.r_[0, np.cumsum(np.bincount(rows[group_starts], minlength=node_count))]

    def build(self, costs):
        """Return a CSR and edge IDs aligned with its data and indices arrays.

        Strictly cheaper edges win. Equal costs select the lowest physical ID.
        """
        costs = np.asarray(costs, dtype=float)
        if costs.shape != (self.edge_count,):
            raise ValueError(f'Expected {self.edge_count} road edge costs, got {costs.shape}')
        selected = self._default_edges.copy()
        for pos, alternatives in self._parallel_groups:
            selected[pos] = alternatives[np.argmin(costs[alternatives])]
        size = (self.node_count, self.node_count)
        return csr_matrix((costs[selected], self._cols, self._indptr), shape=size), selected


def edge_lookup(csr, edge_ids):
    """Map each ordered node pair in the routing matrix to its selected edge."""
    rows = np.repeat(np.arange(csr.shape[0]), np.diff(csr.indptr))
    return {(u, v): edge for u, v, edge in zip(rows, csr.indices, edge_ids)}
