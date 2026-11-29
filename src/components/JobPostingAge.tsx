import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { Job } from "../lib/types";

export default function JobPostingAge({ job }: { job: Job }) {
  const { t, i18n } = useTranslation("jobs");
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 60000);
    return () => clearInterval(timer);
  }, []);
  const posted = job.posted_at ? new Date(job.posted_at) : null;
  const elapsed = posted ? now - posted.getTime() : NaN;
  const known = Number.isFinite(elapsed) && elapsed >= 0;
  const days = Math.floor(elapsed / 86400000);
  const age = days < 1 ? t("postingAge.lessThanDay") : t("postingAge.days", { count: days });

  return (
    <p className="text-[12px] text-muted-foreground mt-1" title={job.posting_date_text || undefined}>
      {known && posted ? (
        <>
          {t(job.reposted ? "postingAge.reposted" : "postingAge.posted", {
            date: posted.toLocaleDateString(i18n?.language, { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" }),
          })}
          {" · "}
          {t(job.posted_at_estimated ? "postingAge.estimatedAge" : "postingAge.age", { age })}
          {job.reposted && ` · ${t("postingAge.originalUnknown")}`}
        </>
      ) : t("postingAge.unknown")}
    </p>
  );
}
