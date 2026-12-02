from .clustering import cluster
from .profiles import prepare
from .scheduling import assign


def analyze(rows, parameter):
    ordered, features = prepare(rows)
    representatives, iterations = cluster(features, parameter)
    output, remaining = assign(ordered, features, representatives)
    return dict(rows=output, remaining=remaining,
                summary=f"{sum(row['fixture'] is not None for row in output)} / {len(output)} 张短单进入本班压机。",
                metrics=[dict(label="轮廓分族数", value=len(set(representatives))),
                         dict(label="消息迭代次数", value=int(iterations)),
                         dict(label="本班压次", value=sum(row["presses"] for row in output if row["fixture"])),
                         dict(label="压机占用分钟", value=max((row["finish"] for row in output if row["fixture"]), default=0))],
                notes=["以历史试条、在库夹具和该班订单共同分族。",
                       "班外另行压测，独立试压单保留原始排程原因。"])
