"""Frozen page-recognition model versions, blind-test splits and non-regression release.

同一实物页的全部复刻采点组成一个分组，整组分配给训练或盲测；模型版本只从训练
分组的采点学习并冻结权重。候选版与现用版在同一批盲测采点上比对，错认（页码或
朝向）不增、认对不减才达标，达标后一次性切换为在用版。盲测采点撤回或现用版被
替换都会使历史评测失效。
"""
import json
from hashlib import sha256

import numpy as np
from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain.bit_weights import as_array
from domain.edition_atlas import leaf as atlas_leaf
from domain.shape_similarity import predict


# ---------------------------------------------------------------- 实物页分组

def allocate_group(conn, edition, leaf_no, group_ref, allocation, actor):
    atlas_leaf(conn, edition, leaf_no)
    conn.execute("SELECT 1 FROM picture_editions WHERE code=%s FOR UPDATE", (edition,)).fetchone()
    group = conn.execute(
        "SELECT * FROM page_sample_groups WHERE edition=%s AND leaf_no=%s AND group_ref=%s FOR UPDATE",
        (edition, leaf_no, group_ref),
    ).fetchone()
    if group is not None:
        raise DomainError(409, "This physical-page group already has an allocation")
    group = conn.execute(
        """
        INSERT INTO page_sample_groups(edition,leaf_no,group_ref,allocation,assigned_by)
        VALUES (%s,%s,%s,%s,%s) RETURNING *
        """, (edition, leaf_no, group_ref, allocation, actor),
    ).fetchone()
    # 同一实物页的既有复刻整组归入该分配
    conn.execute(
        "UPDATE atlas_replicates SET sample_group=%s WHERE edition=%s AND leaf_no=%s AND sample_group IS NULL",
        (group["id"], edition, leaf_no),
    )
    return group


def attach_replicate(conn, edition, leaf_no, sample_ref):
    """新复刻随其所属实物页分组走；分组不存在则默认训练。"""
    group = conn.execute(
        "SELECT id FROM page_sample_groups WHERE edition=%s AND leaf_no=%s AND withdrawn=false "
        "ORDER BY id LIMIT 1",
        (edition, leaf_no),
    ).fetchone()
    if group is not None:
        conn.execute(
            "UPDATE atlas_replicates SET sample_group=%s WHERE sample_ref=%s",
            (group["id"], sample_ref),
        )


def withdraw_group(conn, group_id, actor):
    group = conn.execute("SELECT * FROM page_sample_groups WHERE id=%s FOR UPDATE", (group_id,)).fetchone()
    if group is None:
        raise DomainError(404, "Physical-page sample group not found")
    if group["withdrawn"]:
        raise DomainError(409, "Sample group is already withdrawn")
    conn.execute("UPDATE page_sample_groups SET withdrawn=true WHERE id=%s", (group_id,))
    _invalidate(conn, reason=f"blind sample group {group['group_ref']} withdrawn by {actor}")
    return conn.execute("SELECT * FROM page_sample_groups WHERE id=%s", (group_id,)).fetchone()


def _invalidate(conn, reason):
    """盲测采点撤回或现用模型已换：未切换的评测全部失效。"""
    conn.execute(
        """
        UPDATE blind_evaluations e SET valid=false, invalidated_reason=%s
        WHERE e.valid AND NOT EXISTS (
            SELECT 1 FROM page_model_versions v
            WHERE v.id=e.candidate_version AND v.status='active'
        )
        """, (reason,),
    )


# ---------------------------------------------------------------- 训练快照建版

def _training_rows(conn, edition):
    return conn.execute(
        """
        SELECT a.leaf_no,a.shape_bits AS master,r.sample_ref,r.shape_bits AS replicate
        FROM atlas_leaves a
        JOIN atlas_replicates r ON a.edition=r.edition AND a.leaf_no=r.leaf_no
        JOIN page_sample_groups g ON g.id=r.sample_group
        WHERE a.edition=%s AND g.allocation='training' AND g.withdrawn=false
        ORDER BY a.leaf_no,r.sample_ref
        """, (edition,),
    ).fetchall()


def _legacy_rows(conn, edition):
    """尚未建立分组的复刻按训练处理，保证历史数据可生成首版。"""
    return conn.execute(
        """
        SELECT a.leaf_no,a.shape_bits AS master,r.sample_ref,r.shape_bits AS replicate
        FROM atlas_leaves a LEFT JOIN atlas_replicates r
          ON a.edition=r.edition AND a.leaf_no=r.leaf_no
        WHERE a.edition=%s AND (r.sample_group IS NULL)
        ORDER BY a.leaf_no,r.sample_ref
        """, (edition,),
    ).fetchall()


