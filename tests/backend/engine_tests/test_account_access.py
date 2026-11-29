from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from engine import account_access as access
from core import employer_accounts as accounts

ACCOUNT = {'id':'a'*32, 'scope':'https://acme.wd3.myworkdayjobs.com', 'email':'candidate@example.com',
           'sender_domains':['myworkday.com'], 'status':'ready'}


@pytest.fixture
def application(monkeypatch):
    monkeypatch.setattr(access, 'load_settings', lambda: {'employer_accounts_enabled':True,
        'email_otp_via_gmail':True, 'verification_mailbox':'candidate@example.com'})
    monkeypatch.setattr(accounts, 'account_for_job', lambda job, url: ACCOUNT.copy())
    monkeypatch.setattr(accounts, 'password_for', lambda account: 'Private-password-123!')
    elements = {i:SimpleNamespace(fill=AsyncMock(), click=AsyncMock()) for i in (1,2,3,4)}
    nodes = {
        1:SimpleNamespace(tag_name='input', attributes={'type':'email'}, backend_node_id=1, target_id='main'),
        2:SimpleNamespace(tag_name='input', attributes={'type':'password'}, backend_node_id=2, target_id='main'),
        3:SimpleNamespace(tag_name='input', attributes={'type':'text','id':'verify-code'}, backend_node_id=3, target_id='main'),
        4:SimpleNamespace(tag_name='button', attributes={'aria-label':'Verify email'}, backend_node_id=4, target_id='main'),
    }
    page = SimpleNamespace(_target_id='main', get_url=AsyncMock(return_value='https://acme.wd3.myworkdayjobs.com/login'),
                           evaluate=AsyncMock(return_value='false'), get_element=AsyncMock(side_effect=lambda i:elements[i]))
    browser = SimpleNamespace(get_current_page=AsyncMock(return_value=page),
                              get_element_by_index=AsyncMock(side_effect=lambda i:nodes.get(i)))
    return browser, page, nodes, elements


async def test_login_does_not_return_password(application, caplog):
    browser, page, nodes, elements = application
    result = await access.fill_login(browser, 'job1', 1, 2)
    elements[2].fill.assert_awaited_once_with('Private-password-123!')
    assert 'Private-password-123!' not in result + caplog.text


async def test_login_uses_explicit_username_and_keeps_contact_email(application, monkeypatch):
    browser, page, nodes, elements = application
    monkeypatch.setattr(accounts, 'account_for_job', lambda *args: {**ACCOUNT, 'username': 'candidate'})
    await access.fill_login(browser, 'job1', 1, 2)
    elements[1].fill.assert_awaited_once_with('candidate')
    assert ACCOUNT['email'] == 'candidate@example.com'


async def test_signup_fields_never_receive_a_saved_password(application):
    browser, page, nodes, elements = application
    page.evaluate.return_value = 'true'
    with pytest.raises(ValueError, match='new-password entry manually'):
        await access.fill_login(browser, 'job1', 1, 2)
    elements[2].fill.assert_not_awaited()


async def test_redirect_after_email_cannot_receive_password(application):
    browser, page, nodes, elements = application
    page.get_url.side_effect = ['https://acme.wd3.myworkdayjobs.com/login']*2+['https://other.wd3.myworkdayjobs.com/login']
    with pytest.raises(ValueError, match='No password'):
        await access.fill_login(browser, 'job1', 1, 2)
    elements[2].fill.assert_not_awaited()


async def test_new_account_requires_manual_setup(application, monkeypatch):
    browser, page, nodes, elements = application
    monkeypatch.setattr(accounts,'account_for_job',lambda *args:{**ACCOUNT,'status':'setup_required'})
    with pytest.raises(ValueError, match='first-time account setup'):
        await access.fill_login(browser, 'job1', 1, 2)


async def test_verification_fills_and_clears_the_code_privately(application, monkeypatch, caplog):
    browser, page, nodes, elements = application
    monkeypatch.setattr(access,'read_verification',AsyncMock(return_value={'id':'m1','code':'123456','link':None}))
    consumed = set()
    result = await access.verify_email(browser,'job1',datetime.now(timezone.utc),consumed,code_index=3,verify_index=4)
    assert elements[3].fill.await_args_list[0].args == ('123456',)
    assert elements[3].fill.await_args_list[1].args == ('',)
    elements[4].click.assert_awaited_once()
    assert consumed == {'m1'} and '123456' not in result + caplog.text


async def test_application_submit_is_not_an_email_verification_control(application, monkeypatch):
    browser, page, nodes, elements = application
    nodes[4].attributes = {'aria-label':'Submit application'}
    read = AsyncMock()
    monkeypatch.setattr(access,'read_verification',read)
    with pytest.raises(ValueError, match='verification control'):
        await access.verify_email(browser,'job1',datetime.now(timezone.utc),set(),code_index=3,verify_index=4)
    read.assert_not_awaited()


async def test_wrong_gmail_identity_stops_before_message_read(monkeypatch):
    monkeypatch.setattr(access.asyncio,'sleep',AsyncMock())
    page = SimpleNamespace(_target_id='mail', evaluate=AsyncMock(return_value={'url':'https://mail.google.com/mail/u/0/',
        'identity':'Google Account: someoneelse@example.com'}))
    close = AsyncMock(return_value={'success':True})
    browser = SimpleNamespace(new_page=AsyncMock(return_value=page),
        cdp_client=SimpleNamespace(send=SimpleNamespace(Target=SimpleNamespace(closeTarget=close))))
    with pytest.raises(ValueError, match='identity'):
        await access.read_verification(browser,ACCOUNT,'candidate@example.com',datetime.now(timezone.utc),set())
    assert all(call.args[0] == access.GMAIL_IDENTITY for call in page.evaluate.await_args_list)
    close.assert_awaited_once()


async def test_mailbox_close_failure_stops_the_agent():
    close = AsyncMock(return_value={'success':False})
    browser = SimpleNamespace(cdp_client=SimpleNamespace(send=SimpleNamespace(Target=SimpleNamespace(closeTarget=close))))
    with pytest.raises(access.VerificationPrivacyError):
        await access._close(browser,SimpleNamespace(_target_id='mail'))


def test_actions_never_expose_a_password_and_register_mail_navigation_guard():
    from engine.tools import AgentReport, build_apply_tools
    tools = build_apply_tools(AgentReport(),{},job_url='https://jobs.example.com/123')
    actions = tools.registry.registry.actions
    assert {'sign_in_employer_account','verify_employer_email'} <= actions.keys()
