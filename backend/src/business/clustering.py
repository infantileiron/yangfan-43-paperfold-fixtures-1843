import warnings

import numpy as np
from sklearn.cluster import AffinityPropagation
from sklearn.exceptions import ConvergenceWarning
from sklearn.metrics.pairwise import euclidean_distances


def cluster(features, quantile):
    similarity = -euclidean_distances(features, squared=True)
    cross_similarity = similarity[np.triu_indices(len(features), 1)]
    preference = float(np.quantile(cross_similarity, quantile))
    if np.ptp(cross_similarity) < 1e-10:
        raise ValueError("轮廓间距相同，无法可靠确定族代表。")
    model = AffinityPropagation(
        affinity="precomputed", preference=preference, damping=.85,
        max_iter=800, convergence_iter=30, random_state=431129,
    )
    with warnings.catch_warnings(record=True) as observed:
        warnings.simplefilter("always", ConvergenceWarning)
        labels = model.fit_predict(similarity)
    if any(issubclass(item.category, ConvergenceWarning) for item in observed) or (labels < 0).any():
        raise ValueError("消息传递未收敛，请调整偏好分位或补测轮廓。")
    return model.cluster_centers_indices_[labels], model.n_iter_
