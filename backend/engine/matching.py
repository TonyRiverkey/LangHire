"""Evidence coverage (60%), candidate interest (30%), practical fit (10%)."""
from __future__ import annotations

from .match_review import current_assessment, score_assessment


def match_score(job: dict, profile: dict, context=None) -> int | None:
    if (job.get('user_decision') or {}).get('decision') == 'declined':
        return 0
    assessment = current_assessment(job, profile, context)
    return score_assessment(assessment, job)['score'] if assessment else None


def minimum_match_score() -> int:
    from core.config import load_settings
    return max(0, min(100, int(load_settings().get('minimum_match_score', 0) or 0)))


def score_updates(job: dict, profile: dict, minimum: int | None = None, context=None) -> dict:
    """Missing/stale reviews are unscored; retain history and explicit user skips."""
    minimum = minimum_match_score() if minimum is None else minimum
    score = match_score(job, profile, context) if context else match_score(job, profile)
    updates = {'match_score': score}
    if score is None:
        return updates
    assessment = current_assessment(job, profile, context)
    breakdown = score_assessment(assessment, job) if assessment else {}
    blocked = bool(breakdown.get('blockers'))
    status = job.get('status', 'pending')
    automatic_skip = status == 'skipped' and job.get('skip_source') == 'match_threshold'
    if (status in ('pending', 'failed', 'needs_input') or automatic_skip) and (score < minimum or blocked):
        updates.update(status='skipped', skip_source='match_threshold',
                       skip_previous_status=job.get('skip_previous_status', 'pending') if automatic_skip else status,
                       skip_reason=('Eligibility: ' + '; '.join(breakdown['blockers'])) if blocked
                       else f'Match {score}% is below the {minimum}% minimum.')
    elif automatic_skip and score >= minimum and not blocked:
        updates.update(status=job.get('skip_previous_status') or 'pending', skip_source=None,
                       skip_reason=None, skip_previous_status=None)
    return updates
