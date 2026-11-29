"""Select only recent, employer-scoped verification messages and destinations."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone, timedelta
from email.utils import parseaddr
from urllib.parse import urlencode, quote, urlsplit, parse_qs

from core.employer_accounts import same_scope, _EMAIL
from core.shared_config import validate_job_url

_PURPOSE = re.compile(r'verif|activat|confirm.{0,30}(?:account|email)|one[ -]time|security code', re.I)
_RESET = re.compile(r'reset.{0,30}password|forgot.{0,20}password|password.{0,20}reset', re.I)
_CODE = re.compile(r'\b(?:verification code|security code|authentication code|one[ -]time (?:code|password)|'
                   r'activation code|your code|code is|code:)\s*(?:is\s*)?[:=\-]?\s*(\d{4,8})\b', re.I)


def verification_search(account: dict, mailbox: str, started_at: datetime, now: datetime) -> str:
    if not _EMAIL.fullmatch(mailbox) or not account.get('sender_domains'):
        raise ValueError('Set the Gmail mailbox and this employer\'s verification sender domains in Settings first.')
    since = max(started_at - timedelta(seconds=60), now - timedelta(minutes=15))
    senders = ' '.join('from:(' + domain + ')' for domain in account['sender_domains'])
    query = (f'to:"{account["email"]}" after:{int(since.timestamp())} '
             f'{{{senders}}} {{subject:verify subject:verification subject:activate subject:activation '
             'subject:confirm subject:code}} -subject:reset -subject:forgot')
    return 'https://mail.google.com/mail/?' + urlencode({'authuser': mailbox}) + '#search/' + quote(query, safe='')


def mailbox_matches(identity: str, mailbox: str) -> bool:
    found = re.findall(r'[A-Za-z0-9.!#$%&\'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', identity or '')
    return mailbox.lower() in {value.lower() for value in found}


def select_verification(messages: list[dict], account: dict, started_at: datetime,
                        now: datetime, consumed: set[str]) -> dict:
    """No mailbox content or token is ever part of a public return/error message."""
    earliest = max(started_at - timedelta(seconds=60), now - timedelta(minutes=15))
    candidates = []
    for message in messages:
        sender = parseaddr(message.get('sender', ''))[1].lower()
        domain = sender.rsplit('@', 1)[-1] if '@' in sender else ''
        if not any(domain == d or domain.endswith('.' + d) for d in account.get('sender_domains', [])):
            continue
        recipients = {parseaddr(value)[1].lower() for value in message.get('recipients', [])}
        if account['email'].lower() not in recipients:
            continue
        try:
            received = datetime.fromisoformat(message.get('received_at', '').replace('Z', '+00:00'))
            if received.tzinfo is None or not earliest <= received <= now + timedelta(seconds=30):
                continue
        except (ValueError, TypeError):
            continue
        subject = message.get('subject', '')
        body = message.get('body', '')
        if not _PURPOSE.search(subject) or _RESET.search(subject + '\n' + body):
            continue
        ident = hashlib.sha256((message.get('id', '') + sender + received.isoformat() + body).encode()).hexdigest()
        candidates.append((received, ident, message))
    if not candidates:
        raise ValueError('No fresh verification message matched this employer and recipient. Request a new email or verify manually.')
    candidates.sort(key=lambda row: row[0], reverse=True)
    newest = candidates[0]
    if newest[1] in consumed:
        raise ValueError('The newest verification message was already used. Request a new email before retrying.')
    if len(candidates) > 1 and candidates[1][0] == newest[0] and candidates[1][1] != newest[1]:
        raise ValueError('More than one verification message has the same time. Verify manually.')
    message = newest[2]
    codes = set(_CODE.findall(message.get('body', '')))
    links = set()
    for link in message.get('links', []):
        url = link.get('url', '')
        parts = urlsplit(url)
        redirects = [value for key, values in parse_qs(parts.query).items()
                     if re.search(r'redirect|return|next|continue|url', key, re.I) for value in values]
        if any((urlsplit(value).scheme or value.startswith('//')) and not same_scope(value, account)
               for value in redirects):
            continue
        if (same_scope(url, account) and validate_job_url(url, resolve=False)
                and re.search(r'verif|activat|confirm|token|code', parts.path + '?' + parts.query, re.I)
                and not re.search(r'unsubscribe|reset|forgot|logout|delete', url, re.I)):
            links.add(url)
    if len(codes) > 1 or (not codes and len(links) != 1):
        raise ValueError('The verification message is ambiguous or has no supported code/link. Verify manually.')
    return {'id': newest[1], 'code': next(iter(codes), None),
            'link': next(iter(links)) if not codes and links else None}
