"""Jobs, application records and the CSV export."""
from __future__ import annotations

import csv
import io
import asyncio
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

from core import db
from core.config import load_profile
from core.job_dates import posting_date_fields
from core.shared_config import validate_job_url
from engine.matching import match_score, score_updates, minimum_match_score
from models import JobAddRequest, JobsDeleteRequest, JobStatusUpdate

from .common import api_error

router = APIRouter()
_match_review_lock = asyncio.Lock()

STAT_KEYS = ("pending", "applied", "failed", "blocked", "in_progress", "skipped", "needs_input")


@router.get("/jobs")
async def get_jobs(status: Optional[str] = Query(None), search: Optional[str] = Query(None),
                   limit: int = Query(500, ge=1, le=10000)):
    result = []
    from engine.match_review import build_context, current_assessment
    profile = load_profile()
    context = build_context(profile)
    q = (search or "").lower()
    for url, job in db.read_jobs().items():
        job["url"] = url
        if status and job.get("status") != status:
            continue
        if q and q not in (job.get("title") or "").lower() and q not in (job.get("company") or "").lower():
            continue
        assessment = current_assessment(job, profile, context)
        job['match_score'] = match_score(job, profile, context)
        job['match_review_status'] = 'current' if assessment else 'needs_review'
        job.update(posting_date_fields(job))
        result.append(job)
    result.sort(key=lambda j: j.get("collected_at") or "", reverse=True)
    return result[:limit]


@router.get("/jobs/stats")
async def get_job_stats():
    counts = db.job_counts()
    stats = {"total": sum(counts.values()), **{k: 0 for k in STAT_KEYS}}
    for k, v in counts.items():
        if k in stats:
            stats[k] = v
    return stats


@router.get("/jobs/export")
async def export_jobs_csv():
    from engine.match_review import build_context
    profile = load_profile()
    context = build_context(profile)
    rows = list(db.read_jobs().values())
    rows.sort(key=lambda j: (j.get("applied_at") or "", j.get("collected_at") or ""), reverse=True)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Date Applied", "Date Collected", "Job Title", "Company", "Location", "Status",
                     "Source", "Easy Apply", "Match", "URL"])
    for j in rows:
        score = match_score(j, profile, context)
        writer.writerow([
            j.get("applied_at") or "", j.get("collected_at") or "", j.get("title") or "",
            j.get("company") or "", j.get("location") or "", j.get("status") or "", j.get("source") or "",
            "" if j.get("easy_apply") is None else ("yes" if j.get("easy_apply") else "no"),
            "" if score is None else score,
            j.get("url") or "",
        ])
    return StreamingResponse(
        iter([buf.getvalue()]), media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="langhire-jobs.csv"'},
    )


@router.put("/jobs/status")
async def update_job_status(body: JobStatusUpdate):
    url = body.url.strip()
    job = db.get_job(url)
    if job is None:
        return api_error("not_found", "Job not found", 404)
    score = match_score(job, load_profile())
    if body.status == 'pending' and score is None:
        return api_error('match_needs_review', 'Review matches against the current profile first.', 409)
    if body.status == 'pending' and score is not None and (score < minimum_match_score() or
            (job.get('match_assessment') or {}).get('breakdown', {}).get('blockers')):
        return api_error('match_below_minimum', 'This job is below the minimum match score in Settings.', 409)
    db.update_job(url, status=body.status, error=None, skip_source='manual' if body.status == 'skipped' else None,
                  skip_reason=None, skip_previous_status=None, **({'match_score':score} if body.status=='pending' else {}))
    return {"success": True, "url": url, "status": body.status}


