# Employer accounts and email verification

## Outcome

Applications can reuse an employer account or prepare a new account with a unique password,
then retrieve a recent verification code or activation link from the candidate's connected Gmail
session. Settings explain the one-time setup and show account state without exposing credentials.

## Boundaries

- Keep the existing application selection, document review and submission checks.
- Default account assistance and mailbox access to off. Existing shared passwords are never
  copied into new employer accounts or offered across unrelated employers.
- Bind accounts to an HTTPS origin and employer tenant on shared recruiting platforms. Explicit
  setup/import precedes use; an arbitrary page or model-provided URL cannot create authorization.
- Require the OS credential store for new passwords. The older plaintext fallback is never used
  for employer credentials. Do not return passwords through
  APIs, model tool results, logs, exports or account lists. Preserve existing credentials on retries.
- Keep the candidate's mailbox identity explicit. Check sender, recipient, application start time,
  verification purpose and destination. A code or link must never be returned to the model.
- Read only matching recent verification messages. Reject unrelated, ambiguous, expired or reused
  messages and unsafe/off-origin links. Never read email through an arbitrary agent instruction.
- Preparing a unique credential is separate from submitting account registration. New-password
  entry, account terms, CAPTCHA and identity challenges retain the required user handoff.
- Do not reset existing accounts, invent an account password, change the master resume or
  silently enable email access. Existing applications and PDFs remain recoverable.

## Implementation and source of truth

Extend the current secret store, browser session, agent actions and Settings UI. Store non-secret
account metadata separately; credentials use namespaced keys in the OS credential store. Use
the current candidate email, selected job, browser origin and authenticated Gmail session as
runtime evidence. Record only account state and redacted verification outcomes.

## Verification and completion

Use isolated data directories, mock credential storage, synthetic employer/Gmail pages and
fake agent actions. Cover tenant separation, retry stability, concurrent setup, corrupt metadata,
secure-store failures, log/API/export redaction, mailbox mismatch, sender/recipient/time checks,
code ambiguity and activation-link scope. Exercise settings and account lifecycle APIs and UI,
run relevant backend/frontend suites, lint/typecheck/build, and inspect the settings screen.

The local environment must install the already-declared `keyring` dependency. A real Windows
Credential Manager write/read/delete probe is part of desktop acceptance; no plaintext fallback
or custom encryption implementation is used for employer passwords.

Only then load the verified implementation for user setup. A live mailbox connection and real
employer sign-in/verification remain user-assisted acceptance checks. Continue the already
authorized selected applications after setup; report each actual outcome without treating a
prepared form or intercepted test submission as a sent application.
