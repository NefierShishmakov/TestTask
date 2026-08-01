import numpy as np
import pandas as pd
import plotly.graph_objects as go
from flask import Flask, render_template, request
from sklearn.cluster import HDBSCAN, AgglomerativeClustering, KMeans
from sklearn.decomposition import PCA
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler

app = Flask(__name__)


# --- ФУНКЦИИ ПОДБОРА ОПТИМАЛЬНОГО K ---


def find_optimal_k_elbow(features_scaled, max_k: int = 10) -> int:
    n_samples = len(features_scaled)
    max_k = min(max_k, n_samples - 1)
    if max_k < 2:
        return 2

    k_range = list(range(1, max_k + 1))
    inertias = []
    for k in k_range:
        kmeans = KMeans(n_clusters=k, init="k-means++", random_state=42, n_init=10)
        kmeans.fit(features_scaled)
        inertias.append(kmeans.inertia_)

    p1 = np.array([k_range[0], inertias[0]])
    p2 = np.array([k_range[-1], inertias[-1]])
    v1 = p2 - p1
    norm_v1 = np.linalg.norm(v1)

    distances = []
    for i, k in enumerate(k_range):
        p0 = np.array([k, inertias[i]])
        v2 = p1 - p0
        cross_2d = np.abs(v1[0] * v2[1] - v1[1] * v2[0])
        distances.append(cross_2d / norm_v1)

    return k_range[np.argmax(distances)]

# --- HEALTHCHECK ---
@app.route("/health")
def health():
    # Возвращаем простой JSON и HTTP-статус 200 (OK)
    return {"status": "ok"}, 200

def find_optimal_k_agglomerative(features_scaled, max_k: int = 10) -> int:
    n_samples = len(features_scaled)
    max_k = min(max_k, n_samples - 1)
    if max_k < 2:
        return 2

    k_range = list(range(2, max_k + 1))
    scores = []
    for k in k_range:
        model = AgglomerativeClustering(n_clusters=k, linkage="ward")
        labels = model.fit_predict(features_scaled)
        scores.append(silhouette_score(features_scaled, labels))

    return k_range[np.argmax(scores)]


# --- ОСНОВНОЙ РОУТ ---


