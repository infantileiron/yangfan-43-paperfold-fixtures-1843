"""家族选参/配对/版本的服务层聚合门面。

具体实现分置：
- ``family_batches``：纸批台账、封存、实测配对登记；
- ``selection_jobs``：选参单快照、执行、计分台账与重试；
- ``model_versions``：版本登记、复验换版与排队锁定。
"""

from src.services.family_batches import (  # noqa: F401
    derive_batches,
    list_batches,
    list_pairs,
    pair_view,
    register_pairs,
    set_sealed,
)
from src.services.model_versions import (  # noqa: F401
    active_view,
    create_candidate,
    ensure_baseline,
    get_pinned_version,
    list_versions,
    promote,
    require_version,
    version_view,
)
from src.services.selection_jobs import (  # noqa: F401
    create_and_run,
    get_detail as selection_job_detail,
    job_view,
    ledger_counts,
    list_jobs as list_selection_jobs,
    retry as retry_selection_job,
    run_job,
)
