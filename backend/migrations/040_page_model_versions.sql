-- 判页模型版本：整组训练/盲测分配、盲测非回归评测与一次性切换
CREATE TABLE page_sample_groups (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    edition text NOT NULL REFERENCES picture_editions(code),
    leaf_no integer NOT NULL CHECK(leaf_no BETWEEN 1 AND 64),
    group_ref text NOT NULL,
    allocation text NOT NULL DEFAULT 'training' CHECK(allocation IN ('training','blind')),
    withdrawn boolean NOT NULL DEFAULT false,
    assigned_by text NOT NULL REFERENCES users(username),
    assigned_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(edition, leaf_no, group_ref),
    FOREIGN KEY(edition, leaf_no) REFERENCES atlas_leaves(edition, leaf_no)
);

ALTER TABLE atlas_replicates ADD COLUMN sample_group bigint REFERENCES page_sample_groups(id);

CREATE TABLE page_model_versions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    edition text NOT NULL REFERENCES picture_editions(code),
    version text NOT NULL,
    training_sha256 text NOT NULL,
    weights jsonb NOT NULL,
    status text NOT NULL DEFAULT 'candidate' CHECK(status IN ('candidate','active','retired')),
    created_by text NOT NULL REFERENCES users(username),
    created_at timestamptz NOT NULL DEFAULT now(),
    promoted_at timestamptz,
    UNIQUE(edition, version)
);
-- 同一印次至多一个在用模型
CREATE UNIQUE INDEX page_model_versions_one_active
    ON page_model_versions(edition) WHERE status = 'active';

CREATE TABLE blind_evaluations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    edition text NOT NULL REFERENCES picture_editions(code),
    candidate_version bigint NOT NULL REFERENCES page_model_versions(id),
    baseline_version bigint NOT NULL REFERENCES page_model_versions(id),
    candidate_sha256 text NOT NULL,
    baseline_sha256 text NOT NULL,
    blind_sha256 text NOT NULL,
    sample_count integer NOT NULL CHECK(sample_count > 0),
    candidate_correct integer NOT NULL,
    baseline_correct integer NOT NULL,
    candidate_errors integer NOT NULL,
    baseline_errors integer NOT NULL,
    passed boolean NOT NULL,
    detail jsonb NOT NULL,
    valid boolean NOT NULL DEFAULT true,
    invalidated_reason text,
    created_by text NOT NULL REFERENCES users(username),
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK(candidate_version <> baseline_version)
);

-- 排队判页任务钉住接单时的模型版本
ALTER TABLE jobs ADD COLUMN model_version bigint REFERENCES page_model_versions(id);
