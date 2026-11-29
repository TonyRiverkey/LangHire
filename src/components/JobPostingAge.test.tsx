import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, render, screen } from "@testing-library/react";
import { createInstance } from "i18next";
import { I18nextProvider } from "react-i18next";
import JobPostingAge from "./JobPostingAge";
import en from "../locales/en/jobs.json";
import type { Job } from "../lib/types";

const i18n = createInstance();
await i18n.init({ lng: "en", resources: { en: { jobs: en } }, interpolation: { escapeValue: false } });
const job: Job = { url: "https://example.com/job", title: "HR Partner", company: "Example",
  location: "Vancouver", easy_apply: false, status: "pending" };
const show = (fields: Partial<Job>) => render(
  <I18nextProvider i18n={i18n}><JobPostingAge job={{ ...job, ...fields }} /></I18nextProvider>,
);

beforeEach(() => { vi.spyOn(Date, "now").mockReturnValue(Date.parse("2026-11-28T12:00:00Z")); });
afterEach(() => { vi.restoreAllMocks(); });

it("shows the source date and elapsed time", () => {
  show({ posted_at: "2026-11-21T12:00:00Z" });
  expect(screen.getByText(/Posted Nov 21, 2026/)).toHaveTextContent("7 days");
});

it("preserves the source calendar date for date-only postings", () => {
  show({ posted_at: "2026-11-20T00:00:00+00:00" });
  expect(screen.getByText(/Posted Nov 20, 2026/)).toBeInTheDocument();
});

it("marks estimates and reposts, retaining source evidence", () => {
  show({ posted_at: "2026-11-21T12:00:00Z", posted_at_estimated: true,
    reposted: true, posting_date_text: "Reposted 1 week ago" });
  const label = screen.getByTitle("Reposted 1 week ago");
  expect(label).toHaveTextContent("Reposted Nov 21, 2026");
  expect(label).toHaveTextContent("7 days ago");
  expect(label).toHaveTextContent("estimated");
  expect(label).toHaveTextContent("Original opening date unknown");
});

it.each([undefined, "invalid", "2026-12-10T12:00:00Z"])("shows unavailable for missing, invalid or future dates: %s", posted_at => {
  show({ posted_at, collected_at: "2026-11-20T12:00:00Z" });
  expect(screen.getByText("Posting date unavailable")).toBeInTheDocument();
});

it.each([["2026-11-28T11:00:00Z", "less than a day"], ["2026-11-27T12:00:00Z", "1 day"]])(
  "handles recent dates and singular days: %s", (posted_at, age) => {
    show({ posted_at });
    expect(screen.getByText(/Posted Nov/)).toHaveTextContent(age);
  },
);

it("updates the elapsed time while the page stays open", () => {
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
  show({ posted_at: "2026-11-21T12:00:00Z" });
  vi.mocked(Date.now).mockReturnValue(Date.parse("2026-11-29T12:00:00Z"));
  act(() => vi.advanceTimersByTime(60000));
  expect(screen.getByText(/Posted Nov 21, 2026/)).toHaveTextContent("8 days");
  vi.useRealTimers();
});
