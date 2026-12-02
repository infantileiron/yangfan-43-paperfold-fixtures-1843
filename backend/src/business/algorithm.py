from .clustering import cluster
from .profiles import prepare
from .scheduling import assign
from .selection import anchor_family_indices


def analyze(rows, parameter, version=None):
    """运行本班分族与排产。

    ``version`` 为排队时锁定的模型版本快照（含 ``representatives`` 代表样本编号）。
    版本代表能在本次数据中全部找到时，分族按该版代表锚定（“分族结果按该版代表算”）；
    否则退回消息传递实时聚类，参数仍取排队时锁定的值。
    """
    ordered, features = prepare(rows)
    version_meta = None
    representatives = None
    iterations = 0
    anchored = False

    if version is not None:
        raw_representatives = version.get("representatives") or None
        if raw_representatives:
            rep_sample_ids = [item["sample_id"] if isinstance(item, dict) else item
                              for item in raw_representatives]
        else:
            rep_sample_ids = None
        version_meta = {
            "id": version.get("id"),
            "version": version.get("version"),
            "parameter": float(parameter),
            "mode": "affinity_propagation",
            "representatives": list(rep_sample_ids or []),
            "anchored": False,
        }
        if rep_sample_ids:
            position = {row["sample_id"]: index for index, row in enumerate(ordered)}
            exemplar_positions = [position[sample_id] for sample_id in rep_sample_ids if sample_id in position]
            if len(exemplar_positions) == len(set(rep_sample_ids)):
                representatives = anchor_family_indices(features, exemplar_positions)
                anchored = True
                iterations = 0
                version_meta.update(mode="version_representatives", anchored=True)
            else:
                version_meta.update(mode="affinity_propagation_fallback", anchored=False)

    if representatives is None:
        representatives, iterations = cluster(features, parameter)

    output, remaining = assign(ordered, features, representatives)
    metrics = [dict(label="轮廓分族数", value=len(set(representatives))),
               dict(label="消息迭代次数", value=int(iterations)),
               dict(label="本班压次", value=sum(row["presses"] for row in output if row["fixture"])),
               dict(label="压机占用分钟", value=max((row["finish"] for row in output if row["fixture"]), default=0))]
    if version_meta is not None:
        metrics.append(dict(label="分族口径", value="版本代表锚定" if anchored else "消息传递"))
    result = dict(rows=output, remaining=remaining,
                  summary=f"{sum(row['fixture'] is not None for row in output)} / {len(output)} 张短单进入本班压机。",
                  metrics=metrics,
                  notes=["以历史试条、在库夹具和该班订单共同分族。",
                         "班外另行压测，独立试压单保留原始排程原因。"])
    if version_meta is not None:
        result["model_version"] = version_meta
        result["notes"].append(f"本单按排队时锁定的模型版本「{version_meta.get('version')}」代表计算分族。"
                               if anchored else "锁定版本的代表不在本数据中，按锁定参数重新消息传递分族。")
    return result
