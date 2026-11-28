import copy

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import db
from core.config import save_profile
from engine.match_review import (MatchReview, build_context, validate_review,
                                 score_assessment, current_assessment)
from engine.matching import score_updates, match_score


def review():
    return MatchReview(
        requirements=[{'quote': 'Advise managers', 'importance': 'required', 'coverage': 'supported',
                       'evidence_ids': ['experience'], 'reason': 'Demonstrated advising.'},
                      {'quote': 'Lead projects', 'importance': 'required', 'coverage': 'partial',
                       'evidence_ids': ['experience'], 'reason': 'Only supported projects.'},
                      {'quote': 'Payroll ownership', 'importance': 'preferred', 'coverage': 'gap',
                       'evidence_ids': ['experience'], 'reason': 'Explicitly absent.'}],
        constraints=[{'kind': k, 'status': 'unknown', 'reason': 'Not stated.'} for k in
                     ['employment', 'location', 'salary', 'credential', 'availability']],
        preferences=[{'kind': k, 'value': 2, 'reason': 'No preference evidence.'} for k in
                     ['work_content', 'level', 'industry', 'working_conditions']], summary='Mixed fit.')


JOB = {'url': 'https://example.test/job', 'title': 'Role', 'company': 'Company', 'status': 'pending',
       'description': 'Advise managers. Lead projects. Payroll ownership.'}
CONTEXT = {'revision': 'context', 'evidence': {'experience': {'statement': 'Advises leaders; supports projects; no payroll processing.', 'status': 'confirmed'}}}


def assessment():
    return validate_review(review(), JOB, CONTEXT)


def test_weighted_coverage_not_title_or_skill_hits():
    result = score_assessment(assessment(), JOB)
    assert result['experience'] == 64  # (3 + 1.5) / 7; missing preferred payroll counted.
    assert result['preference'] == 50
    assert result['score'] == 58


def test_exact_rating_changes_interest_without_inventing_experience():
    a = score_assessment(assessment(), JOB)
    b = score_assessment(assessment(), {**JOB, 'preference_feedback': [
        {'kind': 'candidate_interest', 'rating': 5, 'scale': 5}]})
    assert b['preference'] == 100 and b['rated_by_candidate']
    assert b['experience'] == a['experience']
    assert b['score'] - a['score'] == 15


def test_enthusiasm_cannot_override_firm_constraint():
    a = assessment()
    a['constraints'][0].update(status='fail', reason='Fixed term conflicts with permanent-only.')
    assert score_assessment(a, {**JOB, 'preference_feedback': [
        {'kind': 'candidate_interest', 'rating': 5, 'scale': 5}]})['score'] == 0


@pytest.mark.parametrize('change', ['quote', 'evidence', 'inference', 'exclusion', 'employment', 'preference'])
def test_rejects_unsupported_model_output(change):
    r = review(); c = copy.deepcopy(CONTEXT)
    if change == 'quote': r.requirements[0].quote = 'An invented requirement'
    if change == 'evidence': r.requirements[0].evidence_ids = ['invented']
    if change == 'inference': c['evidence']['experience']['status'] = 'inferred'
    if change == 'exclusion': r.constraints[0].status = 'fail'
    if change == 'employment': r.constraints[0].status = 'pass'
    if change == 'preference': r.preferences[0].value = 4
    with pytest.raises(ValueError): validate_review(r, JOB, c)


def test_absent_review_does_not_auto_skip(data_dir):
    assert match_score(JOB, {}) is None
    assert score_updates(JOB, {}, 50) == {'match_score': None}


def test_changed_profile_feedback_resume_or_job_invalidates(data_dir):
    p = {'notes': 'Permanent only'}; save_profile(p)
    c = build_context(p)
    a = validate_review(review(), JOB, {**c, 'evidence': {**c['evidence'], **CONTEXT['evidence']}})
    j = {**JOB, 'match_assessment': a}; db.add_jobs([j])
    assert current_assessment(j, p)
    assert current_assessment({**j, 'description': 'Changed'}, p) is None
    assert current_assessment(j, {**p, 'notes': 'New preference'}) is None
    db.update_job(j['url'], preference_feedback=[{'kind': 'candidate_interest', 'rating': 2, 'scale': 5, 'note': 'Dislikes duties'}])
    assert current_assessment(db.get_job(j['url']), p) is None


