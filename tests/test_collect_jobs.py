import asyncio
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from unittest.mock import AsyncMock

import pytest

from core import db, job_capture
from engine import linkedin as collector, prompts
from engine.events import RunContext
from resume import job_review


@pytest.fixture
def environment(data_dir, monkeypatch):
    existing = {"https://www.linkedin.com/jobs/view/9999999999/": {"title": "Existing", "status": "pending"}}
    db.write_jobs(existing)
    existing = db.read_jobs()
    monkeypatch.setattr(collector.sc, "get_llm", lambda: SimpleNamespace(provider="copilot"))

    async def no_cards(*args, **kwargs):
        return []

    monkeypatch.setattr(collector, "collect_cards", no_cards)
    review = {"role_fit": "relevant", "location_fit": "within_target", "closed": False,
              "role_reason": "Relevant advisory scope.", "location_evidence": "Verified city",
              "salary": {"evidence": "CAD 90,000 per year"}, "profile_questions": []}
    monkeypatch.setattr(job_review, "review_job", AsyncMock(return_value=review))
    monkeypatch.setattr('engine.match_review.assess_job', AsyncMock(return_value={}))
    monkeypatch.setattr('resume.questions.publish_job_questions', lambda job: None)
    state = SimpleNamespace(actions=["capture"], agents=[], review=review, existing=existing, native=False)
    state.final_message = "Claimed success"
    state.date_label = "Past week"

    class Page:
        def __init__(self, browser):
            self.browser = browser

        async def goto(self, url):
            self.browser.posting_url = url
            city = parse_qs(urlsplit(url).query).get('location')
            if city:
                self.browser.location = city[0]

        async def evaluate(self, script, *args):
            location = self.browser.location
            if script == job_capture.SEARCH_STATE_SCRIPT:
                return {"location": location, "dates": [state.date_label], "text": "No more results"}
            job_id = "1111111111" if "Vancouver" in location else "2222222222"
            return {"page_url": self.browser.posting_url or f"https://www.linkedin.com/jobs/search/?currentJobId={job_id}",
                    "source_job_url": f"https://www.linkedin.com/jobs/view/{job_id}/",
                    "title": "HR Business Partner", "company": "Example Employer", "location": location,
                    "metadata": f"HR Business Partner, Example Employer, {location}",
                    "description": "Real posting responsibilities and qualifications. " * 20,
                    "search_location": location, "easy_apply": False}

    class Browser:
        def __init__(self, **kwargs):
            self.location = ""
            self.posting_url = ""
            self.kill = AsyncMock()

        async def get_current_page(self):
            return Page(self)

        async def start(self):
            if not state.native:
                raise RuntimeError('Fixture forces navigation fallback')

        async def get_pages(self):
            return [Page(self)]

        async def new_page(self, url=None):
            page = Page(self)
            if url:
                await page.goto(url)
            return page

    class Agent:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.stopped = False
            self.browser = kwargs["browser_session"]
            search_url = kwargs["initial_actions"][0]["navigate"]["url"]
            self.browser.location = parse_qs(urlsplit(search_url).query)["location"][0]
            job_id = "1111111111" if self.browser.location.startswith("Vancouver") else "2222222222"
            self.browser.posting_url = search_url + f"&currentJobId={job_id}"
            state.agents.append(self)

        def stop(self):
            self.stopped = True

        async def run(self, **kwargs):
            actions = self.kwargs["tools"].registry.registry.actions
            for operation in state.actions:
                if self.stopped:
                    break
                name = "finish_search" if operation == "exhaust" else "capture_selected_job"
                action = actions[name]
                values = {"evidence": "No more results"} if operation == "exhaust" else {}
                await action.function(params=action.param_model(**values), browser_session=self.browser)
            return SimpleNamespace(is_successful=lambda: True, final_result=lambda: state.final_message, usage=None)

    monkeypatch.setattr(collector, "make_browser_session", Browser)
    monkeypatch.setattr(collector, "Agent", Agent)
    return state


PROFILE = {"target_locations": ["Vancouver, BC", "Victoria, BC"], "target_job_titles": ["HR Business Partner"]}


async def collect(title, cap, *, report=None):
    plugin = prompts.registry().get_by_name("linkedin")
    return await collector.collect_title(plugin, title, PROFILE, cap, {}, RunContext("test", "collect"),
                                         report if report is not None else {"locations": []})


async def test_separate_city_searches_capture_full_descriptions_and_preserve_existing_jobs(environment):
    report = {"locations": []}
    found = await collect("HR Business Partner", 2, report=report)
    assert found == 2
    assert [item["location"] for item in report["locations"]] == PROFILE["target_locations"]
    assert all(item["status"] == "complete" for item in report["locations"])
    saved = db.read_jobs()
    assert len(saved) == 3
    assert saved[next(iter(environment.existing))] == environment.existing[next(iter(environment.existing))]
    assert all(job["description"].startswith("Real posting") for job in saved.values() if job["title"] != "Existing")
    assert all(job["fit_review"]["role_fit"] == "relevant" for job in saved.values() if job["title"] != "Existing")
    assert len(environment.agents) == 2


