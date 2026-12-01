"""Smart Vitals synthetic IoT simulator (R2, R7, R9).

Imports are lazy so the lightweight ward-gateway container (ward.py, edge.py, publisher.py) does not need
pandas/scipy; ``from simulator import generate_cohort`` still works for training and tests.
"""
__all__ = ["FaultConfig", "generate_cohort"]


def __getattr__(name):
    if name in __all__:
        from simulator import generator
        return getattr(generator, name)
    raise AttributeError(name)
