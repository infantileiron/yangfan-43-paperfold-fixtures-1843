import numpy as np

FEATURES = ("thickness", "channel", "depth", "rebound", "offset")
TOLERANCE = np.array((.18, .38, .17, 6., .14))


def prepare(rows):
    groups = {key: [] for key in ("历史试条", "夹具", "待排单")}
    for row in sorted(rows, key=lambda row: row["sample_id"]):
        group = row["split"]
        checks = (("presses", group != "历史试条"), ("priority", group == "待排单"),
                  ("setup", group == "夹具"), ("due", group == "待排单"))
        for key, expected in checks:
            value = row.get(key)
            if (expected and (value is None or not float(value).is_integer())) or (not expected and value is not None):
                raise ValueError(f"{row['sample_id']} 的 {key} 不符合记录用途。")
        groups[group].append(row)
    if len(groups["历史试条"]) < 12 or not groups["夹具"] or not groups["待排单"]:
        raise ValueError("至少需要 12 条历史试条、一套夹具和一条待排单。")
    if len(rows) > 480:
        raise ValueError("每班最多安排 480 条轮廓记录。")
    ordered = groups["历史试条"] + groups["夹具"] + groups["待排单"]
    scale = np.array([[row[key] for key in FEATURES] for row in ordered]) / TOLERANCE
    return ordered, scale