@router.post("/jobs/add")
async def add_job_manually(body: JobAddRequest):
    url = body.url.strip()
    if not validate_job_url(url):
        return api_error("invalid_url", "Invalid or internal URL", 400)
    if db.get_job(url) is not None:
        return api_error("duplicate", "Job already exists in the queue", 409)
    fetched: dict = {}
    if not (body.title.strip() and body.company.strip() and body.description.strip()):
        from engine.job_meta import fetch_job_meta
        fetched = await fetch_job_meta(url)  # what the user typed always wins
    job: dict = {
        "url": url,
        "title": body.title.strip() or fetched.get("title") or "Manually Added",
        "company": body.company.strip() or fetched.get("company", ""),
        "location": body.location.strip() or fetched.get("location", ""),
        "description": body.description.strip() or fetched.get("description", ""),
        **posting_date_fields(fetched),
        "easy_apply": None,
        "status": "pending",
        "source": body.source or "manual",
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "applied_at": None,
        "error": None,
    }
    job.update(score_updates(job, load_profile()))
    db.add_jobs([job])
    from resume.questions import publish_job_questions
    publish_job_questions(job)
    return {"success": True, "url": url, "fetched": sorted(fetched)}


@router.delete("/jobs")
async def delete_jobs(body: JobsDeleteRequest):
    existing = {u for u in body.urls if db.get_job(u) is not None}
    db.delete_jobs(list(existing))
    return {"success": True, "deleted": len(existing)}


@router.post("/jobs/rescore")
async def rescore_jobs():
    """Recompute match scores (after the profile changes)."""
    profile = load_profile()
    minimum = minimum_match_score()
    n = 0
    for url, job in db.read_jobs().items():
        if db.update_job(url, if_unchanged={'status':job.get('status'), 'description':job.get('description'),
                                          'skip_source':job.get('skip_source')}, **score_updates(job, profile, minimum)):
            n += 1
    return {"success": True, "rescored": n}


@router.post('/jobs/review-matches')
async def review_matches():
    """Explicit provider-backed review; recomputation alone never incurs model calls."""
    from core.config import load_llm_settings
    from core.llm_factory import create_llm
    from engine.match_review import assess_job, build_context, current_assessment
    if _match_review_lock.locked():
        return api_error('review_running', 'A match review is already running.', 409)
    async with _match_review_lock:
        profile = load_profile()
        context = build_context(profile)
        llm = create_llm(load_llm_settings())
        semaphore = asyncio.Semaphore(2)
        results = []

        async def review(url, job):
            if job.get('status') in ('applied', 'in_progress'):
                return
            if (job.get('user_decision') or {}).get('decision') == 'declined' or (
                    job.get('status') == 'skipped' and job.get('skip_source') != 'match_threshold'):
                return
            async with semaphore:
                try:
                    assessment = current_assessment(job, profile, context) or await assess_job(job, profile, llm, context)
                    if build_context(load_profile())['revision'] != context['revision']:
                        raise ValueError('Candidate evidence or feedback changed; retry review.')
                    revised = {**job, 'match_assessment': assessment}
                    fields = {'match_assessment': assessment, 'match_review_error': None,
                              **score_updates(revised, profile, context=context)}
                    if not db.update_job(url, if_unchanged={'updated_at': job.get('updated_at')}, **fields):
                        raise ValueError('Job changed during review; retry.')
                    results.append({'url': url, 'score': fields['match_score']})
                except Exception as exc:
                    db.update_job(url, if_unchanged={'updated_at': job.get('updated_at')}, match_review_error=str(exc))
                    results.append({'url': url, 'error': str(exc)})
        await asyncio.gather(*(review(u, j) for u, j in db.read_jobs().items()))
        return {'success': not any('error' in r for r in results),
                'reviewed': sum('score' in r for r in results), 'results': results}


@router.get("/applications")
async def list_applications(job_url: Optional[str] = Query(None), limit: int = Query(100, ge=1, le=1000)):
    """Application records: answers given, resume used, screenshot, outcome, cost."""
    return db.list_applications(job_url=job_url, limit=limit)


@router.get("/applications/ats")
async def ats_success_rates():
    """Success rate and average cost per applicant tracking system."""
    return db.ats_success_rates()
