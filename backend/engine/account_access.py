"""Private account actions: scoped logins and bounded Gmail verification.

Neither passwords nor mailbox messages are returned to an agent. New credentials
are entered by the user during first-time account setup, not by these actions.
"""
from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timezone
from urllib.parse import unquote, urlsplit

from core import employer_accounts as accounts
from core.config import load_settings
from core.email_verification import mailbox_matches, select_verification, verification_search


class VerificationPrivacyError(RuntimeError):
    """Stop the application rather than expose a mailbox or uncleared code to the agent."""


GMAIL_IDENTITY = r"""() => {
  const account = Array.from(document.querySelectorAll('a[aria-label],button[aria-label]'))
    .find(el => /Google Account:/i.test(el.getAttribute('aria-label') || '') ||
      /^https:\/\/accounts\.google\.com\/SignOutOptions/.test(el.href || ''));
  return {url:location.href, identity:account?.getAttribute('aria-label') || ''};
}"""
GMAIL_ROWS = r"""(query) => {
  const search = document.querySelector('input[name="q"]');
  if (!search || search.value !== query) return [];
  return Array.from(document.querySelectorAll('[role="main"] tr.zA'))
  .filter(el => el.getClientRects().length).slice(0, 3).map((el, index) => ({index,
    sender:el.querySelector('[email]')?.getAttribute('email') || '',
    subject:el.querySelector('.bog')?.textContent || ''}));
}"""
GMAIL_OPEN = r"""(index) => {
  const row = Array.from(document.querySelectorAll('[role="main"] tr.zA')).filter(el => el.getClientRects().length)[index];
  if (!row) return false; row.click(); return true;
}"""
GMAIL_MESSAGE = r"""() => {
  const cards = Array.from(document.querySelectorAll('.adn.ads')).filter(el => el.getClientRects().length && el.querySelector('.a3s'));
  const card = cards[cards.length-1];
  if (!card) return null;
  const date = Date.parse(card.querySelector('.g3[title]')?.getAttribute('title') || '');
  const body = card.querySelector('.a3s');
  return {id:card.getAttribute('data-message-id') || card.id || '',
    sender:card.querySelector('.gD[email]')?.getAttribute('email') || '',
    recipients:Array.from(card.querySelectorAll('.g2[email]')).map(el => el.getAttribute('email')),
    received_at:Number.isFinite(date) ? new Date(date).toISOString() : '',
    subject:document.querySelector('h2.hP')?.textContent || '', body:body?.innerText || '',
    links:Array.from(body?.querySelectorAll('a[href]') || []).map(el => ({text:el.innerText, url:el.href}))};
}"""


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


async def _close(browser, page):
    try:
        result = await browser.cdp_client.send.Target.closeTarget(params={'targetId': page._target_id})
        if result.get('success') is False:
            raise RuntimeError()
    except Exception:
        raise VerificationPrivacyError('Could not close the private verification tab. Close it manually before continuing.') from None


async def read_verification(browser, account, mailbox, started_at, consumed):
    now = datetime.now(timezone.utc)
    url = verification_search(account, mailbox, started_at, now)
    page = await browser.new_page(url)
    try:
        for _ in range(10):
            identity = _json(await page.evaluate(GMAIL_IDENTITY)) or {}
            identity_url = urlsplit(identity.get('url', ''))
            if identity_url.scheme != 'https' or identity_url.hostname != 'mail.google.com':
                raise ValueError('Sign in to the configured Gmail account in Settings first.')
            if mailbox_matches(identity.get('identity', ''), mailbox):
                break
            await asyncio.sleep(.5)
        else:
            raise ValueError('Could not confirm the connected Gmail identity. Sign in to the configured mailbox first.')
        rows = []
        for _ in range(10):
            query = unquote(urlsplit(url).fragment.removeprefix('search/'))
            rows = _json(await page.evaluate(GMAIL_ROWS, query)) or []
            if rows:
                break
            await asyncio.sleep(.5)
        messages = []
        for row in rows:
            domain = row.get('sender', '').lower().rsplit('@', 1)[-1]
            if (not any(domain == d or domain.endswith('.' + d) for d in account['sender_domains'])
                    or not re.search(r'verif|activat|confirm|code', row.get('subject', ''), re.I)):
                continue
            await page.evaluate(GMAIL_OPEN, row['index'])
            for _ in range(10):
                message = _json(await page.evaluate(GMAIL_MESSAGE))
                if message:
                    messages.append(message)
                    break
                await asyncio.sleep(.3)
            # Search order is newest first. Never open unrelated messages or older conversations.
            if messages:
                break
        return select_verification(messages, account, started_at, datetime.now(timezone.utc), consumed)
    finally:
        await _close(browser, page)


async def _node(browser, page, index):
    node = await browser.get_element_by_index(index)
    if node is None or getattr(node, 'target_id', page._target_id) != page._target_id:
        raise ValueError('The account form changed. Refresh it before continuing.')
    return node, await page.get_element(node.backend_node_id)


