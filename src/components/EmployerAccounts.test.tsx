import { beforeEach, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import EmployerAccounts from "./EmployerAccounts";
import { getJobs, launchLogin } from "../lib/api";
import { getEmployerAccounts, prepareEmployerAccount, copyEmployerPassword,
  markEmployerReady, saveVerificationSenders, type EmployerAccount } from "../lib/employerAccounts";

vi.mock("../lib/api", () => ({ getJobs: vi.fn(), launchLogin: vi.fn() }));
vi.mock("../lib/employerAccounts", () => ({ getEmployerAccounts: vi.fn(), prepareEmployerAccount: vi.fn(),
  copyEmployerPassword: vi.fn(), markEmployerReady: vi.fn(), saveVerificationSenders: vi.fn() }));

const account: EmployerAccount = { id: "a".repeat(32), employer: "Example Employer", origin: "https://example.com",
  scope: "https://example.com", url: "https://example.com/login", email: "candidate@example.com", job_urls: ["job1"],
  sender_domains: [], status: "setup_required", created_at: "2026-11-29T00:00:00Z" };

beforeEach(() => {
  vi.mocked(getEmployerAccounts).mockResolvedValue({ accounts: [] });
  vi.mocked(getJobs).mockResolvedValue([{ url: "job1", title: "HR Advisor", company: "Example Employer", status: "pending", location: "Vancouver", easy_apply: false }]);
  vi.mocked(prepareEmployerAccount).mockResolvedValue(account);
  vi.mocked(copyEmployerPassword).mockResolvedValue({ success: true, message: "Copied" });
  vi.mocked(markEmployerReady).mockResolvedValue({ ...account, status: "ready" });
  vi.mocked(saveVerificationSenders).mockResolvedValue(account);
  vi.mocked(launchLogin).mockResolvedValue({ success: true, message: "Opened" });
});

const show = (changes: Partial<React.ComponentProps<typeof EmployerAccounts>> = {}) => render(
  <EmployerAccounts enabled onEnabledChange={vi.fn()} mailbox="candidate@example.com" onMailboxChange={vi.fn()}
    email="candidate@example.com" secureStore {...changes} />,
);

async function fillSetup() {
  const user = userEvent.setup();
  await user.selectOptions(await screen.findByLabelText("Position"), "job1");
  await user.type(screen.getByLabelText("Employer sign-in or application URL"), "https://example.com/login");
  return user;
}

it("keeps account assistance explicitly opt-in", () => {
  const change = vi.fn();
  show({ enabled: false, onEnabledChange: change });
  expect(screen.queryByText("Prepare an employer account")).not.toBeInTheDocument();
});

it("generates an employer-specific password without receiving one in the UI", async () => {
  show();
  const user = await fillSetup();
  await user.click(screen.getByRole("button", { name: "Generate unique password" }));
  await waitFor(() => expect(prepareEmployerAccount).toHaveBeenCalledWith({ job_url: "job1", url: "https://example.com/login", email: "candidate@example.com", sender_domains: [] }));
  expect(await screen.findByRole("status")).toHaveTextContent("A unique password is saved");
});

it("saves an existing password only when that mode is selected", async () => {
  show();
  const user = await fillSetup();
  await user.click(screen.getByLabelText("I already have an account"));
  await user.type(screen.getByLabelText("Existing employer password"), "Existing-password-1");
  await user.click(screen.getByRole("button", { name: "Save employer account" }));
  await waitFor(() => expect(prepareEmployerAccount).toHaveBeenCalledWith(expect.objectContaining({ password: "Existing-password-1" })));
  await waitFor(() => expect(screen.getByLabelText("Existing employer password")).toHaveValue(""));
});

it("blocks credential creation without the OS store", async () => {
  show({ secureStore: false });
  expect(await screen.findByRole("alert")).toHaveTextContent("OS credential store");
  await fillSetup();
  expect(screen.getByRole("button", { name: "Generate unique password" })).toBeDisabled();
});

it("uses the credential store status returned by the account endpoint", async () => {
  vi.mocked(getEmployerAccounts).mockResolvedValue({ accounts: [], secure_storage: true, storage_backend: "keychain" });
  show({ secureStore: false });
  await fillSetup();
  expect(await screen.findByText("Passwords are protected by your computer’s credential store.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Generate unique password" })).toBeEnabled();
});

it("copies only on a user action and exposes no password field for a saved account", async () => {
  vi.mocked(getEmployerAccounts).mockResolvedValue({ accounts: [account] });
  show();
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Copy password" }));
  expect(copyEmployerPassword).toHaveBeenCalledWith(account.id);
  expect(await screen.findByRole("status")).toHaveTextContent("Paste it only into this employer");
  expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
});

it("opens the saved employer and retains a manual setup confirmation", async () => {
  vi.mocked(getEmployerAccounts).mockResolvedValue({ accounts: [account] });
  show();
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Open employer site" }));
  expect(launchLogin).toHaveBeenCalledWith(`employer-${account.id}`);
  await user.click(screen.getByRole("button", { name: "I finished setup" }));
  expect(markEmployerReady).toHaveBeenCalledWith(account.id);
});

it("saves only explicitly entered verification sender domains", async () => {
  vi.mocked(getEmployerAccounts).mockResolvedValue({ accounts: [account] });
  show();
  const user = userEvent.setup();
  await user.type(await screen.findByLabelText("Verification email sender domains"), "mail.example.com, notify.example.com");
  await user.click(screen.getByRole("button", { name: "Save senders" }));
  expect(saveVerificationSenders).toHaveBeenCalledWith(account.id, ["mail.example.com", "notify.example.com"]);
});

it("shows account errors with a retry action", async () => {
  vi.mocked(getEmployerAccounts).mockRejectedValue(new Error("Account list is unreadable"));
  show();
  expect(await screen.findByRole("alert")).toHaveTextContent("Account list is unreadable");
  expect(screen.getByRole("button", { name: "Refresh" })).toBeInTheDocument();
});
