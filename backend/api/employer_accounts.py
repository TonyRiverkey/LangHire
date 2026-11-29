"""Explicit employer account setup; public responses contain metadata only."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, SecretStr

from core import db
from core import secrets
from core import employer_accounts as accounts

router = APIRouter(prefix='/employer-accounts', tags=['Employer accounts'])


class AccountRequest(BaseModel):
    job_url: str = Field(max_length=2000)
    url: str = Field(max_length=2000)
    email: str = Field(max_length=254)
    password: SecretStr | None = None
    sender_domains: list[str] = Field(default_factory=list, max_length=10)


class StatusRequest(BaseModel):
    status: str = Field(pattern='^(ready|setup_required|verification_required|needs_attention)$')


class SendersRequest(BaseModel):
    sender_domains: list[str] = Field(max_length=10)


class UsernameRequest(BaseModel):
    username: str = Field(min_length=1, max_length=254)


@router.put('/{account_id}/username')
def account_username(account_id: str, body: UsernameRequest):
    try:
        return accounts.update_username(account_id, body.username)
    except ValueError as error:
        raise HTTPException(400, str(error)) from None


@router.get('')
def list_accounts():
    try:
        backend = secrets.employer_backend()
        return {'accounts': accounts.list_accounts(), 'storage_backend': backend,
                'secure_storage': backend != 'unavailable'}
    except ValueError as error:
        raise HTTPException(409, str(error)) from None


@router.post('')
def prepare_account(body: AccountRequest):
    job = db.get_job(body.job_url)
    if not job:
        raise HTTPException(404, 'Select a saved job before preparing its employer account.')
    try:
        return accounts.prepare_account(job_url=body.job_url, employer=job.get('company') or 'Employer',
            url=body.url, email=body.email,
            password=body.password.get_secret_value() if body.password is not None else None,
            sender_domains=body.sender_domains)
    except ValueError as error:
        raise HTTPException(400, str(error)) from None


@router.post('/{account_id}/copy-password')
def copy_password(account_id: str):
    try:
        accounts.copy_password(account_id)
        return {'success': True, 'message': 'Password copied. Paste it directly into this employer\'s account form.'}
    except ValueError as error:
        raise HTTPException(400, str(error)) from None


@router.put('/{account_id}/status')
def account_status(account_id: str, body: StatusRequest):
    try:
        return accounts.update_status(account_id, body.status)
    except ValueError as error:
        raise HTTPException(400, str(error)) from None


@router.put('/{account_id}/verification-senders')
def account_senders(account_id: str, body: SendersRequest):
    try:
        return accounts.update_senders(account_id, body.sender_domains)
    except ValueError as error:
        raise HTTPException(400, str(error)) from None