@app.route("/")
def index():
    selected_algo = request.args.get("algo", "kmeans")

    # 1. Загрузка данных
    df = pd.read_csv("data/result_features.csv")
    if "host" in df.columns:
        df = df.set_index("host")

    # Общее число объектов (устройств)
    total_hosts = len(df)

    # 2. Отобранные признаки
    selected_cols = [
        "cpu_mean",
        "cpu_std",
        "sess_pct_mean",
        "interface_down_cnt",
    ]
    X = df[selected_cols]

    scaler = StandardScaler()
    X_scaled = scaler.fit_transform(X)

    # 3. Кластеризация
    optimal_k_info = None

    if selected_algo == "kmeans":
        k_opt = find_optimal_k_elbow(X_scaled)
        kmeans = KMeans(n_clusters=k_opt, init="k-means++", random_state=42, n_init=10)
        df["cluster"] = kmeans.fit_predict(X_scaled)
        optimal_k_info = f"k-means++ (Автоматический k = {k_opt} по методу локтя)"

    elif selected_algo == "agglomerative":
        k_opt = find_optimal_k_agglomerative(X_scaled)
        agg = AgglomerativeClustering(n_clusters=k_opt, linkage="ward")
        df["cluster"] = agg.fit_predict(X_scaled)
        optimal_k_info = (
            f"Иерархическая (Автоматический k = {k_opt} по Silhouette Score)"
        )

    elif selected_algo == "hdbscan":
        hdb = HDBSCAN(min_cluster_size=2, metric="euclidean")
        df["cluster"] = hdb.fit_predict(X_scaled)
        optimal_k_info = "HDBSCAN (Плотностная кластеризация + авто-поиск шума)"

    # --- 4. Нумерация кластеров с 1 + фиксация порядка по cpu_mean ---
    non_noise = df[df["cluster"] != -1]
    sorted_clusters = (
        non_noise.groupby("cluster")["cpu_mean"].mean().sort_values().index.tolist()
    )

    cluster_map = {old_c: idx + 1 for idx, old_c in enumerate(sorted_clusters)}
    if -1 in df["cluster"].values:
        cluster_map[-1] = -1

    df["cluster"] = df["cluster"].map(cluster_map)

    unique_clusters = sorted([c for c in df["cluster"].unique() if c != -1])
    if -1 in df["cluster"].unique():
        unique_clusters.append(-1)

    # 5. PCA Проекция
    pca = PCA(n_components=2, random_state=42)
    pca_coords = pca.fit_transform(X_scaled)
    df["PC1"] = pca_coords[:, 0]
    df["PC2"] = pca_coords[:, 1]

    # 6. График Plotly
    fig = go.Figure()

    for cluster_id in unique_clusters:
        sub_df = df[df["cluster"] == cluster_id]
        cluster_name = (
            "Аномалии / Шум (-1)" if cluster_id == -1 else f"Кластер {cluster_id}"
        )

        fig.add_trace(
            go.Scatter(
                x=sub_df["PC1"],
                y=sub_df["PC2"],
                mode="markers",
                name=cluster_name,
                marker=dict(
                    size=14,
                    line=dict(width=1.2, color="DarkSlateGrey"),
                    opacity=0.9,
                ),
                text=sub_df.index,
                hovertemplate=(
                    "<b>%{text}</b><br><br>"
                    + "cpu_mean: %{customdata[0]:.2f}%<br>"
                    + "cpu_std: %{customdata[1]:.2f}<br>"
                    + "sess_pct_mean: %{customdata[2]:.2f}%<br>"
                    + "interface_down_cnt: %{customdata[3]:.0f} шт.<extra></extra>"
                ),
                customdata=sub_df[selected_cols].values,
            )
        )

    fig.update_layout(
        title=f"Кластеризация NGFW (2D PCA Projection) — {selected_algo.upper()}",
        xaxis_title="PC1",
        yaxis_title="PC2",
        template="plotly_white",
        height=480,
        margin=dict(l=20, r=20, t=50, b=20),
    )

    graph_html = fig.to_html(full_html=False, include_plotlyjs=False)

    # --- 7. РАСЧЕТ ОТНОСИТЕЛЬНЫХ АНОМАЛИЙ (> 0.8) И СВОДКА ---
    cluster_summary = []
    raw_means = df.groupby("cluster")[selected_cols].mean()

    X_min = df[selected_cols].min()
    X_max = df[selected_cols].max()

    feature_labels = {
        "cpu_mean": "Высокая нагрузка CPU",
        "cpu_std": "Нестабильность / скачки CPU",
        "sess_pct_mean": "Переполнение сессий",
        "interface_down_cnt": "Падение сетевых интерфейсов",
    }

    for c in unique_clusters:
        hosts = df[df["cluster"] == c].index.tolist()
        means = raw_means.loc[c].to_dict()

        anomalies = []
        if c == -1:
            anomalies.append("Аномальные устройства (выбросы HDBSCAN)")

        for col in selected_cols:
            denom = X_max[col] - X_min[col]
            rel_val = (means[col] - X_min[col]) / denom if denom != 0 else 0.0

            if rel_val > 0.8:
                anomalies.append(feature_labels[col])

        status = ", ".join(anomalies) if anomalies else "Штатный режим"

        cluster_summary.append(
            {
                "cluster_id": "Шум (-1)" if c == -1 else c,
                "hosts_count": len(hosts),
                "hosts": ", ".join(hosts),
                "status": status,
                "cpu_mean": f"{means['cpu_mean']:.2f}%",
                "cpu_std": f"{means['cpu_std']:.2f}",
                "sess_pct_mean": f"{means['sess_pct_mean']:.2f}%",
                "interface_down_cnt": f"{means['interface_down_cnt']:.2f} шт.",
            }
        )

    return render_template(
        "index.html",
        graph_html=graph_html,
        summary=cluster_summary,
        selected_algo=selected_algo,
        algo_info=optimal_k_info,
        total_hosts=total_hosts,
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", debug=True, port=5000)
