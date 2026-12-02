"""家族分族参数选择的对外门面（与 :mod:`src.business.selection` 同一实现）。

任务口径中“实测配对选参 / 逐批留验 / 卡页否决 / 配对认出数最大化”的入口集中在此，
便于不同调用习惯按语义导入；所有规则只有一份实现，不会分叉。
"""

from .selection import (
    CARD_PAGE,
    MEASURED,
    SelectionError,
    anchor_family_indices,
    choose_parameter,
    default_parameters,
    evaluate_candidate,
    fit_version_representatives,
    normalize_pair,
    normalize_pairs,
    plan_batches,
    revalidate,
    row_batch,
    run_selection,
    select_family_parameter,
    select_parameter,
    select_parameters,
)

# 更口语化的别名
select_best_parameter = choose_parameter
choose_family_parameter = choose_parameter
batch_leave_out_selection = run_selection
leave_one_batch_out_evaluate = evaluate_candidate

__all__ = [
    "CARD_PAGE", "MEASURED", "SelectionError",
    "anchor_family_indices", "choose_parameter", "choose_family_parameter",
    "default_parameters", "evaluate_candidate", "fit_version_representatives",
    "normalize_pair", "normalize_pairs", "plan_batches", "revalidate", "row_batch",
    "run_selection", "select_family_parameter", "select_parameter", "select_parameters",
    "select_best_parameter", "batch_leave_out_selection", "leave_one_batch_out_evaluate",
]
