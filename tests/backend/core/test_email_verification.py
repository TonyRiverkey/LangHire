from datetime import datetime, timedelta, timezone

import pytest

from core.email_verification import select_verification, verification_search, mailbox_matches

NOW = datetime(2026, 11, 29, 2, tzinfo=timezone.utc)
ACCOUNT = {'scope': 'https://acme.wd3.myworkdayjobs.com', 'email': 'candidate@example.com',
           'sender_domains': ['myworkday.com']}


def message(**changes):
    return {'id': 'm1', 'sender': 'Workday <noreply@myworkday.com>', 'recipients': ['candidate@example.com'],
            'received_at': (NOW - timedelta(minutes=1)).isoformat(), 'subject': 'Verify your account',
            'body': 'Your verification code is: 123456', 'links': [], **changes}


def select(messages, consumed=None):
    return select_verification(messages, ACCOUNT, NOW - timedelta(minutes=4), NOW, consumed or set())


def test_matching_message_returns_the_code_privately():
    result = select([message()])
    assert result['code'] == '123456' and result['link'] is None


@pytest.mark.parametrize('changes', [
    {'sender': 'noreply@myworkday.com.evil.com'}, {'sender': 'noreply@unrelated.com'},
    {'recipients': ['someoneelse@example.com']}, {'received_at': (NOW-timedelta(hours=1)).isoformat()},
    {'received_at': NOW.replace(tzinfo=None).isoformat()}, {'received_at': 'bad'},
    {'received_at': (NOW+timedelta(minutes=2)).isoformat()}, {'subject': 'Reset your password'},
    {'subject': 'Promotional offer'},
])
def test_wrong_sender_recipient_time_and_purpose_are_rejected(changes):
    with pytest.raises(ValueError, match='No fresh'):
        select([message(**changes)])


def test_multiple_codes_are_never_guessed():
    with pytest.raises(ValueError, match='ambiguous'):
        select([message(body='Your code: 123456\nSecurity code: 654321')])


def test_used_newest_message_does_not_fall_back_to_an_old_code():
    newest = message()
    result = select([newest])
    older = message(id='older', received_at=(NOW-timedelta(minutes=2)).isoformat())
    with pytest.raises(ValueError, match='already used'):
        select([older, newest], {result['id']})


def test_only_employer_activation_links_are_allowed():
    good = 'https://acme.wd3.myworkdayjobs.com/External/activate?token=abc'
    assert select([message(body='Confirm your account', links=[{'url': good}])])['link'] == good
    for bad in ['https://evil.com/activate?token=abc', 'http://acme.wd3.myworkdayjobs.com/activate',
                'https://other.wd3.myworkdayjobs.com/activate',
                'https://acme.wd3.myworkdayjobs.com/reset-password?token=abc',
                'https://acme.wd3.myworkdayjobs.com/activate?token=abc&redirect=https://evil.com']:
        with pytest.raises(ValueError):
            select([message(body='Confirm your account', links=[{'url': bad}])])


def test_search_is_bounded_and_identity_is_exact():
    url = verification_search(ACCOUNT, 'candidate@example.com', NOW-timedelta(days=1), NOW)
    assert 'authuser=candidate%40example.com' in url and 'after%3A' in url
    assert mailbox_matches('Google Account: Candidate (candidate@example.com)', 'candidate@example.com')
    assert not mailbox_matches('Google Account: Other (notcandidate@example.com)', 'candidate@example.com')
    with pytest.raises(ValueError):
        verification_search({**ACCOUNT, 'sender_domains': []}, 'candidate@example.com', NOW, NOW)