def test_review_endpoint_preserves_documents_history_and_rejections(data_dir, monkeypatch):
    from api import jobs
    from engine import match_review
    from core import llm_factory
    save_profile({})
    original = {**JOB, 'application_documents': {'reviewed': False}, 'application_attempts': []}
    declined = {**JOB, 'url': 'https://example.test/declined', 'status': 'skipped',
                'user_decision': {'decision': 'declined'}}
    db.add_jobs([original, declined])
    async def fake(job, profile, llm, context):
        return validate_review(review(), job, {**context, 'evidence': {**context['evidence'], **CONTEXT['evidence']}})
    monkeypatch.setattr(match_review, 'assess_job', fake)
    monkeypatch.setattr(llm_factory, 'create_llm', lambda _: object())
    app = FastAPI(); app.include_router(jobs.router); client = TestClient(app)
    result = client.post('/jobs/review-matches').json()
    assert result['success'] and result['reviewed'] == 1
    j = db.get_job(JOB['url'])
    assert j['application_documents'] == original['application_documents']
    assert j['application_attempts'] == [] and j['description'] == JOB['description']
    assert db.get_job(declined['url'])['status'] == 'skipped'
    assert client.post('/jobs/review-matches').json()['reviewed'] == 1


def test_unknown_eligibility_prevents_document_approval(data_dir, monkeypatch):
    from resume.application_documents import validated_documents
    monkeypatch.setattr('engine.matching.match_score', lambda *_: 80)
    with pytest.raises(ValueError, match='Resolve eligibility'):
        validated_documents({**JOB, 'match_assessment': assessment()})


def test_review_failure_is_visible_and_preserves_existing_job(data_dir, monkeypatch):
    from api import jobs
    from core import llm_factory
    from engine import match_review
    save_profile({}); db.add_jobs([{**JOB, 'application_documents': {'reviewed': False}, 'match_score': 99}])
    async def fail(*_):
        raise ValueError('Unsupported evidence')
    monkeypatch.setattr(match_review, 'assess_job', fail)
    monkeypatch.setattr(llm_factory, 'create_llm', lambda _: object())
    app = FastAPI(); app.include_router(jobs.router); client = TestClient(app)
    result = client.post('/jobs/review-matches').json()
    assert not result['success'] and result['reviewed'] == 0
    saved = db.get_job(JOB['url'])
    assert saved['match_review_error'] == 'Unsupported evidence'
    assert saved['description'] == JOB['description'] and saved['application_documents'] == {'reviewed': False}
    shown = client.get('/jobs').json()[0]
    assert shown['match_score'] is None and shown['match_review_status'] == 'needs_review'


def test_resume_and_confirmed_answer_changes_invalidate_review(data_dir, monkeypatch):
    from core.config import save_settings
    from resume import questions
    import pymupdf
    path = data_dir / 'main.pdf'
    def write(text):
        pdf = pymupdf.open(); page = pdf.new_page(); page.insert_text((50, 50), 'EXPERIENCE\n'+text); pdf.save(path); pdf.close()
    write('HR Generalist\nAdvises managers')
    save_settings({'resume_path': str(path)})
    p = {}; c = build_context(p)
    j = {**JOB, 'match_assessment': validate_review(review(), JOB, {**c, 'evidence': {**c['evidence'], **CONTEXT['evidence']}})}
    assert current_assessment(j, p)
    write('HR Generalist\nAdvises managers and supports investigations')
    assert current_assessment(j, p) is None
    c = build_context(p); j['match_assessment']['context_revision'] = c['revision']
    monkeypatch.setattr(questions, 'answered_profile_questions', lambda: [
        {'id': 'answer-one', 'statement': 'Confirmed dated advisory example', 'status': 'confirmed'}])
    assert current_assessment(j, p) is None
