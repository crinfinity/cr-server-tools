# CR Server Tools — agent instructions

Apply the owner-approved CR Development Workflow v1.0.0 pinned to crinfinity/cr-dev-workflow commit c66e5c65a4a1ed88afb0d76a33d6d855fe134a9e. Read AGENTS.md, DEVELOPMENT-WORKFLOW.md, REASONING-POLICY.md, REPORTING-POLICY.md at that exact revision. See README.md, docs-workflow-1.1.md and docs-workflow-1.2.md for project contracts and acceptance.

Preserve legacy site/project schemas, deploy keys, WordPress ServiceControl and existing runtime versions. No automatic adoption, destructive Git recovery, credential change, website/Oracle mutation, main merge, release/tag or activation without explicit authority. Keep server-specific private paths, keys and secrets outside Git. Distinguish fixture tests and actual host acceptance. Candidate development is not deployment authority.

## Mandatory local synchronization
Before server deployment or upgrade, verify Windows Local is synchronized to the exact approved Git revision, correct branch and clean working tree. Record owner evidence. Repeat after main promotion/release metadata changes. Never assume local access or silently discard edits. Deployment may use the exact previously qualified implementation tree when only reviewed documentation changes follow, with explicit evidence mapping.
