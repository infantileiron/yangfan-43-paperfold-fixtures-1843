import numpy as np

MINUTES_PER_PRESS = 2


def assign(rows, features, representatives):
    stock = [i for i, row in enumerate(rows) if row["split"] == "夹具"]
    pending = [i for i, row in enumerate(rows) if row["split"] == "待排单"]
    available = {i: int(rows[i]["presses"]) for i in stock}
    output = []
    last_fixture = None
    clock = 0
    for i in sorted(pending, key=lambda i: (-rows[i]["priority"], rows[i]["due"], rows[i]["sample_id"])):
        job = rows[i]
        presses, due = int(job["presses"]), int(job["due"])
        item = dict(sample_id=job["sample_id"], exemplar=rows[representatives[i]]["sample_id"],
                    fixture=None, presses=presses, due=due, start=None, finish=None, setup=0,
                    decision="独立试压")
        options = []
        for j in stock:
            difference = features[i] - features[j]
            if representatives[i] != representatives[j] or np.max(np.abs(difference)) > 1:
                continue
            if available[j] < presses:
                if item["decision"] == "独立试压":
                    item["decision"] = "压次不足"
                continue
            setup = 0 if last_fixture == j else int(rows[j]["setup"])
            end = clock + setup + MINUTES_PER_PRESS * presses
            if end > due:
                item["decision"] = "交样超时"
                continue
            options.append((end, float(np.dot(difference, difference)), rows[j]["sample_id"], j, setup))
        if options:
            end, _, fixture, last_fixture, setup = min(options)
            available[last_fixture] -= presses
            item.update(fixture=fixture, start=clock, finish=end, setup=setup, decision="本班走台")
            clock = end
        output.append(item)
    return output, {rows[i]["sample_id"]: count for i, count in available.items()}
