"""Trace events that complete missions in the stories (design section 4.3).

This is the contract with the features of phases 1b-6: each feature emits its
event with ``kernel.trace.emit(name, plain=..., technical={...}, pillar=...)``
and includes exactly the listed field names, with the listed types. Events that
only feed the "behind the scenes" drawer (for example the training-contract
check) are not listed here; the phase that adds them registers them.

``fields`` maps each technical field to its type (int, float, str or bool).
``data_fields`` lists every field that can hold a data value; these are
stripped before anything reaches the chat guide. Column groups are always
counts, never column names. ``task_id`` is a string because both
``_fd.fl_tasks.id`` and ``_fd.vfl_tasks.id`` are UUIDs; ``dataset_id`` is an
integer (``_fd.metadata_tables.id``).
"""

EVENTS = {
    "intake.dataset_loaded": {
        "pillar": "intake",
        "fields": {"dataset_id": int, "rows": int, "columns": int},
        "data_fields": [],
    },
    "intake.identifiers_reviewed": {
        "pillar": "intake",
        "fields": {"dataset_id": int, "direct": int, "quasi": int, "special": int},
        "data_fields": [],
    },
    "intake.pseudonyms_viewed": {
        "pillar": "intake",
        "fields": {"dataset_id": int, "algorithm": str, "example_before": str, "example_after": str},
        "data_fields": ["example_before", "example_after"],
    },
    "standardise.mapping_saved": {
        "pillar": "standardisation",
        "fields": {"dataset_id": int, "mapped_columns": int, "unmapped_columns": int},
        "data_fields": [],
    },
    "standardise.units_harmonised": {
        "pillar": "standardisation",
        "fields": {"dataset_id": int, "converted_values": int, "concepts": int},
        "data_fields": [],
    },
    "standardise.value_issues_resolved": {
        "pillar": "standardisation",
        "fields": {"dataset_id": int, "issues": int, "resolved": int},
        "data_fields": [],
    },
    "fair.metadata_saved": {
        "pillar": "fair",
        "fields": {"dataset_id": int, "filled_fields": int},
        "data_fields": [],
    },
    "fair.score_computed": {
        "pillar": "fair",
        "fields": {"dataset_id": int, "score": int},
        "data_fields": [],
    },
    "fair.identifier_minted": {
        "pillar": "fair",
        "fields": {"dataset_id": int, "identifier": str, "licence": str},
        "data_fields": [],
    },
    "gdpr.risk_assessed": {
        "pillar": "gdpr",
        "fields": {"dataset_id": int, "k": int, "p29": float, "at_risk": int},
        "data_fields": [],
    },
    "gdpr.k_anonymity_reached": {
        "pillar": "gdpr",
        "fields": {"dataset_id": int, "k": int},
        "data_fields": [],
    },
    "gdpr.noise_applied": {
        "pillar": "gdpr",
        "fields": {"dataset_id": int, "epsilon": float},
        "data_fields": [],
    },
    "fl.training_finished": {
        "pillar": "fl",
        "fields": {
            "task_id": str, "dataset_id": int, "kind": str, "status": str,
            "sites": int, "rounds": int, "epsilon_spent": float,
        },
        "data_fields": [],
    },
    "fl.site_added": {
        "pillar": "fl",
        "fields": {"task_id": str, "sites": int},
        "data_fields": [],
    },
    "fl.vertical_finished": {
        "pillar": "fl",
        "fields": {"task_id": str, "parties": int, "matched": int},
        "data_fields": [],
    },
    "fl.site_file_added": {
        "pillar": "fl",
        "fields": {"task_id": str, "sites": int},
        "data_fields": [],
    },
    "passport.downloaded": {
        "pillar": "finale",
        "fields": {"dataset_id": int, "format": str},
        "data_fields": [],
    },
    "feedback.submitted": {"pillar": "finale", "fields": {}, "data_fields": []},
}
