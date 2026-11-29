import { useCallback, useEffect, useState } from "react";
import { Clipboard, ExternalLink, RefreshCw, Check } from "lucide-react";
import { getJobs, launchLogin } from "../lib/api";
import { copyEmployerPassword, getEmployerAccounts, markEmployerReady, prepareEmployerAccount,
  saveVerificationSenders, type EmployerAccount } from "../lib/employerAccounts";
import type { Job } from "../lib/types";

const domains = (value: string) => value.split(",").map(v => v.trim()).filter(Boolean);
const message = (error: unknown) => error instanceof Error ? error.message : "Could not update employer accounts. Try again.";

function AccountRow({ account, refresh }: { account: EmployerAccount; refresh: () => Promise<void> }) {
  const [senders, setSenders] = useState(account.sender_domains.join(", "));
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const act = async (work: () => Promise<unknown>, success: string) => {
    setBusy(true); setError(""); setNotice("");
    try { await work(); setNotice(success); await refresh(); }
    catch (error) { setError(message(error)); }
    finally { setBusy(false); }
  };
  const open = async () => {
    const result = await launchLogin(`employer-${account.id}`);
    if (!result.success) throw new Error(result.message || "Could not open the employer site.");
  };
  return <li className="py-5 first:pt-0 last:pb-0">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0">
        <p className="font-semibold text-sm">{account.employer}</p>
        <p className="mt-1 text-sm text-muted-foreground break-all">{account.email} · {account.scope}</p>
        {account.username && account.username !== account.email && <p className="mt-1 text-sm text-muted-foreground">Sign-in username: {account.username}</p>}
        <p className="mt-1 text-sm">{account.status === "ready" ? "Account saved for future sign-ins" : "Finish account setup in the employer browser"}</p>
      </div>
      <div className="flex flex-wrap gap-2">
        <button type="button" disabled={busy} className="btn-secondary text-xs" onClick={() => void act(() => copyEmployerPassword(account.id), "Password copied. Paste it only into this employer’s account form.")}>
          <Clipboard className="w-3.5 h-3.5" /> Copy password
        </button>
        <button type="button" disabled={busy} className="btn-secondary text-xs" onClick={() => void act(open, "Employer browser opened. Finish setup, then close that browser to return to LangHire.")}>
          <ExternalLink className="w-3.5 h-3.5" /> Open employer site
        </button>
        {account.status !== "ready" && <button type="button" disabled={busy} className="btn-secondary text-xs" onClick={() => void act(() => markEmployerReady(account.id), "Account marked ready for sign-in.")}>
          <Check className="w-3.5 h-3.5" /> I finished setup
        </button>}
      </div>
    </div>
    <div className="mt-4 flex flex-wrap items-end gap-3">
      <div className="flex-1 min-w-48">
        <label htmlFor={`senders-${account.id}`} className="block text-sm font-medium mb-1.5">Verification email sender domains</label>
        <input id={`senders-${account.id}`} value={senders} onChange={e => setSenders(e.target.value)} className="input-base" placeholder="For example: myworkday.com" />
      </div>
      <button type="button" disabled={busy || senders === account.sender_domains.join(", ")} className="btn-secondary text-xs"
        onClick={() => void act(() => saveVerificationSenders(account.id, domains(senders)), "Allowed verification senders saved.")}>Save senders</button>
    </div>
    <p className="mt-1.5 text-xs text-muted-foreground">Use the sender domain from this employer’s verification email. Separate multiple domains with commas. Leave blank to verify manually.</p>
    {notice && <p role="status" className="mt-2 text-sm text-muted-foreground">{notice}</p>}
    {error && <p role="alert" className="mt-2 text-sm text-destructive">{error}</p>}
  </li>;
}

