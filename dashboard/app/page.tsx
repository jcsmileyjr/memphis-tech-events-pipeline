import { Suspense } from "react";
import AiShareChart from "@/components/AiShareChart";
import CategoryChart from "@/components/CategoryChart";
import ChartCard from "@/components/ChartCard";
import GroupChart from "@/components/GroupChart";
import HourChart from "@/components/HourChart";
import MonthlyChart from "@/components/MonthlyChart";
import SecurityChart from "@/components/SecurityChart";
import StatusNotice from "@/components/StatusNotice";
import TotalCard from "@/components/TotalCard";
import {
  API_BASE_URL,
  type AiMonthCount,
  fetchAiEventsPerMonth,
  fetchEventsPerCategory,
  fetchEventsPerHour,
  fetchEventsPerMonth,
  fetchSecurityEvents,
  type SecurityEvents,
  fetchTopGroups,
  fetchTotalEvents,
} from "@/lib/api";
import { hourLabel, percent, shareLabel } from "@/lib/format";

const Q_MONTH = "How many events happen per month?";
const Q_CATEGORY = "Which event categories dominate?";
const Q_GROUP = "Which groups are most active?";
const Q_HOUR = "What time of day do events usually happen?";
const Q_AI = "Is AI growing, or is everything?";
const Q_SECURITY = "Is security only a MemSec conversation, or is it showing up across Memphis tech?";

// The page shell is static; the data (fetched with cache: "no-store") streams in at
// request time inside this Suspense boundary, so the build never calls the API.
export default function Home() {
  return (
    <Suspense
      fallback={
        <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-8 sm:px-6">
          <h1 className="text-3xl font-bold text-slate-900">Memphis Tech Events</h1>
          <p role="status" className="mt-2 text-slate-700">
            Loading data from the API…
          </p>
        </main>
      }
    >
      <Dashboard />
    </Suspense>
  );
}

