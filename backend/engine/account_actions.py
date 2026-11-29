"""Agent actions expose account operations, never secret values."""
from datetime import datetime, timezone

from pydantic import BaseModel, Field

from . import account_access


class LoginFields(BaseModel):
    email_index: int = Field(ge=0)
    password_index: int = Field(ge=0)


class VerificationFields(BaseModel):
    code_index: int | None = Field(default=None, ge=0)
    verify_index: int | None = Field(default=None, ge=0)


def register_account_actions(tools, job_url):
    from browser_use.agent.views import ActionResult
    started_at = datetime.now(timezone.utc)
    consumed: set[str] = set()

    @tools.action('Fill the saved employer sign-in fields. Never returns a password. '
                  'For a new account, ask the user to finish first-time setup in Settings.', param_model=LoginFields)
    async def sign_in_employer_account(params: LoginFields, browser_session):
        try:
            message = await account_access.fill_login(browser_session, job_url, params.email_index, params.password_index)
            return ActionResult(extracted_content=message)
        except ValueError as error:
            return ActionResult(error=str(error))
        except account_access.VerificationPrivacyError:
            raise
        except Exception:
            return ActionResult(error='Employer sign-in needs manual attention. No credential was returned.')

    @tools.action('Verify this employer email using only a matching recent message in the configured Gmail mailbox. '
                  'For a code provide its field and Verify button indices. For an activation link omit both indices. '
                  'Never returns mailbox text, codes or activation URLs.', param_model=VerificationFields)
    async def verify_employer_email(params: VerificationFields, browser_session):
        try:
            message = await account_access.verify_email(browser_session, job_url, started_at, consumed,
                code_index=params.code_index, verify_index=params.verify_index)
            return ActionResult(extracted_content=message)
        except ValueError as error:
            return ActionResult(error=str(error))
        except account_access.VerificationPrivacyError:
            raise
        except Exception:
            return ActionResult(error='Email verification needs manual attention. No mailbox content was returned.')

    navigation = tools.registry.registry.actions.get('navigate')
    if navigation:
        original = navigation.function

        async def guarded_navigation(*args, **kwargs):
            from urllib.parse import urlsplit
            params = kwargs.get('params') or (args[0] if args else None)
            if (urlsplit(getattr(params, 'url', '')).hostname or '').lower() in {'mail.google.com', 'gmail.com', 'www.gmail.com'}:
                return ActionResult(error='Use verify_employer_email for verification. General inbox browsing is not permitted.')
            return await original(*args, **kwargs)

        navigation.function = guarded_navigation
