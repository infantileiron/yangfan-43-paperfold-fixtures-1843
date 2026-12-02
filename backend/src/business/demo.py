from random import Random

from .profiles import FEATURES

CENTERS = ((.5, .9, .24, 12., .21), (1.14, 2.4, .53, 22., .42),
           (1.65, 3.7, .88, 34., .82), (2.22, 5.1, 1.24, 44., 1.18))
JITTER = (.035, .07, .04, 1.2, .038)


def entry(identifier, group, values, presses=None, priority=None, setup=None, due=None):
    feature_map = {key: round(value, 4) for key, value in zip(FEATURES, values)}
    return dict(sample_id=identifier, split=group, presses=presses, priority=priority, setup=setup, due=due, **feature_map)


def demo_rows():
    generator = Random(431129)
    rows = []
    for family, center in enumerate(CENTERS, 1):
        for i in range(25):
            values = [generator.gauss(value, spread) for value, spread in zip(center, JITTER)]
            rows.append(entry(f"CY-T{family}-{i+1:02d}", "历史试条", values))
    for i, (center, capacity) in enumerate(zip(CENTERS[:3], (10, 8, 5)), 1):
        rows.append(entry(f"CY-F{i:02d}", "夹具", center, capacity, setup=i+3))
    orders = ((0, 5, 5, 16), (0, 4, 4, 24), (0, 3, 3, 35), (1, 6, 3, 42),
              (3, 2, 2, 44), (2, 2, 1, 48), (2, 2, 1, 52))
    for i, (family, presses, priority, due) in enumerate(orders, 1):
        values = [value + (i - 3) * spread / 9 for value, spread in zip(CENTERS[family], JITTER)]
        rows.append(entry(f"CY-P{i:02d}", "待排单", values, presses, priority, due=due))
    return rows