async function Dashboard() {
  const [total, months, categories, groups, hours, aiMonths, security] = await Promise.all([
    fetchTotalEvents(),
    fetchEventsPerMonth(),
    fetchEventsPerCategory(),
    fetchTopGroups(),
    fetchEventsPerHour(),
    fetchAiEventsPerMonth(),
    fetchSecurityEvents(),
  ]);

  const everythingFailed = [total, months, categories, groups, hours, aiMonths, security].every((r) => !r.ok);

  return (
    <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-8 sm:px-6">
      <header>
        <h1 className="text-3xl font-bold text-slate-900">Memphis Tech Events</h1>
        <p className="mt-2 max-w-3xl text-slate-700">
          Six questions about Memphis tech event data, answered from the read-only stats API on top of the
          PostgreSQL warehouse. Data is as fresh as the last pipeline run.
        </p>
      </header>

      {everythingFailed && (
        <p role="alert" className="mt-6 rounded-md border border-red-700 bg-red-50 p-4 text-red-900">
          <strong>The dashboard can’t reach the API.</strong> Expected it at {API_BASE_URL}. Start it from the
          project root with <code>uvicorn api.main:app</code>, then reload this page.
        </p>
      )}

      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <div className="lg:col-span-2">
          {total.ok ? (
            <TotalCard total={total.data.total} />
          ) : (
            <StatusNotice id="total" question="How many events are in the warehouse?" kind="error" message={total.error} />
          )}
        </div>

        {!months.ok ? (
          <StatusNotice id="month" question={Q_MONTH} kind="error" message={months.error} />
        ) : months.data.length === 0 ? (
          <StatusNotice id="month" question={Q_MONTH} kind="empty" message="The API returned no months." />
        ) : (
          <ChartCard
            id="month"
            question={Q_MONTH}
            summary={`Events by month, from ${months.data[0].month} to ${months.data[months.data.length - 1].month}. Busiest month: ${
              [...months.data].sort((a, b) => b.event_count - a.event_count)[0].month
            } with ${Math.max(...months.data.map((m) => m.event_count))} events.`}
            note="Months with no events are still shown. The latest month may be incomplete if it includes upcoming events."
            table={{ headers: ["Month", "Events"], rows: months.data.map((m) => [m.month, m.event_count]) }}
          >
            <MonthlyChart data={months.data} />
          </ChartCard>
        )}

        {!categories.ok ? (
          <StatusNotice id="category" question={Q_CATEGORY} kind="error" message={categories.error} />
        ) : categories.data.length === 0 ? (
          <StatusNotice id="category" question={Q_CATEGORY} kind="empty" message="The API returned no categories." />
        ) : (
          <ChartCard
            id="category"
            question={Q_CATEGORY}
            summary={`All-time events per category. ${categories.data[0].event_category} leads with ${categories.data[0].event_count} events.`}
            note="All events, all time."
            table={{
              headers: ["Category", "Events"],
              rows: categories.data.map((c) => [c.event_category, c.event_count]),
            }}
          >
            <CategoryChart data={categories.data} />
          </ChartCard>
        )}

        {!groups.ok ? (
          <StatusNotice id="group" question={Q_GROUP} kind="error" message={groups.error} />
        ) : groups.data.items.length === 0 ? (
          <StatusNotice id="group" question={Q_GROUP} kind="empty" message="No events with a group were found." />
        ) : (
          <ChartCard
            id="group"
            question={Q_GROUP}
            summary={`Top ${groups.data.items.length} groups by number of events. ${groups.data.items[0].group_name} leads with ${groups.data.items[0].event_count} events.`}
            note={
              <>
                <strong>Coverage:</strong> {groups.data.events_with_group} of {groups.data.events_in_window} events (
                {percent(groups.data.events_with_group, groups.data.events_in_window)}) have a group; the rest are
                not counted here. Window: the last {groups.data.window_days} days plus upcoming events.
              </>
            }
            table={{
              headers: ["Group", "Events"],
              rows: groups.data.items.map((g) => [g.group_name, g.event_count]),
            }}
          >
            <GroupChart data={groups.data.items} />
          </ChartCard>
        )}

        {!hours.ok ? (
          <StatusNotice id="hour" question={Q_HOUR} kind="error" message={hours.error} />
        ) : hours.data.items.length === 0 ? (
          <StatusNotice id="hour" question={Q_HOUR} kind="empty" message="No events have a usable start time." />
        ) : (
          <ChartCard
            id="hour"
            question={Q_HOUR}
            summary={`Events by start hour. Busiest hour: ${hourLabel(
              [...hours.data.items].sort((a, b) => b.event_count - a.event_count)[0].hour,
            )} with ${Math.max(...hours.data.items.map((h) => h.event_count))} events.`}
            note={
              <>
                Showing {hours.data.events_with_time} of {hours.data.events_total} events. Excluded:{" "}
                {hours.data.excluded_no_time} with no start time and {hours.data.excluded_placeholder} with the
                23:59 placeholder time. Times are Memphis local time.
              </>
            }
            table={{
              headers: ["Start hour", "Events"],
              rows: hours.data.items.map((h) => [hourLabel(h.hour), h.event_count]),
            }}
          >
            <HourChart data={hours.data.items} />
          </ChartCard>
        )}

        <div className="lg:col-span-2">
          {!aiMonths.ok ? (
            <StatusNotice id="ai" question={Q_AI} kind="error" message={aiMonths.error} />
          ) : aiMonths.data.length === 0 ? (
            <StatusNotice id="ai" question={Q_AI} kind="empty" message="The API returned no months." />
          ) : (
            <AiSection months={aiMonths.data} />
          )}
        </div>

        <div className="lg:col-span-2">
          {!security.ok ? (
            <StatusNotice id="security" question={Q_SECURITY} kind="error" message={security.error} />
          ) : security.data.months.length === 0 ? (
            <StatusNotice id="security" question={Q_SECURITY} kind="empty" message="The API returned no months." />
          ) : (
            <SecuritySection data={security.data} />
          )}
        </div>
      </div>

      <footer className="mt-8 text-sm text-slate-700">
        Source: Contentful → extract → transform → load → PostgreSQL star schema → read-only FastAPI → this page.
      </footer>
    </main>
  );
}