def _digest(rows):
    return sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def _learn(rows):
    from collections import defaultdict
    repeat = defaultdict(list)
    templates = {}
    for row in rows:
        templates[row["leaf_no"]] = as_array(row["master"])
        if row["replicate"] is not None:
            repeat[row["leaf_no"]].append(as_array(row["replicate"]))
    if len(templates) < 4 or any(len(repeat[leaf]) < 2 for leaf in templates):
        raise DomainError(409, "Atlas requires two aligned captures for each of at least four leaves")
    frequency = np.mean(list(templates.values()), axis=0)
    balance = 4 * frequency * (1 - frequency)
    stable = np.mean(
        [1 - np.mean(np.abs(templates[leaf] - repeat[leaf]), axis=0) for leaf in templates], axis=0,
    )
    weights = np.maximum(.08, balance * stable)
    return templates, (weights / np.sum(weights)).round(7).tolist()


def _require_edition(conn, edition):
    if conn.execute("SELECT 1 FROM picture_editions WHERE code=%s", (edition,)).fetchone() is None:
        raise DomainError(404, "Picture-book printing not found")


def create_version(conn, edition, version, actor):
    _require_edition(conn, edition)
    rows = _training_rows(conn, edition) + _legacy_rows(conn, edition)
    if not rows:
        raise DomainError(409, "No training captures are available for this printing")
    templates, weights = _learn(rows)
    training_sha = _digest(rows)
    if conn.execute(
        "SELECT 1 FROM page_model_versions WHERE edition=%s AND version=%s", (edition, version),
    ).fetchone():
        raise DomainError(409, "Model version label already exists for this printing")
    record = conn.execute(
        """
        INSERT INTO page_model_versions(edition,version,training_sha256,weights,created_by)
        VALUES (%s,%s,%s,%s,%s) RETURNING *
        """, (edition, version, training_sha, Jsonb(weights), actor),
    ).fetchone()
    return record


def active_version(conn, edition, lock=False):
    query = "SELECT * FROM page_model_versions WHERE edition=%s AND status='active'"
    if lock:
        query += " FOR UPDATE"
    row = conn.execute(query, (edition,)).fetchone()
    if row is None:
        raise DomainError(409, "No active page-recognition model for this printing")
    return row


def get_version(conn, version_id, lock=False):
    query = "SELECT * FROM page_model_versions WHERE id=%s"
    if lock:
        query += " FOR UPDATE"
    row = conn.execute(query, (version_id,)).fetchone()
    if row is None:
        raise DomainError(404, "Page-recognition model version not found")
    return row


def list_versions(conn, edition):
    return conn.execute(
        "SELECT id,edition,version,status,training_sha256,created_by,created_at,promoted_at "
        "FROM page_model_versions WHERE edition=%s ORDER BY id",
        (edition,),
    ).fetchall()


def ensure_initial_versions(conn, actor="admin"):
    """为每个印次幂等生成首版在用模型，供历史数据直接进入版本化判页。"""
    editions = conn.execute("SELECT code FROM picture_editions ORDER BY code").fetchall()
    for item in editions:
        code = item["code"]
        if conn.execute(
            "SELECT 1 FROM page_model_versions WHERE edition=%s AND status='active'", (code,),
        ).fetchone():
            continue
        rows = _training_rows(conn, code) + _legacy_rows(conn, code)
        if not rows:
            continue
        try:
            _templates, weights = _learn(rows)
        except DomainError:
            continue
        label = f"{code}-v1"
        if conn.execute(
            "SELECT 1 FROM page_model_versions WHERE edition=%s AND version=%s", (code, label),
        ).fetchone():
            continue
        conn.execute(
            """
            INSERT INTO page_model_versions(edition,version,training_sha256,weights,status,promoted_at,created_by)
            VALUES (%s,%s,%s,%s,'active',now(),%s)
            """, (code, label, _digest(rows), Jsonb(weights), actor),
        )


def _load(conn, version_row):
    """还原冻结版本的模板与权重；模板始终取当前主谱，训练摘要锁定学习时的复刻集。"""
    weights = np.array(version_row["weights"], dtype=float)
    templates = {}
    for row in conn.execute("SELECT leaf_no,shape_bits FROM atlas_leaves WHERE edition=%s", (version_row["edition"],)):
        templates[row["leaf_no"]] = as_array(row["shape_bits"])
    return templates, weights


# ---------------------------------------------------------------- 盲测非回归评测

def _blind_rows(conn, edition):
    rows = conn.execute(
        """
        SELECT r.sample_ref,r.leaf_no,r.shape_bits AS scan
        FROM atlas_replicates r
        JOIN page_sample_groups g ON g.id=r.sample_group
        WHERE r.edition=%s AND g.allocation='blind' AND g.withdrawn=false
        ORDER BY r.sample_ref
        """, (edition,),
    ).fetchall()
    return rows


