"""Whole-day uncertainty. Each observation is one run or one paired difference."""
from math import exp, fsum, lgamma, log, log1p, sqrt
from random import Random
from statistics import fmean, stdev


def quantile(values, probability):
    """Linear interpolation between adjacent order statistics."""
    ordered = sorted(values)
    if not ordered or not 0 <= probability <= 1:
        raise ValueError("Require values and a probability between 0 and 1.")
    pos = (len(ordered) - 1) * probability
    left = int(pos)
    return ordered[left] + (pos - left) * (ordered[min(left + 1, len(ordered)-1)] - ordered[left])


def bootstrap(values, draws=2000, seed=811):
    """95% percentile interval for the mean, with replacement."""
    rng = Random(seed)
    means = [fmean(rng.choices(values, k=len(values))) for _ in range(draws)]
    return quantile(means, 0.025), quantile(means, 0.975)


def student(values):
    """Two-sided 95% Student intervals for the report's fixed replication counts."""
    critical = {5: 2.776445, 6: 2.570582, 24: 2.068658}
    n = len(values)
    if n not in critical:
        raise ValueError("This table covers 5, 6 and 24 replications.")
    radius = critical[n] * stdev(values) / sqrt(n)
    return fmean(values) - radius, fmean(values) + radius


def binomial(events, total):
    """Clopper-Pearson 95% interval by inversion of exact binomial tails."""
    if total <= 0 or not 0 <= events <= total:
        raise ValueError("Require 0 <= events <= total, with total positive.")

    def lower(k):
        if k == 0:
            return 0.0
        terms = [(i, lgamma(total + 1) - lgamma(i + 1) - lgamma(total - i + 1))
                 for i in range(k, total + 1)]
        lo, hi = 0.0, 1.0
        for _ in range(48):
            p = (lo + hi) / 2
            a, b = log(p), log1p(-p)
            tail = fsum(exp(c + i*a + (total-i)*b) for i, c in terms)
            if tail < 0.025:
                lo = p
            else:
                hi = p
        return (lo + hi) / 2

    return lower(events), 1 - lower(total - events)
