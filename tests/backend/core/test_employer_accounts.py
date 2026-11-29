import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from core import employer_accounts as accounts, secrets


@pytest.fixture
def vault(monkeypatch, data_dir):
    class Keyring:
        values = {}
        def get_password(self, service, name):
            return self.values.get(name)
        def set_password(self, service, name, value):
            self.values[name] = value
        def delete_password(self, service, name):
            self.values.pop(name, None)
    keyring = Keyring()
    monkeypatch.setattr(secrets, '_get_keyring', lambda: keyring)
    monkeypatch.setattr(accounts, 'validate_job_url', lambda url, **kwargs: True)
    return keyring.values


def prepare(**changes):
    return accounts.prepare_account(job_url='https://jobs.example.com/123', employer='Acme',
        url=changes.pop('url', 'https://acme.wd3.myworkdayjobs.com/External/login'),
        email='candidate@example.com', sender_domains=['myworkday.com'], **changes)


def test_unique_passwords_are_strong_and_never_stored_in_metadata(vault, data_dir):
    first = prepare()
    second = prepare(url='https://other.wd3.myworkdayjobs.com/External/login')
    values = list(vault.values())
    assert len(values) == 2 and values[0] != values[1]
    for value in values:
        assert len(value) == 24
        assert any(c.isupper() for c in value) and any(c.islower() for c in value)
        assert any(c.isdigit() for c in value) and any(not c.isalnum() for c in value)
        assert value not in (data_dir / 'employer_accounts.json').read_text()
        assert value not in json.dumps(accounts.list_accounts())
    assert first['status'] == second['status'] == 'setup_required'


def test_retries_and_parallel_setup_keep_the_original_password(vault):
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: prepare(), range(8)))
    assert len(vault) == 1 and len({r['id'] for r in results}) == 1


def test_existing_password_is_not_rotated_or_copied(vault):
    account = prepare(password='Existing-password-1')
    assert account['status'] == 'ready'
    assert accounts.password_for(account) == 'Existing-password-1'
    with pytest.raises(ValueError, match='never replaced'):
        prepare(password='A-different-password-2')
    assert accounts.password_for(account) == 'Existing-password-1'


def test_pending_setup_can_explicitly_import_an_existing_account(vault):
    pending = prepare()
    updated = prepare(password='Actual-existing-password-1')
    assert updated['id'] == pending['id'] and updated['status'] == 'ready'
    assert accounts.password_for(updated) == 'Actual-existing-password-1'


@pytest.mark.parametrize('url', ['https://other.wd3.myworkdayjobs.com/External/login',
    'https://acme.wd3.myworkdayjobs.com.evil.com/login', 'http://acme.wd3.myworkdayjobs.com/login'])
def test_credentials_cannot_cross_origins_or_jobs(vault, url):
    prepare()
    with pytest.raises(ValueError, match='Approve'):
        accounts.account_for_job('https://jobs.example.com/123', url)
    with pytest.raises(ValueError):
        accounts.account_for_job('https://jobs.example.com/different', 'https://acme.wd3.myworkdayjobs.com/login')


@pytest.mark.parametrize('host', ['careers.risepeople.com', 'jobs.lever.co', 'jobs.ashbyhq.com'])
def test_shared_platform_tenants_are_isolated(vault, host):
    first = prepare(url=f'https://{host}/acme/job/1')
    second = prepare(url=f'https://{host}/other/job/2')
    assert first['id'] != second['id']
    assert not accounts.same_scope(f'https://{host}/acme-evil/job/3', first)
    assert accounts.same_scope(f'https://{host}/acme/job/4', first)
    with pytest.raises(ValueError):
        accounts.account_scope(f'https://{host}/')


@pytest.mark.parametrize('url', ['http://example.com', 'https://user:password@example.com',
    'https://example.com:8443/login', 'javascript:alert(1)', 'https://jobs.lever.co/%2e%2e/x'])
def test_invalid_sign_in_addresses_are_rejected(vault, url):
    with pytest.raises(ValueError):
        prepare(url=url)


def test_plaintext_fallback_is_refused(monkeypatch, data_dir):
    monkeypatch.setattr(secrets, '_get_keyring', lambda: None)
    monkeypatch.setattr(accounts, 'validate_job_url', lambda url, **kwargs: True)
    with pytest.raises(ValueError, match='credential store'):
        prepare()
    assert not (data_dir / 'secrets.json').exists()


