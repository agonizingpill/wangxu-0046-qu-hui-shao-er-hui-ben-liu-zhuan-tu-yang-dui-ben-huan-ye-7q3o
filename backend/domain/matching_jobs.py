"""Rank synthetic atlas shapes under the model version frozen when the job was accepted."""
from core.errors import DomainError
from core.jobs import enqueue
from domain import page_model
from domain.leaf_capture import sample
from domain.repair_register import editable
from domain.shape_similarity import predict


def submit(conn, code, sample_id):
    record = editable(conn, code)
    sample(conn, code, sample_id)
    # 排队的判页用接单时的模型，结果可回查所用版本
    version = page_model.active_version(conn, record["edition"])
    job = enqueue(
        conn, "match_picture_folio",
        {"repair": code, "sample": sample_id, "model_version_id": version["id"]},
    )
    conn.execute("UPDATE jobs SET model_version=%s WHERE id=%s", (version["id"], job["id"]))
    job["model_version"] = version["id"]
    return job


def analyze(conn, code, sample_id, model_version_id=None):
    record = editable(conn, code)
    observed = sample(conn, code, sample_id)
    if model_version_id is None:
        version = page_model.active_version(conn, record["edition"])
    else:
        version = page_model.get_version(conn, model_version_id)
        if version["edition"] != record["edition"]:
            raise DomainError(409, "Pinned model version belongs to another printing")
    templates, weights = page_model._load(conn, version)
    fit = predict(templates, weights, observed["shape_bits"])
    return {"repair": code, "sample": sample_id, "printing": record["edition"],
            "method": "frozen_weighted_hamming", "model_version_id": version["id"],
            "model_version": version["version"], "training_sha256": version["training_sha256"], **fit}