async def fill_login(browser, job_url, email_index, password_index):
    if not load_settings().get('employer_accounts_enabled'):
        raise ValueError('Enable employer account assistance in Settings first.')
    page = await browser.get_current_page()
    if page is None:
        raise ValueError('Open the employer sign-in form first.')
    account = accounts.account_for_job(job_url, await page.get_url())
    if account['status'] != 'ready':
        raise ValueError('Finish first-time account setup in Settings, then mark the account ready. Never overwrite an existing password.')
    registration = _json(await page.evaluate(r"""() => Array.from(document.querySelectorAll('input[type="password"]'))
      .filter(el => el.getClientRects().length).some(el => el.autocomplete === 'new-password') ||
      Array.from(document.querySelectorAll('input[type="password"]')).filter(el => el.getClientRects().length).length > 1"""))
    if registration:
        raise ValueError('This is an account creation or password-change form. Complete new-password entry manually; saved logins are not reused here.')
    email_node, email_element = await _node(browser, page, email_index)
    password_node, password_element = await _node(browser, page, password_index)
    if (getattr(email_node, 'tag_name', '').lower() != 'input'
            or (password_node.attributes or {}).get('type', '').lower() != 'password'):
        raise ValueError('Choose the employer account email and password fields.')
    if not accounts.same_scope(await page.get_url(), account):
        raise ValueError('Employer sign-in address changed. No credentials were entered.')
    await email_element.fill(account.get('username') or account['email'])
    if not accounts.same_scope(await page.get_url(), account):
        raise ValueError('Employer sign-in address changed after entering the email. No password was entered.')
    await password_element.fill(accounts.password_for(account))
    return 'Filled this employer\'s saved sign-in fields. No password was returned to the agent.'


async def verify_email(browser, job_url, started_at, consumed, *, code_index=None, verify_index=None):
    settings = load_settings()
    if not settings.get('employer_accounts_enabled') or not settings.get('email_otp_via_gmail'):
        raise ValueError('Enable employer account assistance and Gmail verification in Settings first.')
    page = await browser.get_current_page()
    if page is None:
        raise ValueError('Open the employer verification form first.')
    account = accounts.account_for_job(job_url, await page.get_url())
    mailbox = settings.get('verification_mailbox', '').strip()
    if (code_index is None) != (verify_index is None):
        raise ValueError('For a code, select both the code field and its Verify button.')
    code_element = button_element = None
    if code_index is not None:
        code_node, code_element = await _node(browser, page, code_index)
        button_node, button_element = await _node(browser, page, verify_index)
        code_attrs = code_node.attributes or {}
        button_label = ' '.join(str(v) for v in (button_node.attributes or {}).values())
        button_label += ' ' + (getattr(button_node, 'get_all_children_text', lambda **kw: '')(max_depth=2) or '')
        if (getattr(code_node, 'tag_name', '').lower() != 'input'
                or code_attrs.get('type', 'text') not in ('text', 'number', 'tel', 'password')
                or not re.search(r'verif|confirm|activat', button_label, re.I)
                or re.search(r'apply|application|register|create account', button_label, re.I)):
            raise ValueError('Select the email-code field and a verification control, not an application submission control.')
    token = await read_verification(browser, account, mailbox, started_at, consumed)
    if not accounts.same_scope(await page.get_url(), account):
        raise ValueError('The employer verification address changed. Nothing was entered.')
    if token['code']:
        if code_element is None:
            raise ValueError('This email contains a code. Select the code field and Verify button, then retry.')
        try:
            await code_element.fill(token['code'])
            consumed.add(token['id'])
            await button_element.click()
        finally:
            # Codes must not remain in the next agent snapshot or conversation history.
            try:
                await code_element.fill('')
            except Exception:
                field_id, field_name = code_attrs.get('id'), code_attrs.get('name')
                if not field_id and not field_name:
                    raise VerificationPrivacyError('Check verification manually before continuing; the code field could not be cleared safely.') from None
                remaining = _json(await page.evaluate(r"""(spec) => {
                  const field = spec.id ? document.getElementById(spec.id) : Array.from(document.querySelectorAll('input'))
                    .find(el => el.name === spec.name);
                  return Boolean(field && field.value);
                }""", {'id': field_id, 'name': field_name}))
                if remaining:
                    raise VerificationPrivacyError('Check verification manually before continuing; the code field could not be cleared safely.') from None
        return 'Entered the employer verification code and activated its verification control. Check the page for confirmation.'
    if code_element is not None:
        raise ValueError('This email uses an activation link. Retry verification without a code field.')
    activation = await browser.new_page()
    try:
        await activation.goto(token['link'])
        if not accounts.same_scope(await activation.get_url(), account):
            raise ValueError('Activation redirected outside the approved employer. Finish verification manually.')
        consumed.add(token['id'])
    finally:
        await _close(browser, activation)
    return 'Opened the employer-scoped activation link. Return to the application and check account status; no application was submitted.'