async def test_model_success_without_capture_or_exhaustion_is_failure(environment):
    environment.actions = []
    report = {"locations": []}
    assert await collect("HR", 2, report=report) == 0
    assert all(item["status"] == "failed" and item["attempts"] == 1 for item in report["locations"])
    assert len(environment.agents) == 2  # one bounded fallback per city


async def test_explicit_exhausted_search_can_complete_with_no_new_jobs(environment):
    environment.actions = ["exhaust"]
    report = {"locations": []}
    assert await collect("HR", 2, report=report) == 0
    assert all(item["status"] == "complete" and item["saved"] == 0 for item in report["locations"])
    assert len(environment.agents) == 2


async def test_unrelated_unverified_and_closed_jobs_are_not_saved(environment):
    environment.review["location_fit"] = "uncertain"
    environment.actions = ["capture", "exhaust"]
    report = {"locations": []}
    assert await collect("HR", 2, report=report) == 0
    assert all(item["skipped"] == 1 for item in report["locations"])
    assert db.read_jobs() == environment.existing


async def test_cap_and_duplicate_protection(environment):
    environment.actions = ["capture"] * 5
    report = {"locations": []}
    found = await collect("HR", 1, report=report)
    assert found == 1
    assert len(environment.agents) == 1
    assert report["locations"][1]["status"] == "not_searched"


async def test_edits_made_during_ai_review_are_preserved(environment, monkeypatch):
    async def review(*args):
        db.update_job(next(iter(environment.existing)), status="applied")
        return environment.review
    monkeypatch.setattr(job_review, "review_job", review)
    await collect("HR", 1)
    assert db.read_jobs()[next(iter(environment.existing))]["status"] == "applied"


async def test_login_blocker_is_reported_without_retry(environment):
    environment.actions = []
    environment.final_message = "LinkedIn requires sign-in."
    report = {"locations": []}
    await collect("HR", 2, report=report)
    assert all(item["status"] == "blocked" and item["attempts"] == 1 for item in report["locations"])


async def test_finished_capture_callbacks_cannot_write_late_or_use_next_city(environment):
    await collect("HR", 2)
    before = db.read_jobs()
    first_agent = environment.agents[0]
    action = first_agent.kwargs["tools"].registry.registry.actions["capture_selected_job"]
    with pytest.raises(asyncio.CancelledError):
        await action.function(params=action.param_model(), browser_session=first_agent.browser)
    assert db.read_jobs() == before


async def test_fast_capture_checks_city_and_reads_the_actual_posting(environment, monkeypatch):
    environment.native = True
    async def cards(browser, url, want, *, page=None):
        browser.location = parse_qs(urlsplit(url).query)["location"][0]
        job_id = "1111111111" if browser.location.startswith("Vancouver") else "2222222222"
        return [{"url": f"https://www.linkedin.com/jobs/view/{job_id}/", "title": "Untrusted card title"}]

    monkeypatch.setattr(collector, "collect_cards", cards)
    assert await collect("HR", 2) == 2
    assert not environment.agents
    saved = [job for job in db.read_jobs().values() if job["title"] != "Existing"]
    assert all(job["title"] == "HR Business Partner" and job["description_source"] == job["url"] for job in saved)
    assert {job["search_location"] for job in saved} == set(PROFILE["target_locations"])


async def test_identical_rejected_posting_is_reviewed_once_per_run(environment, monkeypatch):
    environment.native = True
    environment.review['role_fit'] = 'unrelated'
    async def cards(browser, url, want, *, page=None):
        job_id = '1111111111' if browser.location.startswith('Vancouver') else '2222222222'
        return [{'url': f'https://www.linkedin.com/jobs/view/{job_id}/'}]
    monkeypatch.setattr(collector, 'collect_cards', cards)
    ctx = RunContext('test-cache', 'collect')
    plugin = prompts.registry().get_by_name('linkedin')
    for title in ['Generalist', 'Manager']:
        await collector.collect_title(plugin, title, PROFILE, 0, {}, ctx, {'locations': []})
    assert job_review.review_job.await_count == 2
    assert not environment.agents
    assert db.read_jobs() == environment.existing


async def test_guest_limit_reports_sign_in_without_repeating_browser_fallback(environment, monkeypatch):
    environment.native = True
    async def state(browser, *, page=None):
        return {'location': browser.location, 'dates': ['Past week'], 'text': '',
                'result_count': 90, 'rendered_count': 60, 'has_next_page': False, 'login_required': True}
    monkeypatch.setattr(job_capture, 'search_state', state)
    report = {'locations': []}
    assert await collect('HR', 0, report=report) == 0
    assert all(row['status'] == 'blocked' and 'sign-in required' in row['reason'] for row in report['locations'])
    assert not environment.agents