def _score(conn, version_row, blind_rows):
    templates, weights = _load(conn, version_row)
    correct = errors = 0
    details = []
    for row in blind_rows:
        fit = predict(templates, weights, row["scan"])
        top = fit["nearest"][0]
        # 认对 = 页码正确且朝向（0°）正确；其余均计为一次错认
        ok = bool(fit["clear_match"]) and top["leaf_no"] == row["leaf_no"] and top["rotation"] == 0
        correct += int(ok)
        errors += int(not ok)
        details.append({"sample_ref": row["sample_ref"], "expected_leaf": row["leaf_no"],
                        "predicted_leaf": top["leaf_no"], "rotation": top["rotation"],
                        "clear_match": fit["clear_match"], "correct": ok})
    return correct, errors, details


def evaluate(conn, edition, candidate_id, actor):
    conn.execute("SELECT 1 FROM picture_editions WHERE code=%s FOR UPDATE", (edition,)).fetchone()
    candidate = get_version(conn, candidate_id, lock=True)
    if candidate["edition"] != edition:
        raise DomainError(409, "Candidate model belongs to another printing")
    if candidate["status"] != "candidate":
        raise DomainError(409, "Only a candidate model can be blind-tested")
    baseline = active_version(conn, edition, lock=True)
    blind_rows = _blind_rows(conn, edition)
    if not blind_rows:
        raise DomainError(409, "Blind-test samples are required before evaluation")
    blind_sha = _digest([dict(row) for row in blind_rows])
    cand_correct, cand_errors, detail = _score(conn, candidate, blind_rows)
    base_correct, base_errors, _ = _score(conn, baseline, blind_rows)
    # 同一批盲测采点：错认次数不增、认对次数不减
    passed = cand_errors <= base_errors and cand_correct >= base_correct
    return conn.execute(
        """
        INSERT INTO blind_evaluations
          (edition,candidate_version,baseline_version,candidate_sha256,baseline_sha256,blind_sha256,sample_count,
           candidate_correct,baseline_correct,candidate_errors,baseline_errors,passed,detail,created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *
        """,
        (edition, candidate["id"], baseline["id"], candidate["training_sha256"],
         baseline["training_sha256"], blind_sha, len(blind_rows),
         cand_correct, base_correct, cand_errors, base_errors, passed, Jsonb(detail), actor),
    ).fetchone()


def get_evaluation(conn, evaluation_id):
    row = conn.execute("SELECT * FROM blind_evaluations WHERE id=%s", (evaluation_id,)).fetchone()
    if row is None:
        raise DomainError(404, "Blind evaluation not found")
    return row


def _revalidate_evaluation(conn, evaluation):
    """发布前复核：盲测采点未撤回、现用模型未换、评测仍达标。"""
    if not evaluation["valid"]:
        raise DomainError(409, "Blind evaluation is invalidated; rerun the evaluation before release")
    blind_rows = _blind_rows(conn, evaluation["edition"])
    if not blind_rows or _digest([dict(row) for row in blind_rows]) != evaluation["blind_sha256"]:
        raise DomainError(409, "Blind-test samples changed or were withdrawn; rerun the evaluation before release")
    baseline = active_version(conn, evaluation["edition"])
    if baseline["id"] != evaluation["baseline_version"]:
        raise DomainError(409, "Active model changed since the evaluation; rerun the evaluation before release")
    candidate = get_version(conn, evaluation["candidate_version"])
    if candidate["status"] != "candidate":
        raise DomainError(409, "Candidate model is no longer awaiting promotion")


def promote(conn, edition, evaluation_id, actor):
    conn.execute("SELECT 1 FROM picture_editions WHERE code=%s FOR UPDATE", (edition,)).fetchone()
    evaluation = get_evaluation(conn, evaluation_id)
    if evaluation["edition"] != edition or evaluation["candidate_version"] is None:
        raise DomainError(409, "Evaluation does not belong to this printing")
    if not evaluation["passed"]:
        raise DomainError(409, "Blind evaluation did not meet the non-regression bar")
    _revalidate_evaluation(conn, evaluation)
    candidate = get_version(conn, evaluation["candidate_version"], lock=True)
    # 一次性切换：旧在用版退役，候选版成为唯一在用版
    conn.execute(
        "UPDATE page_model_versions SET status='retired' WHERE edition=%s AND status='active'",
        (edition,),
    )
    conn.execute(
        "UPDATE page_model_versions SET status='active',promoted_at=now() WHERE id=%s",
        (candidate["id"],),
    )
    _invalidate(conn, reason=f"active model replaced by {candidate['version']} via {actor}")
    return conn.execute("SELECT * FROM page_model_versions WHERE id=%s", (candidate["id"],)).fetchone()