export default function EmployerAccounts({ enabled, onEnabledChange, mailbox, onMailboxChange, email,
  secureStore }: { enabled: boolean; onEnabledChange: (value: boolean) => void; mailbox: string;
  onMailboxChange: (value: string) => void; email: string; secureStore: boolean }) {
  const [accounts, setAccounts] = useState<EmployerAccount[]>([]);
  const [protectedStorage, setProtectedStorage] = useState(false);
  const [storageLabel, setStorageLabel] = useState("");
  const [jobs, setJobs] = useState<Job[]>([]);
  const [jobUrl, setJobUrl] = useState("");
  const [url, setUrl] = useState("");
  const [existing, setExisting] = useState(false);
  const [password, setPassword] = useState("");
  const [senderDomains, setSenderDomains] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const refresh = useCallback(async () => {
    const result = await getEmployerAccounts();
    setAccounts(result.accounts);
    setProtectedStorage(result.secure_storage === true);
    setStorageLabel(result.secure_storage ? "Passwords are protected by your computer’s credential store." : "");
  }, []);
  useEffect(() => {
    let active = true;
    Promise.all([getEmployerAccounts(), getJobs()]).then(([result, jobs]) => {
      if (active) { setAccounts(result.accounts); setProtectedStorage(result.secure_storage === true);
        setStorageLabel(result.secure_storage ? "Passwords are protected by your computer’s credential store." : "");
        setJobs(jobs.filter(j => j.status !== "applied" && j.status !== "in_progress")); }
    }).catch(error => { if (active) setError(message(error)); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, []);
  const prepare = async (event: React.FormEvent) => {
    event.preventDefault(); setBusy(true); setError(""); setNotice("");
    try {
      await prepareEmployerAccount({ job_url: jobUrl, url: url.trim(), email: email.trim(),
        ...(existing ? { password } : {}), sender_domains: domains(senderDomains) });
      setPassword(""); setUrl(""); setSenderDomains("");
      setNotice(existing ? "Employer account saved." : "A unique password is saved. Copy it into the employer’s registration form, complete verification and account terms, then mark setup finished.");
      await refresh();
    } catch (error) { setError(message(error)); }
    finally { setBusy(false); }
  };
  return <div>
    <label className="flex items-start gap-3 cursor-pointer">
      <input type="checkbox" checked={enabled} onChange={e => onEnabledChange(e.target.checked)} className="mt-1 accent-primary" />
      <span><span className="block text-sm font-semibold">Use a separate account for each employer</span>
        <span className="block mt-1 text-sm text-muted-foreground">Save existing credentials or generate a unique password. New-password entry and account terms stay with you; future sign-ins can use the saved account.</span></span>
    </label>
    {enabled && <div className="mt-5 space-y-5">
      <div>
        <label htmlFor="verification-mailbox" className="block text-sm font-semibold mb-1.5">Gmail mailbox for verification</label>
        <input id="verification-mailbox" type="email" value={mailbox} onChange={e => onMailboxChange(e.target.value)} className="input-base" placeholder={email || "Your Gmail address"} />
        <p className="mt-2 text-sm text-muted-foreground">Connect this Gmail account under Job site logins below and enable Gmail verification under Automation. Only recent messages matching the employer and recipient are used.</p>
      </div>
      {storageLabel && <p className="text-sm text-muted-foreground">{storageLabel}</p>}
      {!loading && !secureStore && !protectedStorage && <p role="alert" className="text-sm text-destructive">Employer passwords require the OS credential store. Passwords cannot be saved while it is unavailable.</p>}
      <form onSubmit={prepare} className="border-t border-border pt-5 space-y-4">
        <h4 className="text-sm font-semibold">Prepare an employer account</h4>
        <div>
          <label htmlFor="account-job" className="block text-sm font-medium mb-1.5">Position</label>
          <select id="account-job" required value={jobUrl} onChange={e => setJobUrl(e.target.value)} className="input-base">
            <option value="">Choose a saved position</option>
            {jobs.map(job => <option key={job.url} value={job.url}>{job.company} — {job.title}</option>)}
          </select>
        </div>
        <div>
          <label htmlFor="account-url" className="block text-sm font-medium mb-1.5">Employer sign-in or application URL</label>
          <input id="account-url" type="url" required value={url} onChange={e => setUrl(e.target.value)} className="input-base" placeholder="https://employer.example.com/careers" />
          <p className="mt-1.5 text-xs text-muted-foreground">Use the employer’s own recruiting page. On a shared platform, include its employer name in the address. Account email: {email || "Set your account email above."}</p>
        </div>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={existing} onChange={e => { setExisting(e.target.checked); setPassword(""); }} className="accent-primary" />I already have an account</label>
        {existing && <div>
          <label htmlFor="employer-existing-password" className="block text-sm font-medium mb-1.5">Existing employer password</label>
          <input id="employer-existing-password" type="password" required autoComplete="off" value={password} onChange={e => setPassword(e.target.value)} className="input-base" />
        </div>}
        <div>
          <label htmlFor="new-account-senders" className="block text-sm font-medium mb-1.5">Verification sender domains (optional)</label>
          <input id="new-account-senders" value={senderDomains} onChange={e => setSenderDomains(e.target.value)} className="input-base" placeholder="From the employer’s verification email" />
        </div>
        <button type="submit" disabled={busy || (!secureStore && !protectedStorage) || !email.trim() || !jobUrl || !url.trim()} className="btn-primary">{busy ? "Saving account…" : existing ? "Save employer account" : "Generate unique password"}</button>
      </form>
      {notice && <p role="status" className="text-sm text-muted-foreground">{notice}</p>}
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      <div className="border-t border-border pt-5">
        <div className="flex items-center justify-between gap-3 mb-4"><h4 className="text-sm font-semibold">Saved employer accounts</h4>
          <button type="button" disabled={busy} className="btn-secondary text-xs" onClick={() => void refresh().catch(error => setError(message(error)))}><RefreshCw className="w-3.5 h-3.5" /> Refresh</button>
        </div>
        {loading ? <p className="text-sm text-muted-foreground">Loading accounts…</p> : accounts.length === 0 ? <p className="text-sm text-muted-foreground">No employer accounts saved yet. Your other job-site logins are unchanged.</p> :
          <ul className="divide-y divide-border">{accounts.map(account => <AccountRow key={account.id} account={account} refresh={refresh} />)}</ul>}
      </div>
    </div>}
  </div>;
}
