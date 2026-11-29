"""Employer-scoped account metadata; passwords stay in the OS credential store."""
from __future__ import annotations

import hashlib
import json
import re
import secrets as random_secrets
import string
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

from core import secrets
from core.config import get_data_dir
from core.fileutil import replace_file
from core.shared_config import validate_job_url

_lock = threading.RLock()
_EMAIL = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
_TENANT_HOSTS = {'jobs.lever.co', 'jobs.eu.lever.co', 'careers.risepeople.com',
                 'boards.greenhouse.io', 'job-boards.greenhouse.io', 'jobs.ashbyhq.com'}
_STATUSES = {'setup_required', 'ready', 'verification_required', 'needs_attention'}


def validate_senders(values: list[str]) -> list[str]:
    if not isinstance(values, list) or len(values) > 10:
        raise ValueError('Allow at most ten verification sender domains.')
    domains = []
    for value in values:
        domain = value.strip().lower().rstrip('.')
        if not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}', domain):
            raise ValueError('Verification sender domains must be complete domains without wildcards.')
        domains.append(domain)
    return sorted(set(domains))


def account_scope(url: str) -> tuple[str, str]:
    """Shared ATS origins are further bound to their employer tenant."""
    parsed = urlsplit(url)
    host = (parsed.hostname or '').lower().rstrip('.')
    if (parsed.scheme != 'https' or parsed.username or parsed.password or parsed.port not in (None, 443)
            or not host or not validate_job_url(url, resolve=False)):
        raise ValueError('Use a public HTTPS employer sign-in address.')
    origin = 'https://' + host
    if any(unquote(part) in {'.', '..'} or '/' in unquote(part) or '\\' in unquote(part)
           for part in parsed.path.split('/')):
        raise ValueError('Use the employer sign-in address without path traversal or encoded separators.')
    if host in _TENANT_HOSTS:
        tenant = next((part for part in parsed.path.split('/') if part), '')
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,100}', tenant):
            raise ValueError('Include the employer name in this recruiting-platform address.')
        return origin, origin + '/' + tenant
    # A Workday hostname includes its employer tenant; never share by parent domain.
    return origin, origin


def same_scope(url: str, account: dict) -> bool:
    try:
        return account_scope(url)[1] == account['scope']
    except (ValueError, KeyError):
        return False


def _path() -> Path:
    return get_data_dir() / 'employer_accounts.json'


def _read() -> dict:
    path = _path()
    if not path.exists():
        return {}
    try:
        records = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(records, dict):
            raise ValueError()
        required = {'id', 'employer', 'origin', 'scope', 'url', 'email', 'job_urls', 'sender_domains', 'status', 'created_at'}
        for key, record in records.items():
            if not isinstance(record, dict) or not required <= record.keys() or set(record) - required - {'updated_at', 'username'}:
                raise ValueError()
            if 'username' in record and (not isinstance(record['username'], str) or not record['username'].strip()
                    or len(record['username']) > 254 or any(ord(c) < 32 for c in record['username'])):
                raise ValueError()
            origin, scope = account_scope(record['url'])
            ident = hashlib.sha256((scope + '\0' + record['email'].lower()).encode()).hexdigest()[:32]
            if (record['id'] != key or key != ident or record['origin'] != origin or record['scope'] != scope
                    or not isinstance(record['job_urls'], list) or not all(isinstance(u, str) for u in record['job_urls'])
                    or record['status'] not in _STATUSES):
                raise ValueError()
            validate_senders(record['sender_domains'])
        return records
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        raise ValueError('The employer account list is unreadable. Restore its backup before changing accounts.') from None


def _write(records: dict) -> None:
    path = _path()
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding='utf-8')
    replace_file(temporary, path)


def secret_name(account_id: str) -> str:
    if not re.fullmatch(r'[a-f0-9]{32}', account_id):
        raise ValueError('Invalid employer account identifier.')
    return 'employer.' + account_id + '.password'


def list_accounts() -> list[dict]:
    with _lock:
        return list(_read().values())


def get_account(account_id: str) -> dict:
    secret_name(account_id)
    with _lock:
        account = _read().get(account_id)
    if account is None:
        raise ValueError('Employer account not found.')
    return account


def account_for_job(job_url: str, page_url: str) -> dict:
    matches = [a for a in list_accounts() if job_url in a['job_urls'] and same_scope(page_url, a)]
    if len(matches) != 1:
        raise ValueError('Approve this employer sign-in address for the selected job in Settings first.')
    return matches[0]


def generate_password() -> str:
    groups = (string.ascii_lowercase, string.ascii_uppercase, string.digits, '!@#$%*-_')
    chars = [random_secrets.choice(group) for group in groups]
    chars += [random_secrets.choice(''.join(groups)) for _ in range(20)]
    random_secrets.SystemRandom().shuffle(chars)
    return ''.join(chars)