def test_keychain_failure_does_not_write_a_fallback_password(vault, monkeypatch, data_dir):
    keyring = secrets._get_keyring()
    monkeypatch.setattr(keyring, 'set_password', lambda *args: (_ for _ in ()).throw(RuntimeError('sensitive')))
    with pytest.raises(ValueError, match='credential store'):
        prepare()
    assert not (data_dir / 'secrets.json').exists()


def test_failed_credential_deletion_cannot_report_success(vault, monkeypatch):
    account = prepare()
    keyring = secrets._get_keyring()
    monkeypatch.setattr(keyring, 'delete_password', lambda *args: (_ for _ in ()).throw(RuntimeError('locked')))
    with pytest.raises(ValueError, match='credential store'):
        secrets.set_secret(accounts.secret_name(account['id']), '')
    assert accounts.secret_name(account['id']) in vault
    assert accounts.get_account(account['id'])['id'] == account['id']


def test_corrupt_metadata_is_preserved(vault, data_dir):
    path = data_dir / 'employer_accounts.json'
    path.write_text('{broken')
    with pytest.raises(ValueError, match='unreadable'):
        prepare()
    assert path.read_text() == '{broken' and vault == {}


def test_copy_and_export_never_return_a_password(vault, monkeypatch, data_dir):
    account = prepare()
    assert accounts.secret_name(account['id']) in secrets.all_secret_names({})
    assert account['id'] in json.dumps(accounts.list_accounts())
    with pytest.raises(ValueError):
        accounts.update_status(account['id'], 'not-a-status')
    assert accounts.update_status(account['id'], 'ready')['status'] == 'ready'


def test_token_query_is_not_persisted(vault, data_dir):
    account = prepare(url='https://acme.wd3.myworkdayjobs.com/login?token=private-token#secret')
    assert account['url'] == 'https://acme.wd3.myworkdayjobs.com/login'
    assert 'private-token' not in (data_dir / 'employer_accounts.json').read_text()


def test_username_can_differ_from_email_without_replacing_password(vault):
    account = prepare(password='Existing-password-1')
    updated = accounts.update_username(account['id'], 'candidate')
    assert accounts.get_account(account['id'])['username'] == 'candidate'
    assert updated['email'] == 'candidate@example.com'
    assert accounts.password_for(updated) == 'Existing-password-1'


def test_account_api_returns_only_metadata_and_copy_status(vault, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api.employer_accounts import router
    from core import db
    db.add_jobs([{'url':'https://jobs.example.com/123', 'company':'Acme', 'title':'HR Advisor'}])
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    body = {'job_url':'https://jobs.example.com/123', 'url':'https://acme.wd3.myworkdayjobs.com/login',
            'email':'candidate@example.com', 'password':'Existing-secret-password-1', 'sender_domains':['myworkday.com']}
    response = client.post('/employer-accounts', json=body)
    assert response.status_code == 200
    account = response.json()
    assert 'password' not in account
    assert body['password'] not in response.text
    assert body['password'] not in client.get('/employer-accounts').text
    copied = []
    monkeypatch.setattr(accounts, 'copy_password', lambda ident: copied.append(ident))
    assert client.post(f'/employer-accounts/{account["id"]}/copy-password').json()['success']
    assert copied == [account['id']]
    response = client.put(f'/employer-accounts/{account["id"]}/verification-senders', json={'sender_domains':['mail.myworkday.com']})
    assert response.json()['sender_domains'] == ['mail.myworkday.com']
    assert client.put(f'/employer-accounts/{account["id"]}/status', json={'status':'ready'}).status_code == 200
    assert client.post('/employer-accounts', json={**body, 'job_url':'https://jobs.example.com/missing'}).status_code == 404
    assert client.post('/employer-accounts', json=body).status_code == 400  # never rotate an existing credential


def test_export_excludes_passwords_and_deletion_covers_account_keys(vault):
    from engine.data import export_all
    prepare()
    exported = json.dumps(export_all())
    for value in vault.values():
        assert value not in exported
    names = secrets.all_secret_names({})
    assert any(name.startswith('employer.') for name in names)
    secrets.delete_all(names)
    assert vault == {}