/** The "AI events over time" section: AI events per month (bars) and AI's share of all events (line). */
function AiSection({ months }: { months: AiMonthCount[] }) {
  const complete = months.filter((m) => m.ai_share !== null && !m.has_upcoming_events);
  const peak = [...complete].sort((a, b) => (b.ai_share ?? 0) - (a.ai_share ?? 0))[0];
  const partial = months.filter((m) => m.has_upcoming_events).map((m) => m.month);
  const aiTotal = months.reduce((sum, m) => sum + m.ai_count, 0);
  const keywordOnly = months.reduce((sum, m) => sum + m.ai_keyword_only_count, 0);

  return (
    <ChartCard
      id="ai"
      question={Q_AI}
      summary={`AI events per month and AI's share of all events, from ${months[0].month} to ${months[months.length - 1].month}.${
        peak ? ` Highest share in a complete month: ${peak.month}, ${shareLabel(peak.ai_share)}.` : ""
      }`}
      note={
        <>
          <strong>Definition:</strong> an event counts as AI if its category is AI, or its name contains one of
          these as a whole word: AI, LLM, GPT, machine learning, artificial intelligence, agent, agentic, Copilot,
          RAG, NotebookLM, Gemini, Claude, Foundry (descriptions are not searched). {keywordOnly} of the {aiTotal}{" "}
          AI events matched by keyword only, because the AI category is applied inconsistently. Share = AI events
          ÷ all events that month; read it with the counts, since a month holds only a few dozen events.
          {partial.length > 0 && (
            <>
              {" "}
              <strong>Provisional:</strong> {partial.join(", ")} still {partial.length === 1 ? "has" : "have"}{" "}
              upcoming events (hatched bar, hollow marker).
            </>
          )}{" "}
          The first month starts partway through, on 5 Sep 2025.
        </>
      }
      table={{
        headers: ["Month", "All events", "AI events", "AI share", "AI by keyword only", "Has upcoming events"],
        rows: months.map((m) => [
          m.month,
          m.event_count,
          m.ai_count,
          shareLabel(m.ai_share),
          m.ai_keyword_only_count,
          m.has_upcoming_events ? "yes" : "no",
        ]),
      }}
    >
      <AiShareChart data={months} />
    </ChartCard>
  );
}

/** Security events per month, MemSec against everyone else. */
function SecuritySection({ data }: { data: SecurityEvents }) {
  const { months, other_group_count: groupCount, top_other_group: top } = data;
  const memsec = months.reduce((sum, m) => sum + m.memsec_count, 0);
  const others = months.reduce((sum, m) => sum + m.other_count, 0);
  const partial = months.filter((m) => m.has_upcoming_events).map((m) => m.month);

  return (
    <ChartCard
      id="security"
      question={Q_SECURITY}
      summary={`${others} of ${memsec + others} security events (${percent(others, memsec + others)}) were not MemSec's.${
        top ? ` Besides MemSec, ${groupCount} groups have held at least one; ${top.group_name} has the most, with ${top.event_count}.` : ""
      }`}
      note={
        <>
          <strong>Definition:</strong> every MemSec event counts. Another event counts if its name contains one of
          these as a whole word: security, secure, securing, cybersecurity, cyber, infosec, hacked, hacker, hacking,
          capture the flag, CTF, phishing, cryptography, privacy, ransomware (descriptions are not searched, and
          hackathons do not count). A recurring series counts once per session.
          {partial.length > 0 && (
            <>
              {" "}
              <strong>Provisional:</strong> {partial.join(", ")} still {partial.length === 1 ? "has" : "have"}{" "}
              upcoming events (hatched bars).
            </>
          )}
        </>
      }
      table={{
        headers: ["Month", "MemSec", "Everyone else", "Has upcoming events"],
        rows: months.map((m) => [m.month, m.memsec_count, m.other_count, m.has_upcoming_events ? "yes" : "no"]),
      }}
    >
      <SecurityChart data={months} />
    </ChartCard>
  );
}
