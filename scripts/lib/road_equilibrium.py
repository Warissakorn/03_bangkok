"""Frank–Wolfe road assignment for link congestion and fixed movement costs."""

import numpy as np
from scipy.optimize import brentq

from .road_pipeline import congested_road_cost


def equilibrate_road(graph, assign, alpha, beta, max_iterations, tolerance, log):
    """Return component flows and final relative generalized-cost gap.

    assign(cost) returns feasible all-or-nothing component flows and total
    assigned PCU-minutes of fixed signal delay. Toll costs are in the link
    generalized cost; only running time is congestion-sensitive.
    """
    if max_iterations < 1 or not np.isfinite(tolerance) or not 0 < tolerance < 1:
        raise ValueError('Road equilibrium requires at least one iteration and gap tolerance between 0 and 1')
    current, delay = assign(graph.Ec)
    x = sum(current)
    gap = float('inf')
    for iteration in range(1, max_iterations + 1):
        cost = congested_road_cost(graph, x, alpha, beta)
        alternative, alternative_delay = assign(cost)
        direction = sum(alternative) - x
        delay_change = alternative_delay - delay
        change = float(direction @ cost + delay_change)
        experienced = float(x @ cost + delay)
        gap = max(0.0, -change / experienced) if experienced > 0 else 0.0
        log('  road equilibrium check %d relative cost gap=%.5f' % (iteration, gap))
        # Check the gap on the flow that will actually be exported.
        if gap <= tolerance or iteration == max_iterations:
            break

        def derivative(step):
            updated = congested_road_cost(graph, x + step * direction, alpha, beta)
            return float(direction @ updated + delay_change)

        weight = 1.0 if derivative(1.0) <= 0 else brentq(derivative, 0.0, 1.0, xtol=1e-8)
        current = [(1.0 - weight) * flow + weight * target
                   for flow, target in zip(current, alternative)]
        x = sum(current)
        delay += weight * delay_change
    log('  road equilibrium status=%s, relative cost gap=%.5f' %
        ('converged' if gap <= tolerance else 'iteration cap', gap))
    return current, gap
