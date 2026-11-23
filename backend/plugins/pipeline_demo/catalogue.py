"""Trace events the stories listen for (design section 4.3).

This is the contract with the features of phases 1b–6: each feature emits its
event with ``kernel.trace.emit(name, plain=..., technical={...}, pillar=...)``
and includes the listed technical fields.
"""

EVENTS = {
    "intake.dataset_loaded": {"pillar": "intake", "fields": ["dataset_id", "rows", "columns"]},
    "intake.identifiers_reviewed": {"pillar": "intake", "fields": ["dataset_id", "direct", "quasi", "special"]},
    "intake.pseudonyms_viewed": {"pillar": "intake", "fields": ["dataset_id", "algorithm"]},
    "standardise.mapping_saved": {"pillar": "standardisation", "fields": ["dataset_id", "mapped_columns", "unmapped_columns"]},
    "standardise.units_harmonised": {"pillar": "standardisation", "fields": ["dataset_id", "converted_values", "concepts"]},
    "standardise.value_issues_resolved": {"pillar": "standardisation", "fields": ["dataset_id", "issues", "resolved"]},
    "fair.metadata_saved": {"pillar": "fair", "fields": ["dataset_id", "filled_fields"]},
    "fair.score_computed": {"pillar": "fair", "fields": ["dataset_id", "score"]},
    "fair.identifier_minted": {"pillar": "fair", "fields": ["dataset_id", "identifier", "licence"]},
    "gdpr.risk_assessed": {"pillar": "gdpr", "fields": ["dataset_id", "k", "p29", "at_risk"]},
    "gdpr.k_anonymity_reached": {"pillar": "gdpr", "fields": ["dataset_id", "k"]},
    "gdpr.noise_applied": {"pillar": "gdpr", "fields": ["dataset_id", "epsilon"]},
    "fl.training_finished": {"pillar": "fl", "fields": ["task_id", "kind", "sites", "rounds", "epsilon_spent"]},
    "fl.site_added": {"pillar": "fl", "fields": ["task_id", "sites"]},
    "fl.vertical_finished": {"pillar": "fl", "fields": ["task_id", "parties", "matched"]},
    "fl.site_file_added": {"pillar": "fl", "fields": ["task_id", "sites"]},
    "passport.downloaded": {"pillar": "finale", "fields": ["dataset_id", "format"]},
    "feedback.submitted": {"pillar": "finale", "fields": []},
}