async def test_provider_rate_limit_stops_city_instead_of_reviewing_every_card(environment, monkeypatch):
    environment.native = True
    async def cards(browser, *args, **kwargs):
        job_id = '1111111111' if browser.location.startswith('Vancouver') else '2222222222'
        return [{'url': f'https://www.linkedin.com/jobs/view/{job_id}/'},
                {'url': 'https://www.linkedin.com/jobs/view/3333333333/'}]
    monkeypatch.setattr(collector, 'collect_cards', cards)
    job_review.review_job.side_effect = RuntimeError('Copilot rate limit. Try later.')
    report = {'locations': []}
    assert await collect('HR', 0, report=report) == 0
    assert all(row['status'] == 'blocked' for row in report['locations'])
    assert job_review.review_job.await_count == 2
    assert not environment.agents


async def test_fast_path_follows_next_page_before_declaring_exhaustion(environment, monkeypatch):
    environment.native = True
    monkeypatch.setattr(collector.asyncio, 'sleep', AsyncMock())
    search_page = SimpleNamespace(page_number=0)
    async def next_page():
        search_page.page_number += 1
    next_button = SimpleNamespace(click=AsyncMock(side_effect=next_page))
    search_page.get_elements_by_css_selector = AsyncMock(return_value=[next_button])
    def state():
        return {'location': 'Vancouver, BC', 'dates': ['Past week'], 'text': '',
                'result_count': 2, 'rendered_count': 1, 'has_next_page': search_page.page_number == 0}
    monkeypatch.setattr(collector, '_verified_search_page', AsyncMock(return_value=(search_page, state())))
    monkeypatch.setattr(job_capture, 'search_state', AsyncMock(side_effect=lambda *a, **k: state()))
    async def cards(*a, **k):
        return [{'url': f'https://www.linkedin.com/jobs/view/{1111111111 + search_page.page_number}/'}]
    monkeypatch.setattr(collector, 'collect_cards', cards)
    async def posting(browser, url, **kwargs):
        return {'url': url, 'title': 'HR Partner', 'company': 'Example', 'location': 'Vancouver, BC',
                'description': 'Real source duties. ' * 30, 'description_source': url}
    monkeypatch.setattr(collector, '_read_open_posting', posting)
    entry = {'saved': 0, 'status': 'running', 'skipped': 0}
    await collector._search_city('Vancouver, BC', 'HR', 'search-url', 0, entry, PROFILE,
        SimpleNamespace(provider='copilot'), set(), RunContext('pagination', 'collect'), {'date_posted': 'r604800'})
    assert entry['status'] == 'complete' and entry['saved'] == 2
    next_button.click.assert_awaited_once()
    assert not environment.agents


@pytest.mark.parametrize('native', [True, False], ids=['fast-path', 'same-tab-fallback'])
async def test_collect_endpoint_fourteen_days_without_explicit_title(environment, monkeypatch, native):
    from fastapi.testclient import TestClient
    import main
    from api import runs
    from core.config import save_profile

    save_profile(PROFILE)
    environment.native = native
    environment.date_label = 'Past 14 days'
    environment.actions = ['capture', 'exhaust']
    queued = []
    monkeypatch.setattr(runs, 'kill_profile_browsers', lambda: None)
    monkeypatch.setattr(runs.manager, 'is_running', lambda kind: False)
    monkeypatch.setattr(runs.manager, 'start', lambda kind, factory, *args, **kwargs: queued.append(factory))

    async def cards(browser, url, want, *, page=None):
        assert parse_qs(urlsplit(url).query)['f_TPR'] == ['r1209600']
        job_id = '1111111111' if browser.location.startswith('Vancouver') else '2222222222'
        return [{'url': f'https://www.linkedin.com/jobs/view/{job_id}/'}]

    if native:
        monkeypatch.setattr(collector, 'collect_cards', cards)
    client = TestClient(main.app)
    response = client.post('/jobs/collect', headers={'Authorization': f'Bearer {main._API_TOKEN}'},
                           json={'source': 'linkedin', 'max_jobs': 12, 'filters': {'date_posted': 'r1209600'}})
    assert response.status_code == 200 and response.json()['success']
    assert len(queued) == 1
    result = await queued[0](RunContext('test-fourteen-days', 'collect'))
    assert result['collected'] == 2
    assert result['report']['status'] == 'complete'
    assert all(item['saved'] == 1 for item in result['report']['locations'])
    assert len(environment.agents) == (0 if native else 2)
    assert len(db.read_jobs()) == 3