def prepare_account(*, job_url: str, employer: str, url: str, email: str,
                    password: str | None = None, sender_domains: list[str] | None = None) -> dict:
    """Explicit Settings action. A retry reuses a credential rather than rotating it."""
    origin, scope = account_scope(url)
    if not validate_job_url(url):
        raise ValueError('The employer sign-in address is not publicly reachable.')
    email = email.strip()
    if not _EMAIL.fullmatch(email) or len(email) > 254:
        raise ValueError('Enter a valid email address for this employer account.')
    if secrets.employer_backend() == 'unavailable':
        raise ValueError('Connect an OS credential store before saving employer passwords. Plaintext fallback is not used.')
    domains = validate_senders(sender_domains or [])
    account_id = hashlib.sha256((scope + '\0' + email.lower()).encode()).hexdigest()[:32]
    with _lock:
        records = _read()
        previous = records.get(account_id)
        if previous:
            if password is not None and previous['status'] != 'setup_required':
                raise ValueError('An account is already saved. Existing passwords are never replaced during setup.')
            updated = {**previous, 'job_urls': sorted(set(previous['job_urls'] + [job_url]))}
            if password is not None:
                if not 8 <= len(password) <= 256:
                    raise ValueError('Use an existing password between 8 and 256 characters.')
                # Explicit import after discovering an existing account; never automatic rotation.
                before = password_for(previous)
                secrets.set_secret(secret_name(account_id), password, require_keychain=True)
                updated['status'] = 'ready'
                try:
                    records[account_id] = updated
                    _write(records)
                except BaseException:
                    secrets.set_secret(secret_name(account_id), before, require_keychain=True)
                    raise
                return updated
            records[account_id] = updated
            _write(records)
            return updated
        if password is not None and not (8 <= len(password) <= 256):
            raise ValueError('Use an existing password between 8 and 256 characters.')
        value = password if password is not None else generate_password()
        key = secret_name(account_id)
        # Do not overwrite an orphaned credential left by an interrupted metadata write.
        existing = secrets.get_secret(key, require_keychain=True)
        if existing:
            raise ValueError('This account has a saved credential without metadata. Restore its account backup first.')
        secrets.set_secret(key, value, require_keychain=True)
        parsed = urlsplit(url)
        clean_url = urlunsplit(('https', parsed.netloc, parsed.path, '', ''))
        record = {'id': account_id, 'employer': employer, 'origin': origin, 'scope': scope,
                  'url': clean_url, 'email': email, 'job_urls': [job_url], 'sender_domains': sorted(set(domains)),
                  'status': 'ready' if password is not None else 'setup_required',
                  'created_at': datetime.now(timezone.utc).isoformat()}
        records[account_id] = record
        try:
            _write(records)
        except BaseException:
            secrets.set_secret(key, '', require_keychain=True)
            raise
        return record


def update_status(account_id: str, status: str) -> dict:
    if status not in _STATUSES:
        raise ValueError('Invalid account status.')
    with _lock:
        record = get_account(account_id)
        records = _read()
        record = {**record, 'status': status, 'updated_at': datetime.now(timezone.utc).isoformat()}
        records[account_id] = record
        _write(records)
        return record


def update_username(account_id: str, username: str) -> dict:
    username = username.strip()
    if not username or len(username) > 254 or any(ord(c) < 32 for c in username):
        raise ValueError('Enter a valid employer sign-in username.')
    with _lock:
        record = get_account(account_id)
        records = _read()
        record = {**record, 'username': username}
        records[account_id] = record
        _write(records)
        return record


def update_senders(account_id: str, domains: list[str]) -> dict:
    domains = validate_senders(domains)
    with _lock:
        record = get_account(account_id)
        records = _read()
        record = {**record, 'sender_domains': domains}
        records[account_id] = record
        _write(records)
        return record


def password_for(account: dict) -> str:
    if secrets.employer_backend() == 'unavailable':
        raise ValueError('The OS credential store is unavailable. Reconnect it before signing in.')
    value = secrets.get_secret(secret_name(account['id']), require_keychain=True)
    if not value:
        raise ValueError('The saved employer credential is unavailable. Restore it before continuing.')
    return value


def copy_password(account_id: str) -> None:
    """User-initiated clipboard handoff; no API or model response contains the password."""
    account = get_account(account_id)
    value = password_for(account)
    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes
        user, kernel = ctypes.windll.user32, ctypes.windll.kernel32
        kernel.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel.GlobalAlloc.restype = wintypes.HGLOBAL
        kernel.GlobalLock.argtypes = [wintypes.HGLOBAL]
        kernel.GlobalLock.restype = ctypes.c_void_p
        kernel.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        kernel.GlobalFree.argtypes = [wintypes.HGLOBAL]
        user.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        user.SetClipboardData.restype = wintypes.HANDLE
        user.GetForegroundWindow.restype = wintypes.HWND
        user.GetDesktopWindow.restype = wintypes.HWND
        user.OpenClipboard.argtypes = [wintypes.HWND]
        user.OpenClipboard.restype = wintypes.BOOL
        content = (value + '\0').encode('utf-16le')
        handle = kernel.GlobalAlloc(0x42, len(content))
        if not handle:
            raise ValueError('Could not copy the password. Try again.')
        pointer = kernel.GlobalLock(handle)
        if not pointer:
            kernel.GlobalFree(handle)
            raise ValueError('Could not copy the password. Try again.')
        ctypes.memmove(pointer, content, len(content))
        kernel.GlobalUnlock(handle)
        owner = user.GetForegroundWindow() or user.GetDesktopWindow()
        if not owner or not user.OpenClipboard(owner):
            kernel.GlobalFree(handle)
            raise ValueError('Clipboard is busy. Try copying the password again.')
        try:
            user.EmptyClipboard()
            if not user.SetClipboardData(13, handle):
                kernel.GlobalFree(handle)
                raise ValueError('Could not copy the password. Try again.')
        finally:
            user.CloseClipboard()
    else:
        import shutil
        command = ['pbcopy'] if sys.platform == 'darwin' else (
            ['wl-copy'] if shutil.which('wl-copy') else ['xclip', '-selection', 'clipboard'])
        try:
            subprocess.run(command, input=value.encode(), check=True, timeout=5, capture_output=True)
        except (OSError, subprocess.SubprocessError):
            raise ValueError('Clipboard support is unavailable on this computer.') from None
