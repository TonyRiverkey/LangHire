# Matching rubric

LangHire uses `evidence-preferences-v1`. A score is a suitability index, not an
interview probability. Title similarity and keyword counts do not produce scores.

The configured model maps 3–16 material posting requirements to resume sections,
saved profile evidence, confirmed Q&A answers and caveats. Each requirement has
a continuous posting quotation, evidence IDs, explanation and coverage. Required
requirements carry weight 3, preferred requirements weight 1. Supported coverage
earns 1, partial/transferable coverage 0.5, unknown or explicitly absent coverage 0.
Unknown means unproven, not evidence the candidate lacks the skill. Review the
underlying map; model judgments remain imperfect.

The deterministic score combines:

- **60% evidence coverage**, including required tenure, credentials and actual
  ownership/seniority, not simply familiar tools or an attractive title.
- **30% candidate interest**. The latest explicit 0–5 interest rating is used
  exactly. For unrated jobs, four dimensions (work content, level, industry,
  working conditions) are estimated from explicit user reasons, with neutral
  defaults and no invented candidate rating. Capability is not preference.
- **10% practical fit**, covering employment type, location, pay, mandatory
  credentials and stated availability. Unknown constraints receive half credit
  and stay visible. Full-time alone cannot establish permanent employment.

A supported firm constraint failure produces score 0 regardless of interest.
Explicit candidate rejections remain skipped. Automatically skipped records may
return to their previous queue status when a current review clears the configured
minimum. Application history and active attempts are never reclassified.

`POST /jobs/review-matches` explicitly uses the configured provider. It reviews
eligible saved jobs, including automatic skips, with bounded concurrency. Results
are guarded against concurrent profile/feedback/job changes. Failed reviews expose
an error and never replace the original evidence or documents. Native LinkedIn
collection also attempts this assessment; failures save the job as unscored.
Manual or other-source jobs can be reviewed using the same button.

`POST /jobs/rescore` only recomputes stored current assessments and never calls a
provider. Profile, confirmed Q&A, main-resume, posting or preference-feedback changes
invalidate assessments. A new calendar day also requires review for deadline
freshness. GET /jobs hides stale scores. Unscored jobs are not automatically skipped;
they must be assessed before application approval. Unresolved firm eligibility
checks must also be resolved before approval. Documents are never generated,
approved or submitted by matching.

The Jobs queue shows the components, requirement map, exclusions and open checks.
Personal evidence, ratings, backups and assessment outputs belong in the private
data directory or ignored output files, never in source control. No candidate or
employer-specific weights or exceptions belong in matching code.
