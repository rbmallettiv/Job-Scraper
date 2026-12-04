import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
  type RefObject,
} from "react";

type IconName =
  | "activity"
  | "arrow"
  | "briefcase"
  | "building"
  | "check"
  | "chevron"
  | "clock"
  | "close"
  | "command"
  | "compass"
  | "copy"
  | "degree"
  | "external"
  | "filter"
  | "grid"
  | "location"
  | "menu"
  | "people"
  | "radar"
  | "search"
  | "shield"
  | "sparkles"
  | "star"
  | "target"
  | "travel"
  | "trend";

function Icon({
  name,
  size = 18,
  className = "",
}: {
  name: IconName;
  size?: number;
  className?: string;
}) {
  const paths: Record<IconName, ReactNode> = {
    activity: <path d="M3 12h4l2.2-6 4.1 12 2.2-6H21" />,
    arrow: (
      <>
        <path d="m9 18 6-6-6-6" />
        <path d="M4 12h11" />
      </>
    ),
    briefcase: (
      <>
        <rect x="3" y="7" width="18" height="13" rx="2" />
        <path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M3 12h18M10 12v2h4v-2" />
      </>
    ),
    building: (
      <>
        <path d="M4 21V5l8-3v19M4 9h8M4 13h8M4 17h8M12 8h8v13M16 12h1M16 16h1" />
        <path d="M2 21h20" />
      </>
    ),
    check: <path d="m5 12.5 4.5 4.5L19 7.5" />,
    chevron: <path d="m8 10 4 4 4-4" />,
    clock: (
      <>
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7v5l3 2" />
      </>
    ),
    close: <path d="m6 6 12 12M18 6 6 18" />,
    command: (
      <>
        <path d="M9 6v12M15 6v12M6 9h12M6 15h12" />
        <circle cx="6" cy="6" r="3" />
        <circle cx="18" cy="6" r="3" />
        <circle cx="6" cy="18" r="3" />
        <circle cx="18" cy="18" r="3" />
      </>
    ),
    compass: (
      <>
        <circle cx="12" cy="12" r="9" />
        <path d="m15.5 8.5-2 5-5 2 2-5 5-2Z" />
      </>
    ),
    copy: (
      <>
        <rect x="9" y="9" width="11" height="11" rx="2" />
        <path d="M5 15V6a2 2 0 0 1 2-2h9" />
      </>
    ),
    degree: (
      <>
        <path d="m2 9 10-5 10 5-10 5L2 9Z" />
        <path d="M6 11.5V16c0 1.4 2.7 3 6 3s6-1.6 6-3v-4.5M22 9v6" />
      </>
    ),
    external: (
      <>
        <path d="M14 4h6v6M20 4l-9 9" />
        <path d="M18 14v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4" />
      </>
    ),
    filter: <path d="M4 6h16M7 12h10M10 18h4" />,
    grid: (
      <>
        <rect x="3" y="3" width="7" height="7" rx="1" />
        <rect x="14" y="3" width="7" height="7" rx="1" />
        <rect x="3" y="14" width="7" height="7" rx="1" />
        <rect x="14" y="14" width="7" height="7" rx="1" />
      </>
    ),
    location: (
      <>
        <path d="M20 10c0 5-8 11-8 11S4 15 4 10a8 8 0 1 1 16 0Z" />
        <circle cx="12" cy="10" r="2.5" />
      </>
    ),
    menu: <path d="M4 7h16M4 12h16M4 17h16" />,
    people: (
      <>
        <path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" />
        <circle cx="9" cy="7" r="4" />
        <path d="M22 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8" />
      </>
    ),
    radar: (
      <>
        <circle cx="12" cy="12" r="9" />
        <circle cx="12" cy="12" r="5" />
        <circle cx="12" cy="12" r="1" />
        <path d="m12 12 6-6" />
      </>
    ),
    search: (
      <>
        <circle cx="11" cy="11" r="7" />
        <path d="m20 20-4-4" />
      </>
    ),
    shield: (
      <>
        <path d="M12 3 5 6v5c0 4.6 2.9 8.1 7 10 4.1-1.9 7-5.4 7-10V6l-7-3Z" />
        <path d="m9 12 2 2 4-4" />
      </>
    ),
    sparkles: (
      <path d="m12 3 1 3.4L16.5 8 13 9.2 12 13l-1.2-3.8L7.5 8l3.3-1.6L12 3ZM18.5 14l.7 2.1 2.3.9-2.3.9-.7 2.1-.8-2.1-2.2-.9 2.2-.9.8-2.1ZM5.5 13l.7 2 2.3 1-2.3.8-.7 2.2-.8-2.2-2.2-.8 2.2-1 .8-2Z" />
    ),
    star: <path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-3-5.6 3 1.1-6.2L3 9.6l6.2-.9L12 3Z" />,
    target: (
      <>
        <circle cx="12" cy="12" r="9" />
        <circle cx="12" cy="12" r="4" />
        <path d="M12 3v2M21 12h-2M12 21v-2M3 12h2" />
      </>
    ),
    travel: (
      <>
        <circle cx="12" cy="12" r="9" />
        <path d="M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18" />
      </>
    ),
    trend: (
      <>
        <path d="m3 17 6-6 4 4 8-9" />
        <path d="M15 6h6v6" />
      </>
    ),
  };

  return (
    <svg
      className={className}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {paths[name]}
    </svg>
  );
}

type Status =
  | ""
  | "interested"
  | "applied"
  | "screening"
  | "interviewing"
  | "offer"
  | "passed"
  | "rejected";
type Channel = "" | "referral" | "cold" | "skillbridge";
type Clearance = "none" | "eligible" | "active";
type View = "Overview" | "Jobs" | "Network" | "Companies" | "Analytics";

type Job = {
  id: string;
  company: string;
  title: string;
  location: string;
  remote: boolean;
  postedDaysAgo: number;
  /** Null when a tracked role was never scored. */
  match: number | null;
  salaryMin: number | null;
  salaryMax: number | null;
  clearance: Clearance;
  engineeringDegree: boolean;
  travel: number | null;
  status: Status;
  channel: Channel;
  /** Furthest funnel stage reached: 1 applied, 2 screen, 3 interview, 4 offer. */
  stage: number;
  saved: boolean;
  closed: boolean;
  url: string;
  /** Why the role fits, from the match scorer. */
  summary: string;
  /** Opening of the posting itself. */
  excerpt: string;
  /** The posting's stated minimums against your record; null until checked. */
  eligibility?: Eligibility | null;
};

type Reach = "meets" | "stretch" | "out_of_reach" | "unclear";

type Eligibility = {
  verdict: Reach;
  requiredYears: number | null;
  candidateYears: number | null;
  requirements: string[];
  gaps: string[];
  /** Missing today but fixable or arguable (a short course, an adjacent degree). */
  softGaps?: string[];
  note: string;
};

type Contact = {
  id: number;
  name: string;
  company: string;
  notes: string;
  email: string;
  linkedin: string;
  lastContacted: string | null;
  warm: boolean;
};

type Company = {
  name: string;
  health: string;
  signal: string;
  roles: number;
  best: number;
  contacts: number;
};

type Dashboard = {
  user: { name: string; availability: string };
  jobs: Job[];
  contacts: Contact[];
  companies: Company[];
  weeklyActions: number[];
  mission: { done: number; goal: number };
  sources: number;
  lastScan: string | null;
};

type ScanState = { running: boolean; done: number; total: number };

// Set when the page is built for the deployed app. Left unset in the Figma Make
// preview, which runs on the sample data below and saves nothing.
const API: string | undefined = import.meta.env.VITE_AZIMUTH_API;
const CONTACTS_URL = "/recruiters";

async function request<T>(path: string, options: { method?: "POST"; body?: unknown } = {}) {
  const response = await fetch(`${API}${path}`, {
    method: options.method ?? "GET",
    credentials: "same-origin",
    headers: {
      Accept: "application/json",
      ...(options.body === undefined ? {} : { "Content-Type": "application/json" }),
    },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  if (response.status === 401) {
    window.location.assign("/login");
    throw new Error("Signed out");
  }
  if (!response.ok) throw new Error(`Request failed: ${response.status}`);
  return (await response.json()) as T;
}

const daysAgo = (days: number) => new Date(Date.now() - days * 86400000).toISOString().slice(0, 10);

// Sample feed for the design preview, in the same shape the live API returns.
const SAMPLE_JOBS: Job[] = [
  {
    id: "sample-1",
    saved: false,
    company: "Anduril Industries",
    title: "Deployment & Training Lead, Army",
    location: "Irvine, CA",
    remote: false,
    postedDaysAgo: 24,
    match: 88,
    salaryMin: 117000,
    salaryMax: 154000,
    clearance: "eligible",
    engineeringDegree: false,
    travel: 60,
    status: "interested",
    stage: 0,
    closed: false,
    channel: "",
    url: "https://job-boards.greenhouse.io/andurilindustries/jobs/5256897007",
    excerpt:
      "Field air defense systems with Army units, from site setup through operator training and certification.",
    summary:
      "You have run squadron deployments end to end and hold an instructor qualification. The gap is a resume line showing you built training for a newly fielded system.",
  },
  {
    id: "sample-2",
    saved: true,
    company: "Anduril Industries",
    title: "Deployment Operations Manager",
    location: "Costa Mesa, CA",
    remote: false,
    postedDaysAgo: 167,
    match: 84,
    salaryMin: 147000,
    salaryMax: 196000,
    clearance: "eligible",
    engineeringDegree: false,
    travel: 20,
    status: "interested",
    stage: 0,
    closed: false,
    channel: "",
    url: "https://job-boards.greenhouse.io/andurilindustries/jobs/5005173007",
    excerpt:
      "Plan and run the logistics behind international deployments of Anduril systems, across customers and test sites.",
    summary:
      "You meet all four required qualifications: 5+ years in operations and logistics with an international focus, a supply chain degree, 20% travel, and Secret eligibility.",
  },
  {
    id: "sample-3",
    saved: false,
    company: "Anduril Industries",
    title: "Deployment Lead",
    location: "Irvine, CA",
    remote: false,
    postedDaysAgo: 12,
    match: 82,
    salaryMin: null,
    salaryMax: null,
    clearance: "eligible",
    engineeringDegree: false,
    travel: 50,
    status: "",
    stage: 0,
    closed: false,
    channel: "",
    url: "https://job-boards.greenhouse.io/andurilindustries/jobs/5249532007",
    excerpt:
      "Own a fielded system at a customer site: installation, operator readiness, and feedback to the product team.",
    summary:
      "Your time as the interface between contractor engineers and operators is the core of this job. Travel is about half the year.",
  },
  {
    id: "sample-4",
    saved: false,
    company: "Anduril Industries",
    title: "Mission Operations Manager, C2",
    location: "Irvine, CA",
    remote: false,
    postedDaysAgo: 62,
    match: 82,
    salaryMin: 146000,
    salaryMax: 194000,
    clearance: "eligible",
    engineeringDegree: false,
    travel: 50,
    status: "",
    stage: 0,
    closed: false,
    channel: "",
    url: "https://job-boards.greenhouse.io/andurilindustries/jobs/5215698007",
    excerpt:
      "Lead mission operations for command-and-control deployments, translating operational needs into requirements.",
    summary:
      "Air operations integration and requirements translation both appear on your resume. Command-and-control hardware and networking are preferred, not required.",
  },
  {
    id: "sample-5",
    saved: false,
    company: "Rune Technologies",
    title: "Mission Manager",
    location: "Rosslyn, VA",
    remote: false,
    postedDaysAgo: 35,
    match: 80,
    salaryMin: 140000,
    salaryMax: 200000,
    clearance: "eligible",
    engineeringDegree: false,
    travel: 50,
    status: "",
    stage: 0,
    closed: false,
    channel: "",
    url: "https://jobs.ashbyhq.com/runetech/10a8cb91-51d3-4d6f-8ce8-76732d56b9e3",
    excerpt:
      "Embed with military units to deploy logistics software, lead user training, and turn field needs into program plans.",
    summary:
      "The posting prefers 4+ years in military logistics or sustainment. Your supply chain degree and deployment planning cover it. The role is based in Virginia.",
  },
  {
    id: "sample-6",
    saved: false,
    company: "Saronic",
    title: "Mission Operations Specialist (Program)",
    location: "San Diego, CA",
    remote: false,
    postedDaysAgo: 110,
    match: 78,
    salaryMin: null,
    salaryMax: null,
    clearance: "none",
    engineeringDegree: false,
    travel: 80,
    status: "",
    stage: 0,
    closed: false,
    channel: "",
    url: "https://jobs.ashbyhq.com/saronic/d01d4903-eef6-45f6-83b8-06b40abae2d5",
    excerpt:
      "Coordinate field deployments of autonomous surface vessels and support customers on the water.",
    summary:
      "Field leadership and project coordination match. Expect up to 80% travel, and the maritime domain is new to you.",
  },
  {
    id: "sample-7",
    saved: false,
    company: "Vannevar Labs",
    title: "Mission Lead (Clearance Required)",
    location: "Honolulu, HI",
    remote: false,
    postedDaysAgo: 160,
    match: 78,
    salaryMin: 150000,
    salaryMax: 170000,
    clearance: "active",
    engineeringDegree: false,
    travel: null,
    status: "",
    stage: 0,
    closed: false,
    channel: "",
    url: "https://boards.greenhouse.io/vannevarlabs/jobs/5099077007",
    excerpt:
      "Work alongside users in operational settings to find which problems the product should solve next.",
    summary:
      "It requires an active TS/SCI, which you hold and most applicants do not. The role is on site in Honolulu.",
  },
  {
    id: "sample-8",
    saved: false,
    company: "Skydio",
    title: "Program Manager, Major Deployments",
    location: "Remote, US",
    remote: true,
    postedDaysAgo: 67,
    match: 74,
    salaryMin: 150000,
    salaryMax: 180000,
    clearance: "none",
    engineeringDegree: false,
    travel: null,
    status: "applied",
    stage: 1,
    closed: false,
    channel: "referral",
    url: "https://jobs.ashbyhq.com/skydio/c9bc66c4-b813-4ed8-b513-c77ccad59ccf",
    excerpt:
      "Run large drone deployments for government customers, from contract award to fielded fleet.",
    summary:
      "Deployment planning and aviation operations are strong matches. Budget and contract ownership is the thinnest part of your record.",
  },
  {
    id: "sample-9",
    saved: false,
    company: "Anduril Industries",
    title: "Senior Product Manager, Forward Deployed",
    location: "Costa Mesa, CA",
    remote: false,
    postedDaysAgo: 34,
    match: 68,
    salaryMin: 166000,
    salaryMax: 220000,
    clearance: "eligible",
    engineeringDegree: false,
    travel: null,
    status: "",
    stage: 0,
    closed: false,
    channel: "",
    url: "https://job-boards.greenhouse.io/andurilindustries/jobs/5254920007",
    excerpt:
      "Sit with operational users, define mission threads and features, and build the roadmap from what you learn.",
    summary:
      "It accepts an equivalent record of turning hard user problems into fielded solutions, which your fielding work supports. It also asks for design work in Figma.",
  },
  {
    id: "sample-10",
    saved: false,
    company: "Firestorm Labs",
    title: "Senior Product Manager, UAS Development",
    location: "San Diego, CA",
    remote: false,
    postedDaysAgo: 5,
    match: 58,
    salaryMin: null,
    salaryMax: null,
    clearance: "none",
    engineeringDegree: false,
    travel: null,
    status: "",
    stage: 0,
    closed: false,
    channel: "",
    url: "https://jobs.gem.com/firestorm",
    excerpt:
      "Lead product for modular unmanned aircraft, from operator requirements through production.",
    summary:
      "Aviation operations and operator feedback carry over. The posting expects prior time in a product manager seat.",
  },
];

const SAMPLE_CONTACTS: Contact[] = [
  {
    id: 1,
    name: "Jordan Mitchell",
    company: "Skydio",
    notes:
      "Director, Mission Success. Former squadron colleague. Follow up on the Major Deployments referral.",
    email: "",
    linkedin: "",
    lastContacted: daysAgo(6),
    warm: true,
  },
  {
    id: 2,
    name: "Kara Lindqvist",
    company: "Anduril Industries",
    notes: "Deployment Lead. Same squadron, 2022 to 2023. Ask how the deployments team hires.",
    email: "",
    linkedin: "",
    lastContacted: daysAgo(20),
    warm: true,
  },
  {
    id: 3,
    name: "Rafael Vega",
    company: "Rune Technologies",
    notes: "Mission Manager. Lehigh alumni network. Send a first note.",
    email: "",
    linkedin: "",
    lastContacted: null,
    warm: false,
  },
  {
    id: 4,
    name: "Dana Whitlock",
    company: "Saronic",
    notes: "Recruiter, Operations. Share availability for a first call.",
    email: "",
    linkedin: "",
    lastContacted: null,
    warm: false,
  },
];

const SAMPLE_INTEL: Record<string, { health: string; signal: string }> = {
  "Anduril Industries": {
    health: "Strong",
    signal:
      "31 deployment and mission operations roles open. A typical posting closes in about 19 days.",
  },
  Saronic: {
    health: "Strong",
    signal: "Holds a $392M Navy production contract and raised $1.75B in March 2026.",
  },
  "Vannevar Labs": {
    health: "Strong",
    signal: "Reports about $80M in revenue and has been profitable since 2022.",
  },
  Skydio: {
    health: "Strong",
    signal: "Won the Army's largest small-drone order from a single vendor.",
  },
  "Rune Technologies": {
    health: "Stable",
    signal: "Its $99M Army contract is a ceiling. About $2.3M has been obligated so far.",
  },
  "Firestorm Labs": {
    health: "Strong",
    signal: "Raised $82M in April 2026 and grew from 40 to more than 160 people.",
  },
};

const SAMPLE: Dashboard = {
  user: { name: "Sample User", availability: "Available April 2027" },
  jobs: SAMPLE_JOBS,
  contacts: SAMPLE_CONTACTS,
  companies: Object.entries(SAMPLE_INTEL)
    .map(([name, intel]) => {
      const roles = SAMPLE_JOBS.filter((job) => job.company === name);
      return {
        name,
        ...intel,
        roles: roles.length,
        best: Math.max(...roles.map((job) => job.match ?? 0)),
        contacts: SAMPLE_CONTACTS.filter((contact) => contact.company === name).length,
      };
    })
    .sort((a, b) => b.roles - a.roles || b.best - a.best),
  weeklyActions: [1, 2, 1, 3, 2, 4, 3, 5],
  mission: { done: 3, goal: 5 },
  sources: Object.keys(SAMPLE_INTEL).length,
  lastScan: new Date(Date.now() - 8 * 60000).toISOString(),
};

const EMPTY: Dashboard = {
  user: { name: "", availability: "" },
  jobs: [],
  contacts: [],
  companies: [],
  weeklyActions: [0, 0, 0, 0, 0, 0, 0, 0],
  mission: { done: 0, goal: 0 },
  sources: 0,
  lastScan: null,
};

const MATCH_THRESHOLDS = [0, 50, 65, 80];
const DEFAULT_MATCH = 65;
const PAGE_SIZE = 30;
const SORTS = ["Within reach", "Best match", "Newest", "Salary"] as const;
type Sort = (typeof SORTS)[number];

const STATUS_LABEL: Record<Status, string> = {
  "": "Not tracked",
  interested: "Interested",
  applied: "Applied",
  screening: "Recruiter screen",
  interviewing: "Interviewing",
  offer: "Offer",
  passed: "Passed on it",
  rejected: "Rejected",
};
const CHANNEL_LABEL: Record<Channel, string> = {
  "": "Not set",
  referral: "Referral",
  cold: "Cold apply",
  skillbridge: "SkillBridge",
};
const STAGE: Record<Status, number> = {
  "": 0,
  interested: 0,
  applied: 1,
  screening: 2,
  interviewing: 3,
  offer: 4,
  passed: 0,
  rejected: 1,
};

type Focus = "reach" | "saved" | "pipeline" | "new" | "clearance" | "remote" | "posted-pay";
const FOCUS_OPTIONS: { key: Focus; label: string }[] = [
  { key: "reach", label: "Within reach" },
  { key: "saved", label: "Saved" },
  { key: "pipeline", label: "Tracked" },
  { key: "new", label: "New in 14 days" },
  { key: "clearance", label: "Uses your clearance" },
  { key: "remote", label: "Remote" },
  { key: "posted-pay", label: "Pay posted" },
];

const NAV: { label: View; icon: IconName }[] = [
  { label: "Overview", icon: "grid" },
  { label: "Jobs", icon: "briefcase" },
  { label: "Network", icon: "people" },
  { label: "Companies", icon: "building" },
  { label: "Analytics", icon: "activity" },
];

// Server-rendered pages that share this shell.
const TOOL_LINKS: { href: string; label: string; icon: IconName }[] = [
  { href: "/recruiters", label: "Recruiters", icon: "people" },
  { href: "/stories", label: "Stories", icon: "sparkles" },
  { href: "/intel", label: "Intel", icon: "radar" },
  { href: "/moat", label: "Moat", icon: "shield" },
  { href: "/develop", label: "Develop", icon: "trend" },
  { href: "/decide", label: "Decide", icon: "compass" },
  { href: "/negotiate", label: "Negotiate", icon: "target" },
  { href: "/companies", label: "Companies", icon: "building" },
  { href: "/keywords", label: "Filters", icon: "filter" },
  { href: "/settings", label: "Settings", icon: "command" },
  { href: "/export/all.zip", label: "Export data", icon: "external" },
];

const LOGO_COLORS = [
  "#171c2b",
  "#3b3466",
  "#1c5970",
  "#315b4a",
  "#6b4b25",
  "#7a3b2e",
  "#4a3b5c",
  "#2f4b6b",
];

function initialsOf(name: string) {
  const words = name
    .replace(/[^A-Za-z0-9 ]/g, " ")
    .split(" ")
    .filter(Boolean);
  if (words.length === 0) return "?";
  const letters = words.length === 1 ? words[0].slice(0, 2) : words[0][0] + words[1][0];
  return letters.toUpperCase();
}

function colorOf(name: string) {
  let hash = 0;
  for (const char of name) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  return LOGO_COLORS[hash % LOGO_COLORS.length];
}

const scoreOf = (job: Job) => job.match ?? 0;
// Ranking for the "Within reach" sort: roles you meet, then stretches, then
// roles not yet checked, then roles out of reach.
const REACH_RANK: Record<Reach, number> = { meets: 0, stretch: 1, unclear: 2, out_of_reach: 3 };
const reachRank = (job: Job) => (job.eligibility ? REACH_RANK[job.eligibility.verdict] : 2);

function reachLabel(e: Eligibility) {
  const years =
    e.requiredYears && e.candidateYears !== null && e.requiredYears > e.candidateYears
      ? `${e.requiredYears} yrs asked`
      : "";
  if (e.verdict === "meets") return "Within reach";
  if (e.verdict === "stretch") return years ? `Stretch · ${years}` : "Stretch";
  if (e.gaps.length > 0) return `Out of reach · ${e.gaps[0]}`;
  return years ? `Out of reach · ${years}` : "Out of reach";
}

const isNew = (job: Job) => job.postedDaysAgo <= 14;
/** Still worth acting on: the posting is up and it has not been passed on or rejected. */
const isActive = (job: Job) => !job.closed && job.status !== "passed" && job.status !== "rejected";
/** Furthest funnel stage. A cleared or interest-only status is not an application. */
const stageOf = (job: Job) =>
  job.status === "" || job.status === "interested"
    ? 0
    : Math.max(STAGE[job.status] ?? 0, job.stage ?? 0);

function formatSalary(job: Job) {
  if (job.salaryMin === null || job.salaryMax === null) return "Pay not posted";
  const k = (n: number) => `$${Math.round(n / 1000)}k`;
  return `${k(job.salaryMin)}–${k(job.salaryMax)}`;
}

function formatAge(days: number) {
  if (days === 0) return "Today";
  if (days < 14) return `${days}d ago`;
  if (days < 60) return `${Math.round(days / 7)}w ago`;
  return `${Math.round(days / 30)}mo ago`;
}

/** "2026-11-10 16:29:04" (UTC, from the server) or an ISO string, as time since. */
function formatSince(value: string | null) {
  if (!value) return "not yet run";
  const then = new Date(value.includes("T") ? value : `${value.replace(" ", "T")}Z`).getTime();
  if (Number.isNaN(then)) return "time unknown";
  const minutes = Math.max(0, Math.round((Date.now() - then) / 60000));
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes}m ago`;
  if (minutes < 48 * 60) return `${Math.round(minutes / 60)}h ago`;
  return `${Math.round(minutes / 1440)}d ago`;
}

function formatDay(value: string) {
  const day = new Date(`${value.slice(0, 10)}T00:00:00`);
  if (Number.isNaN(day.getTime())) return value;
  return day.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function matchTone(value: number) {
  if (value >= 80) return "high";
  if (value >= 65) return "mid";
  return "low";
}

function MatchRing({ value, size = 44 }: { value: number | null; size?: number }) {
  return (
    <div
      className={`match-ring match-${matchTone(value ?? 0)}`}
      style={{ "--match": `${(value ?? 0) * 3.6}deg`, width: size, height: size } as CSSProperties}
      role="img"
      aria-label={value === null ? "Not scored" : `${value}% match`}
    >
      <span aria-hidden="true">{value ?? "–"}</span>
    </div>
  );
}

function CompanyLogo({ name, size = "" }: { name: string; size?: "" | "small" | "large" }) {
  return (
    <span
      className={`company-logo ${size}`}
      style={{ background: colorOf(name) }}
      aria-hidden="true"
    >
      {initialsOf(name)}
    </span>
  );
}

function useMediaQuery(query: string) {
  const [matches, setMatches] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const list = window.matchMedia(query);
    const update = () => setMatches(list.matches);
    update();
    list.addEventListener("change", update);
    return () => list.removeEventListener("change", update);
  }, [query]);
  return matches;
}

const FOCUSABLE =
  'a[href], button:not([disabled]), select, textarea, input, [tabindex]:not([tabindex="-1"])';

/** Modal behavior for a panel: move focus in, trap Tab, close on Escape, restore focus on close. */
function useModal(
  ref: RefObject<HTMLElement | null>,
  open: boolean,
  onClose: () => void,
  // Safari does not focus a button on click, so the opener is recorded explicitly.
  returnFocus: RefObject<HTMLElement | null>,
) {
  useEffect(() => {
    if (!open) return;
    const node = ref.current;
    if (!node) return;
    const opener = returnFocus.current ?? (document.activeElement as HTMLElement | null);
    const focusables = () => Array.from(node.querySelectorAll<HTMLElement>(FOCUSABLE));
    focusables()[0]?.focus();

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key !== "Tab") return;
      const items = focusables();
      if (items.length === 0) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener("keydown", onKeyDown);
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = previousOverflow;
      opener?.focus();
    };
  }, [ref, open, onClose, returnFocus]);
}

function Badges({ job }: { job: Job }) {
  return (
    <div className="tag-list">
      {job.status && (
        <span className={`badge status status-${job.status}`}>
          {STATUS_LABEL[job.status] ?? job.status}
        </span>
      )}
      {job.closed && <span className="badge closed">Posting closed</span>}
      {job.eligibility && job.eligibility.verdict !== "unclear" && !job.closed && (
        <span
          className={`badge reach reach-${job.eligibility.verdict}`}
          title={job.eligibility.note || undefined}
        >
          {reachLabel(job.eligibility)}
        </span>
      )}
      {!job.closed && isNew(job) && <span className="badge new">New</span>}
      {job.clearance === "active" && (
        <span className="badge clearance">
          <Icon name="shield" size={13} /> Active clearance required
        </span>
      )}
      {job.clearance === "eligible" && (
        <span className="badge">
          <Icon name="shield" size={13} /> Clearance eligible
        </span>
      )}
      {job.engineeringDegree && (
        <span className="badge degree">
          <Icon name="degree" size={13} /> Engineering degree
        </span>
      )}
      {job.travel !== null && job.travel >= 50 && (
        <span className="badge">{job.travel}% travel</span>
      )}
      {job.remote && <span className="badge">Remote</span>}
    </div>
  );
}

function MomentumChart({ values }: { values: number[] }) {
  const width = 300;
  const top = 10;
  const bottom = 110;
  const peak = Math.max(4, Math.ceil(Math.max(...values, 0) / 2) * 2);
  const step = width / Math.max(1, values.length - 1);
  const y = (value: number) => bottom - (value / peak) * (bottom - top);
  const points = values.map((value, i) => `${(i * step).toFixed(1)} ${y(value).toFixed(1)}`);
  const line = `M${points.join(" L")}`;
  const ticks = [peak, peak / 2, 0];
  const last = values[values.length - 1] ?? 0;
  const gradientId = useId();

  return (
    <div className="chart">
      <div className="chart-labels" aria-hidden="true">
        {ticks.map((tick) => (
          <span key={tick}>{tick}</span>
        ))}
      </div>
      <svg
        viewBox={`0 0 ${width} 120`}
        preserveAspectRatio="none"
        role="img"
        aria-label={`Search actions per week, oldest first: ${values.join(", ")}`}
      >
        <defs>
          <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="#2f8f6b" stopOpacity=".23" />
            <stop offset="1" stopColor="#2f8f6b" stopOpacity="0" />
          </linearGradient>
        </defs>
        <path className="gridline" d={ticks.map((tick) => `M0 ${y(tick)}H${width}`).join("")} />
        <path d={`${line} L${width} ${bottom} L0 ${bottom}Z`} fill={`url(#${gradientId})`} />
        <path className="line" d={line} />
        <circle cx={width} cy={y(last)} r="4" />
      </svg>
      <div className="chart-dates" aria-hidden="true">
        <span>{values.length} weeks ago</span>
        <span>{values.length / 2} weeks ago</span>
        <span>This week</span>
      </div>
    </div>
  );
}

export default function App() {
  const [load, setLoad] = useState<"loading" | "ready" | "error">(API ? "loading" : "ready");
  const [data, setData] = useState<Dashboard>(API ? EMPTY : SAMPLE);
  const [view, setView] = useState<View>("Overview");
  const [search, setSearch] = useState("");
  const [minMatch, setMinMatch] = useState(DEFAULT_MATCH);
  const [sort, setSort] = useState<Sort>("Within reach");
  const [focus, setFocus] = useState<Focus[]>([]);
  const [showFilters, setShowFilters] = useState(false);
  const [pageSize, setPageSize] = useState(PAGE_SIZE);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [showMobileNav, setShowMobileNav] = useState(false);
  const [scan, setScan] = useState<ScanState | null>(null);
  const [scanMessage, setScanMessage] = useState("");
  const [notice, setNotice] = useState("");
  const [showDraft, setShowDraft] = useState(false);
  const [copied, setCopied] = useState(false);

  const isMobile = useMediaQuery("(max-width: 940px)");
  const sidebarRef = useRef<HTMLElement>(null);
  const drawerRef = useRef<HTMLElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const draftRef = useRef<HTMLTextAreaElement>(null);
  const scanTimer = useRef<number | undefined>(undefined);
  const drawerOpener = useRef<HTMLElement | null>(null);
  const navOpener = useRef<HTMLElement | null>(null);
  const filterPanelId = useId();
  const drawerTitleId = useId();

  const closeDrawer = useCallback(() => setSelectedId(null), []);
  const closeMobileNav = useCallback(() => setShowMobileNav(false), []);
  useModal(drawerRef, selectedId !== null, closeDrawer, drawerOpener);
  useModal(sidebarRef, isMobile && showMobileNav, closeMobileNav, navOpener);

  const refresh = useCallback(async () => {
    if (!API) return;
    try {
      setData(await request<Dashboard>("/dashboard"));
      setLoad("ready");
    } catch {
      // Keep whatever is already on screen; only a first load has nothing to show.
      setLoad((current) => (current === "ready" ? current : "error"));
    }
  }, []);

  const pollScan = useCallback(() => {
    window.clearTimeout(scanTimer.current);
    scanTimer.current = window.setTimeout(async () => {
      try {
        const state = await request<ScanState>("/scan");
        if (state.running) {
          setScan(state);
          pollScan();
          return;
        }
        setScan(null);
        setScanMessage("Scan complete. Intelligence is current.");
        await refresh();
      } catch {
        // A dropped connection should not end the watch; the scan runs on the server.
        pollScan();
      }
    }, 4000);
  }, [refresh]);

  useEffect(() => {
    if (!API) return;
    void refresh();
    request<ScanState>("/scan")
      .then((state) => {
        if (!state.running) return;
        setScan(state);
        pollScan();
      })
      .catch(() => undefined);
  }, [refresh, pollScan]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        searchRef.current?.focus();
        searchRef.current?.select();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, []);

  useEffect(() => () => window.clearTimeout(scanTimer.current), []);

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(""), 8000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  useEffect(() => setPageSize(PAGE_SIZE), [search, minMatch, focus, sort]);

  const activeJobs = useMemo(() => data.jobs.filter(isActive), [data.jobs]);

  const filteredJobs = useMemo(() => {
    const query = search.toLowerCase().trim();
    const tracked = focus.includes("pipeline");
    const passesFocus = (job: Job) =>
      focus.every((key) => {
        if (key === "saved") return job.saved;
        if (key === "pipeline") return job.status !== "";
        if (key === "new") return isNew(job);
        if (key === "clearance") return job.clearance !== "none";
        if (key === "remote") return job.remote;
        if (key === "reach") return job.eligibility?.verdict !== "out_of_reach";
        return job.salaryMax !== null;
      });
    // Closed, rejected and passed roles only show when looking at what is tracked,
    // and tracked roles show whatever their score.
    const result = data.jobs.filter(
      (job) =>
        (tracked || (isActive(job) && scoreOf(job) >= minMatch)) &&
        passesFocus(job) &&
        (!query ||
          job.title.toLowerCase().includes(query) ||
          job.company.toLowerCase().includes(query) ||
          job.location.toLowerCase().includes(query)),
    );
    return [...result].sort((a, b) => {
      if (sort === "Within reach") return reachRank(a) - reachRank(b) || scoreOf(b) - scoreOf(a);
      if (sort === "Newest") return a.postedDaysAgo - b.postedDaysAgo;
      if (sort === "Salary") return (b.salaryMax ?? -1) - (a.salaryMax ?? -1);
      return scoreOf(b) - scoreOf(a);
    });
  }, [data.jobs, focus, minMatch, search, sort]);

  const { contacts, companies, mission, weeklyActions } = data;
  const newHighMatches = activeJobs.filter((job) => isNew(job) && scoreOf(job) >= 65);
  const topMatches = useMemo(
    () => [...activeJobs].sort((a, b) => scoreOf(b) - scoreOf(a)),
    [activeJobs],
  );
  // An application stays in play after its posting closes.
  const inPlay = data.jobs.filter(
    (job) => stageOf(job) >= 1 && job.status !== "rejected" && job.status !== "passed",
  );
  const interested = activeJobs.filter((job) => job.status === "interested").length;
  const warmContacts = contacts.filter((contact) => contact.warm);
  const stageReached = (stage: number) => data.jobs.filter((job) => stageOf(job) >= stage).length;
  const applications = stageReached(1);
  const screens = stageReached(2);
  const interviews = stageReached(3);
  const recentActions = weeklyActions.slice(-4).reduce((sum, n) => sum + n, 0);
  const earlierActions = weeklyActions.slice(0, -4).reduce((sum, n) => sum + n, 0);
  const momentum =
    earlierActions > 0
      ? Math.round(((recentActions - earlierActions) / earlierActions) * 100)
      : null;
  const missionPercent =
    mission.goal > 0 ? Math.min(100, Math.round((mission.done / mission.goal) * 100)) : 0;
  // A weekly goal of 0 means no goal is set, so only the count is shown.
  const missionCount = mission.goal > 0 ? `${mission.done} of ${mission.goal}` : `${mission.done}`;
  const missionUnit = `${mission.goal > 0 || mission.done !== 1 ? "applications" : "application"} this week`;
  const marketSignal = companies.find((company) => company.signal);
  const selectedJob = data.jobs.find((job) => job.id === selectedId) ?? null;
  const selectedCompany = selectedJob
    ? companies.find((company) => company.name === selectedJob.company)
    : undefined;
  const scanning = scan !== null;
  const today = new Date().toLocaleDateString(undefined, {
    weekday: "long",
    month: "long",
    day: "numeric",
  });
  const isMac = /Mac|iPhone|iPad/.test(navigator.userAgent);

  // Next person to reach out to: someone at a company with a role still open.
  const followUp =
    contacts.find((contact) => activeJobs.some((job) => job.company === contact.company)) ??
    contacts[0] ??
    null;
  const followUpRoles = followUp
    ? topMatches.filter((job) => job.company === followUp.company)
    : [];
  const leaving = data.user.availability.replace(/^Available /, "");
  const draftMessage = followUp
    ? `${followUp.name.split(" ")[0]}, I leave the Marine Corps${leaving ? ` in ${leaving}` : ""}. ${
        followUpRoles[0]
          ? `The ${followUpRoles[0].title} role at ${followUp.company} is close to the work I have been doing`
          : `I am looking closely at ${followUp.company}`
      }, and I would like to hear how the team operates. Do you have 15 minutes this week?`
    : "";

  const goTo = (next: View) => {
    setView(next);
    setShowMobileNav(false);
    window.scrollTo({ top: 0 });
  };

  const patchJob = (id: string, patch: Partial<Job>) =>
    setData((current) => ({
      ...current,
      jobs: current.jobs.map((job) => (job.id === id ? { ...job, ...patch } : job)),
    }));

  /** Show the change at once, send it, and put the old value back if the server refuses it. */
  const saveJob = async (job: Job, field: "status" | "channel" | "saved", patch: Partial<Job>) => {
    patchJob(job.id, patch);
    if (!API) return;
    try {
      await request(`/jobs/${encodeURIComponent(job.id)}/${field}`, {
        method: "POST",
        body: { [field]: patch[field] },
      });
    } catch {
      patchJob(job.id, { [field]: job[field] });
      setNotice("That change was not saved. Check your connection and try again.");
    }
  };
  const toggleSaved = (job: Job) => saveJob(job, "saved", { saved: !job.saved });

  const toggleFocus = (key: Focus) =>
    setFocus((current) =>
      current.includes(key) ? current.filter((item) => item !== key) : [...current, key],
    );

  const resetFilters = () => {
    setFocus([]);
    setSearch("");
    setMinMatch(DEFAULT_MATCH);
  };

  const runScan = async () => {
    if (scanning) return;
    setScanMessage("");
    setScan({ running: true, done: 0, total: 0 });
    if (!API) {
      scanTimer.current = window.setTimeout(() => {
        setScan(null);
        setScanMessage("Scan complete. Intelligence is current.");
        setData((current) => ({ ...current, lastScan: new Date().toISOString() }));
      }, 1600);
      return;
    }
    try {
      setScan(await request<ScanState>("/scan", { method: "POST" }));
      pollScan();
    } catch {
      setScan(null);
      setNotice("The scan did not start. Check your connection and try again.");
    }
  };

  const copyDraft = async () => {
    try {
      await navigator.clipboard.writeText(draftRef.current?.value ?? draftMessage);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  const scanLabel = scanning
    ? scan.total > 0
      ? `Scanning ${scan.done} of ${scan.total}`
      : "Scanning sources"
    : "Run intelligence scan";

  const feed = (limit?: number) => {
    const visible = filteredJobs.slice(0, limit ?? pageSize);
    const hidden = filteredJobs.length - visible.length;
    return (
      <div className="opportunities">
        <div className="section-heading">
          <div>
            <span className="section-kicker">
              {limit
                ? "Your intelligence feed"
                : `${filteredJobs.length} of ${activeJobs.length} roles`}
            </span>
            <h2>{limit ? "Priority opportunities" : "All opportunities"}</h2>
          </div>
          {limit && (
            <button className="text-button" onClick={() => goTo("Jobs")}>
              View all {activeJobs.length} <Icon name="arrow" size={15} />
            </button>
          )}
        </div>

        <div className="filter-row">
          <div className="filter-tabs" role="group" aria-label="Minimum match">
            {MATCH_THRESHOLDS.map((value) => (
              <button
                key={value}
                className={minMatch === value ? "active" : ""}
                aria-pressed={minMatch === value}
                onClick={() => setMinMatch(value)}
              >
                {value === 0 ? (
                  "All"
                ) : (
                  <>
                    {value}%+<span className="filter-tab-suffix"> match</span>
                  </>
                )}
              </button>
            ))}
          </div>
          <div className="filter-actions">
            <button
              className={showFilters || focus.length > 0 ? "active" : ""}
              aria-expanded={showFilters}
              aria-controls={filterPanelId}
              onClick={() => setShowFilters((open) => !open)}
            >
              <Icon name="filter" size={16} /> Filters
              {focus.length > 0 && <b>{focus.length}</b>}
            </button>
            <label>
              <span>Sort</span>
              <select value={sort} onChange={(event) => setSort(event.target.value as Sort)}>
                {SORTS.map((option) => (
                  <option key={option}>{option}</option>
                ))}
              </select>
            </label>
          </div>
        </div>

        {showFilters && (
          <div className="filter-panel" id={filterPanelId} role="group" aria-label="Focus areas">
            <span>Focus areas</span>
            {FOCUS_OPTIONS.map((option) => (
              <button
                key={option.key}
                className={focus.includes(option.key) ? "selected" : ""}
                aria-pressed={focus.includes(option.key)}
                onClick={() => toggleFocus(option.key)}
              >
                {option.label}
              </button>
            ))}
            {focus.length > 0 && (
              <button className="clear" onClick={() => setFocus([])}>
                Clear
              </button>
            )}
          </div>
        )}

        <p className="sr-only" role="status">
          {filteredJobs.length} {filteredJobs.length === 1 ? "role" : "roles"} shown
        </p>

        <div className="job-list">
          {visible.map((job) => (
            <article className="job-card" key={job.id}>
              <CompanyLogo name={job.company} />
              <div className="job-content">
                <div className="job-heading">
                  <div>
                    <span className="company-name">{job.company}</span>
                    <h3>
                      <button
                        className="job-open"
                        onClick={(event) => {
                          drawerOpener.current = event.currentTarget;
                          setSelectedId(job.id);
                        }}
                      >
                        {job.title}
                      </button>
                    </h3>
                  </div>
                  <MatchRing value={job.match} />
                </div>
                <div className="job-meta">
                  <span>
                    <Icon name="location" size={14} /> {job.location || "Location not posted"}
                  </span>
                  <span>
                    <Icon name="clock" size={14} /> {formatAge(job.postedDaysAgo)}
                  </span>
                  <span>{formatSalary(job)}</span>
                </div>
                <p className="job-summary">{job.summary || job.excerpt}</p>
                <div className="job-footer">
                  <Badges job={job} />
                  <button
                    className={`save-button ${job.saved ? "saved" : ""}`}
                    onClick={() => toggleSaved(job)}
                    aria-pressed={job.saved}
                    aria-label={`Save ${job.title} at ${job.company}`}
                  >
                    <Icon name="star" size={18} />
                  </button>
                </div>
              </div>
            </article>
          ))}
          {filteredJobs.length === 0 && (
            <div className="empty-state">
              <Icon name="search" size={22} />
              <h3>No roles found</h3>
              <p>Nothing matches this search, match threshold and focus.</p>
              <button className="text-button" onClick={resetFilters}>
                Reset filters
              </button>
            </div>
          )}
          {hidden > 0 && (
            <button
              className="show-more"
              onClick={() => (limit ? goTo("Jobs") : setPageSize((current) => current + PAGE_SIZE))}
            >
              Show {limit ? hidden : Math.min(PAGE_SIZE, hidden)} more{" "}
              <Icon name="arrow" size={15} />
            </button>
          )}
        </div>
      </div>
    );
  };

  const momentumCard = (
    <section className="momentum-card">
      <div className="section-heading compact">
        <div>
          <span className="section-kicker">Last {weeklyActions.length} weeks</span>
          <h2>Search momentum</h2>
        </div>
        {momentum !== null && (
          <span className={`trend-up ${momentum < 0 ? "down" : ""}`}>
            {momentum >= 0 && <Icon name="trend" size={13} />}
            {momentum > 0 ? "+" : ""}
            {momentum}%
          </span>
        )}
      </div>
      <MomentumChart values={weeklyActions} />
      <div className="chart-stats">
        <div>
          <strong>{applications}</strong>
          <span>Applications</span>
        </div>
        <div>
          <strong>{screens}</strong>
          <span>Screens</span>
        </div>
        <div>
          <strong>{interviews}</strong>
          <span>Interviews</span>
        </div>
      </div>
    </section>
  );

  const channelRows = (["referral", "skillbridge", "cold", ""] as Channel[])
    .map((channel) => {
      const rows = data.jobs.filter((job) => stageOf(job) >= 1 && job.channel === channel);
      return {
        channel,
        applied: rows.length,
        screens: rows.filter((job) => stageOf(job) >= 2).length,
        interviews: rows.filter((job) => stageOf(job) >= 3).length,
      };
    })
    .filter((row) => row.applied > 0);

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">
        Skip to content
      </a>

      <aside
        ref={sidebarRef}
        className={`sidebar ${showMobileNav ? "sidebar-open" : ""}`}
        inert={isMobile && !showMobileNav}
        aria-label="Sidebar"
      >
        <div className="brand">
          <div className="brand-mark">
            <Icon name="compass" size={21} />
          </div>
          <div>
            <strong>AZIMUTH</strong>
            <span>Career intelligence</span>
          </div>
          <button className="mobile-close" onClick={closeMobileNav} aria-label="Close navigation">
            <Icon name="close" />
          </button>
        </div>

        <nav className="main-nav" aria-label="Main navigation">
          <span className="nav-eyebrow">Workspace</span>
          {NAV.map((item) => {
            const count =
              item.label === "Jobs"
                ? activeJobs.length
                : item.label === "Network"
                  ? contacts.length
                  : null;
            return (
              <button
                className={view === item.label ? "active" : ""}
                aria-current={view === item.label ? "page" : undefined}
                key={item.label}
                onClick={() => goTo(item.label)}
              >
                <Icon name={item.icon} />
                <span>{item.label}</span>
                {count !== null && load === "ready" && <b>{count}</b>}
              </button>
            );
          })}
        </nav>

        {API && (
          <nav className="main-nav tools" aria-label="Tools">
            <span className="nav-eyebrow">Tools</span>
            {TOOL_LINKS.map((link) => (
              <a key={link.href} href={link.href}>
                <Icon name={link.icon} size={18} />
                <span>{link.label}</span>
              </a>
            ))}
          </nav>
        )}

        <div className="mission-card">
          <div className="mission-heading">
            <span>
              <Icon name="target" size={16} /> Weekly mission
            </span>
            {mission.goal > 0 && <b>{missionPercent}%</b>}
          </div>
          {mission.goal > 0 && (
            <div className="mission-bar">
              <i style={{ width: `${missionPercent}%` }} />
            </div>
          )}
          <p>
            <strong>{missionCount}</strong> {missionUnit}
          </p>
          <button onClick={() => goTo("Analytics")}>
            View progress <Icon name="arrow" size={14} />
          </button>
        </div>

        <div className="sidebar-bottom">
          {!API && <span className="classic-link">Showing sample data</span>}
          <div className="profile">
            <div className="avatar" aria-hidden="true">
              {initialsOf(data.user.name || "Azimuth")}
            </div>
            <div>
              <strong>{data.user.name || "Azimuth"}</strong>
              <span>{data.user.availability}</span>
            </div>
          </div>
        </div>
      </aside>

      {showMobileNav && <div className="nav-scrim" onClick={closeMobileNav} aria-hidden="true" />}

      <main id="main-content">
        <header className="topbar">
          <div className="mobile-brand">
            <button
              onClick={(event) => {
                navOpener.current = event.currentTarget;
                setShowMobileNav(true);
              }}
              aria-label="Open navigation"
              aria-expanded={showMobileNav}
            >
              <Icon name="menu" size={22} />
            </button>
          </div>
          <div className="global-search" role="search">
            <Icon name="search" />
            <input
              ref={searchRef}
              type="search"
              value={search}
              onChange={(event) => {
                setSearch(event.target.value);
                if (view !== "Overview" && view !== "Jobs") setView("Jobs");
              }}
              placeholder="Search roles, companies, locations"
              aria-label="Search roles, companies and locations"
            />
            <kbd>{isMac ? <Icon name="command" size={13} /> : "Ctrl"} K</kbd>
          </div>
          <div className="top-actions">
            <button
              className={`scrape-button ${scanning ? "running" : ""}`}
              onClick={runScan}
              aria-disabled={scanning}
            >
              <Icon name={scanning ? "activity" : "radar"} />
              <span>{scanLabel}</span>
            </button>
          </div>
          <p className="sr-only" role="status">
            {scanning ? "Scanning sources" : scanMessage}
          </p>
        </header>

        <div className="content">
          {load === "loading" && (
            <div className="load-state" role="status">
              <div className="pulse scanning">
                <i />
              </div>
              <p>Loading your dashboard</p>
            </div>
          )}

          {load === "error" && (
            <div className="empty-state" role="alert">
              <Icon name="radar" size={22} />
              <h3>Your data did not load</h3>
              <p>The server did not respond. This is usually the connection.</p>
              <button className="text-button" onClick={() => void refresh()}>
                Try again
              </button>
            </div>
          )}

          {load === "ready" && view === "Overview" && (
            <>
              <section className="welcome">
                <div>
                  <div className="eyebrow">
                    <span /> {today}
                    {!API && " · Sample data"}
                  </div>
                  <h1>
                    Your next move, <em>in focus.</em>
                  </h1>
                  <p>
                    {newHighMatches.length} new high-fit{" "}
                    {newHighMatches.length === 1 ? "role" : "roles"} and {activeJobs.length} open
                    across {companies.length} target companies.
                  </p>
                </div>
                <div className="scan-status">
                  <div className={`pulse ${scanning ? "scanning" : ""}`}>
                    <i />
                  </div>
                  <div>
                    <span>{scanning ? scanLabel : "Intelligence current"}</span>
                    <small>
                      {data.sources} sources · synced {formatSince(data.lastScan)}
                    </small>
                  </div>
                </div>
              </section>

              <section className="metrics-grid" aria-label="Summary">
                <article className="metric-card featured">
                  <div className="metric-top">
                    <span className="metric-icon">
                      <Icon name="briefcase" />
                    </span>
                    <span className="metric-meta">{newHighMatches.length} new</span>
                  </div>
                  <strong>{activeJobs.length}</strong>
                  <h3>Active opportunities</h3>
                  <p>Across {companies.length} target companies</p>
                  <div className="mini-bars" aria-hidden="true">
                    {weeklyActions.map((value, i) => (
                      <i
                        key={i}
                        style={{ height: `${(value / Math.max(1, ...weeklyActions)) * 100}%` }}
                      />
                    ))}
                  </div>
                </article>
                <article className="metric-card">
                  <div className="metric-top">
                    <span className="metric-icon amber">
                      <Icon name="sparkles" />
                    </span>
                    <span className="metric-meta">80%+ match</span>
                  </div>
                  <strong>{activeJobs.filter((job) => scoreOf(job) >= 80).length}</strong>
                  <h3>Top matches</h3>
                  <p>
                    {topMatches[0]?.match != null
                      ? `Best fit is ${topMatches[0].match}%`
                      : "No scored roles yet"}
                  </p>
                  <div className="match-stack" aria-hidden="true">
                    {topMatches.slice(0, 3).map((job) => (
                      <span key={job.id}>{job.match ?? "–"}</span>
                    ))}
                    {activeJobs.length > 3 && <b>+{activeJobs.length - 3}</b>}
                  </div>
                </article>
                <article className="metric-card">
                  <div className="metric-top">
                    <span className="metric-icon violet">
                      <Icon name="people" />
                    </span>
                    <span className="metric-meta">{warmContacts.length} in touch</span>
                  </div>
                  <strong>{contacts.length}</strong>
                  <h3>Network leads</h3>
                  <p>Contacts at target companies</p>
                  <div className="people-stack" aria-hidden="true">
                    {contacts.slice(0, 3).map((contact) => (
                      <span key={contact.id}>{initialsOf(contact.name)}</span>
                    ))}
                    {contacts.length > 3 && <b>+{contacts.length - 3}</b>}
                  </div>
                </article>
                <article className="metric-card pipeline">
                  <div className="metric-top">
                    <span className="metric-icon blue">
                      <Icon name="activity" />
                    </span>
                    <span className="metric-meta">
                      {screens} {screens === 1 ? "screen" : "screens"}
                    </span>
                  </div>
                  <strong>{inPlay.length}</strong>
                  <h3>In your pipeline</h3>
                  <p>{interested} more marked interested</p>
                  <div className="pipeline-steps" aria-hidden="true">
                    {[1, 2, 3, 4].map((stage) => (
                      <i key={stage} className={stageReached(stage) > 0 ? "" : "empty"} />
                    ))}
                  </div>
                </article>
              </section>

              <section className="main-grid">
                {feed(4)}

                <aside className="right-column" aria-label="Next actions and signals">
                  {followUp ? (
                    <section className="follow-up-card">
                      <div className="section-heading compact">
                        <div>
                          <span className="section-kicker">Next action</span>
                          <h2>Reach out</h2>
                        </div>
                        <span className="due-label">
                          {followUp.lastContacted
                            ? `Last contact ${formatDay(followUp.lastContacted)}`
                            : "Not contacted yet"}
                        </span>
                      </div>
                      <div className="contact">
                        <div className="contact-avatar" aria-hidden="true">
                          {initialsOf(followUp.name)}
                          {followUp.warm && <span />}
                        </div>
                        <div>
                          <strong>{followUp.name}</strong>
                          <span>{followUp.company}</span>
                        </div>
                      </div>
                      <div className="context-note">
                        <Icon name="sparkles" size={17} />
                        <p>
                          {followUp.notes ? `${followUp.notes} ` : ""}
                          {followUpRoles.length > 0
                            ? `${followUpRoles.length} open ${followUpRoles.length === 1 ? "role" : "roles"} there, best match ${scoreOf(followUpRoles[0])}%.`
                            : "No open roles there right now."}
                        </p>
                      </div>
                      {showDraft && (
                        <div className="draft-panel">
                          <label htmlFor="outreach-draft">Draft message</label>
                          <textarea
                            id="outreach-draft"
                            ref={draftRef}
                            key={followUp.id}
                            rows={6}
                            defaultValue={draftMessage}
                          />
                          <button className="text-button" onClick={copyDraft}>
                            <Icon name={copied ? "check" : "copy"} size={15} />
                            {copied ? "Copied" : "Copy message"}
                          </button>
                        </div>
                      )}
                      <button
                        className="primary-action"
                        aria-expanded={showDraft}
                        onClick={() => {
                          setShowDraft((open) => !open);
                          setCopied(false);
                        }}
                      >
                        {showDraft ? "Hide draft" : "Draft outreach"}
                        {!showDraft && <Icon name="arrow" size={16} />}
                      </button>
                    </section>
                  ) : (
                    <section className="follow-up-card">
                      <div className="section-heading compact">
                        <div>
                          <span className="section-kicker">Next action</span>
                          <h2>Add a contact</h2>
                        </div>
                      </div>
                      <p className="muted-note first">
                        No contacts are logged yet. Add the people you know at target companies and
                        the next one to reach out to shows up here.
                      </p>
                      <a className="primary-action" href={CONTACTS_URL}>
                        Add a contact <Icon name="arrow" size={16} />
                      </a>
                    </section>
                  )}

                  {momentumCard}

                  {marketSignal && (
                    <section className="signal-card">
                      <div className="signal-icon">
                        <Icon name="radar" />
                      </div>
                      <div>
                        <span>Market signal · {marketSignal.name}</span>
                        <p>{marketSignal.signal}</p>
                      </div>
                      <button
                        onClick={() => goTo("Companies")}
                        aria-label="View company intelligence"
                      >
                        <Icon name="arrow" size={16} />
                      </button>
                    </section>
                  )}
                </aside>
              </section>
            </>
          )}

          {load === "ready" && view === "Jobs" && feed()}

          {load === "ready" && view === "Network" && (
            <section>
              <div className="section-heading">
                <div>
                  <span className="section-kicker">
                    {warmContacts.length} in touch of {contacts.length}
                  </span>
                  <h1 className="view-title">Network</h1>
                </div>
                {API && (
                  <a className="text-button" href={CONTACTS_URL}>
                    Manage contacts <Icon name="arrow" size={15} />
                  </a>
                )}
              </div>
              {contacts.length === 0 && (
                <div className="empty-state">
                  <Icon name="people" size={22} />
                  <h3>No contacts logged</h3>
                  <p>Add the people you know at target companies to track outreach here.</p>
                  <a className="text-button" href={CONTACTS_URL}>
                    Add a contact
                  </a>
                </div>
              )}
              <div className="contact-grid">
                {contacts.map((contact) => {
                  const openRoles = activeJobs.filter(
                    (job) => job.company === contact.company,
                  ).length;
                  return (
                    <article className="contact-card" key={contact.id}>
                      <div className="contact">
                        <div className="contact-avatar" aria-hidden="true">
                          {initialsOf(contact.name)}
                          {contact.warm && <span />}
                        </div>
                        <div>
                          <strong>{contact.name}</strong>
                          <span>{contact.company || "Company not set"}</span>
                        </div>
                        <span className={`badge ${contact.warm ? "new" : ""}`}>
                          {contact.warm ? "In touch" : "Not contacted"}
                        </span>
                      </div>
                      {contact.notes && <p className="contact-relationship">{contact.notes}</p>}
                      <dl className="contact-facts">
                        <div>
                          <dt>Last contact</dt>
                          <dd>
                            {contact.lastContacted ? formatDay(contact.lastContacted) : "Never"}
                          </dd>
                        </div>
                        <div>
                          <dt>Open roles there</dt>
                          <dd>{openRoles}</dd>
                        </div>
                      </dl>
                      {(contact.email || contact.linkedin) && (
                        <div className="contact-links">
                          {contact.email && (
                            <a className="text-button" href={`mailto:${contact.email}`}>
                              Email
                            </a>
                          )}
                          {contact.linkedin && (
                            <a
                              className="text-button"
                              href={contact.linkedin}
                              target="_blank"
                              rel="noreferrer"
                            >
                              LinkedIn <Icon name="external" size={14} />
                            </a>
                          )}
                        </div>
                      )}
                    </article>
                  );
                })}
              </div>
            </section>
          )}

          {load === "ready" && view === "Companies" && (
            <section>
              <div className="section-heading">
                <div>
                  <span className="section-kicker">
                    {companies.length} target companies with open roles
                  </span>
                  <h1 className="view-title">Company intelligence</h1>
                </div>
              </div>
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th scope="col">Company</th>
                      <th scope="col">Health</th>
                      <th scope="col" className="num">
                        Open roles
                      </th>
                      <th scope="col" className="num">
                        Best match
                      </th>
                      <th scope="col" className="num">
                        Contacts
                      </th>
                      <th scope="col">Signal</th>
                    </tr>
                  </thead>
                  <tbody>
                    {companies.map((company) => (
                      <tr key={company.name}>
                        <th scope="row">
                          <span className="company-cell">
                            <CompanyLogo name={company.name} size="small" />
                            {company.name}
                          </span>
                        </th>
                        <td>
                          {company.health ? (
                            <span className={`health health-${company.health.toLowerCase()}`}>
                              {company.health}
                            </span>
                          ) : (
                            <span className="not-rated">Not rated</span>
                          )}
                        </td>
                        <td className="num">{company.roles}</td>
                        <td className="num">{company.best}%</td>
                        <td className="num">{company.contacts}</td>
                        <td>{company.signal}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {load === "ready" && view === "Analytics" && (
            <section>
              <div className="section-heading">
                <div>
                  <span className="section-kicker">
                    {missionCount} {missionUnit}
                  </span>
                  <h1 className="view-title">Analytics</h1>
                </div>
              </div>
              <div className="analytics-grid">
                <section className="momentum-card">
                  <div className="section-heading compact">
                    <div>
                      <span className="section-kicker">By channel</span>
                      <h2>Conversion funnel</h2>
                    </div>
                  </div>
                  {channelRows.length > 0 ? (
                    <div className="table-wrap flush">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th scope="col">Channel</th>
                            <th scope="col" className="num">
                              Applied
                            </th>
                            <th scope="col" className="num">
                              Screens
                            </th>
                            <th scope="col" className="num">
                              Interviews
                            </th>
                          </tr>
                        </thead>
                        <tbody>
                          {channelRows.map((row) => (
                            <tr key={row.channel || "unset"}>
                              <th scope="row">{CHANNEL_LABEL[row.channel]}</th>
                              <td className="num">{row.applied}</td>
                              <td className="num">{row.screens}</td>
                              <td className="num">{row.interviews}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <p className="muted-note">No applications logged yet.</p>
                  )}
                  <p className="muted-note">
                    {applications} of 15 applications logged. Match scores can be judged against
                    outcomes after 15 applications and 3 screens.
                  </p>
                </section>
                {momentumCard}
              </div>
            </section>
          )}
        </div>
      </main>

      {selectedJob && (
        <>
          <div className="drawer-scrim" onClick={closeDrawer} aria-hidden="true" />
          <aside
            ref={drawerRef}
            className="job-drawer"
            role="dialog"
            aria-modal="true"
            aria-labelledby={drawerTitleId}
          >
            <button className="drawer-close" onClick={closeDrawer} aria-label="Close job detail">
              <Icon name="close" />
            </button>
            <div className="drawer-company">
              <CompanyLogo name={selectedJob.company} size="large" />
              <span>{selectedJob.company}</span>
            </div>
            <div className="drawer-title">
              <h2 id={drawerTitleId}>{selectedJob.title}</h2>
              <MatchRing value={selectedJob.match} size={56} />
            </div>
            <div className="job-meta drawer-meta">
              <span>
                <Icon name="location" size={15} /> {selectedJob.location || "Location not posted"}
              </span>
              <span>
                <Icon name="clock" size={15} /> First seen {formatAge(selectedJob.postedDaysAgo)}
              </span>
            </div>
            <Badges job={selectedJob} />
            <div className="drawer-salary">
              {formatSalary(selectedJob)}
              <span>
                {selectedJob.salaryMax === null ? "No range in the posting" : "Posted base salary"}
              </span>
            </div>

            <div className="drawer-fields">
              <label>
                <span>Pipeline status</span>
                <select
                  value={selectedJob.status}
                  onChange={(event) =>
                    saveJob(selectedJob, "status", { status: event.target.value as Status })
                  }
                >
                  {(Object.keys(STATUS_LABEL) as Status[]).map((status) => (
                    <option key={status} value={status}>
                      {STATUS_LABEL[status]}
                    </option>
                  ))}
                </select>
              </label>
              {stageOf(selectedJob) >= 1 && (
                <label>
                  <span>How you applied</span>
                  <select
                    value={selectedJob.channel}
                    onChange={(event) =>
                      saveJob(selectedJob, "channel", { channel: event.target.value as Channel })
                    }
                  >
                    {(Object.keys(CHANNEL_LABEL) as Channel[]).map((channel) => (
                      <option key={channel} value={channel}>
                        {CHANNEL_LABEL[channel]}
                      </option>
                    ))}
                  </select>
                </label>
              )}
            </div>

            {selectedJob.summary && (
              <div className="drawer-section">
                <span className="section-kicker">Why you match</span>
                <p>{selectedJob.summary}</p>
              </div>
            )}
            {selectedJob.eligibility && (
              <div className="drawer-section">
                <span className="section-kicker">What they require</span>
                {selectedJob.eligibility.note && (
                  <p className={`reach-note reach-${selectedJob.eligibility.verdict}`}>
                    {selectedJob.eligibility.note}
                  </p>
                )}
                {selectedJob.eligibility.requirements.length > 0 && (
                  <ul className="requirement-list">
                    {selectedJob.eligibility.requirements.map((item) => {
                      const gap = selectedJob.eligibility!.gaps.some(
                        (g) => g.toLowerCase() === item.toLowerCase(),
                      );
                      return (
                        <li key={item} className={gap ? "gap" : ""}>
                          {item}
                          {gap && <span className="sr-only"> (you do not meet this)</span>}
                        </li>
                      );
                    })}
                  </ul>
                )}
                {(selectedJob.eligibility.softGaps ?? []).length > 0 && (
                  <p className="muted-note">
                    Fixable: {(selectedJob.eligibility.softGaps ?? []).join("; ")}.
                  </p>
                )}
                {selectedJob.eligibility.requiredYears !== null &&
                  selectedJob.eligibility.candidateYears !== null && (
                    <p className="muted-note">
                      Asks for {selectedJob.eligibility.requiredYears} years; your record counts
                      about {selectedJob.eligibility.candidateYears}.
                    </p>
                  )}
              </div>
            )}
            {selectedJob.excerpt && (
              <div className="drawer-section">
                <span className="section-kicker">From the posting</span>
                <p>{selectedJob.excerpt}</p>
              </div>
            )}
            <div className="fit-grid">
              <div>
                <Icon name="building" />
                <span>Company health</span>
                <strong>{selectedCompany?.health || "Not rated"}</strong>
              </div>
              <div>
                <Icon name="people" />
                <span>Contacts there</span>
                <strong>
                  {contacts.filter((contact) => contact.company === selectedJob.company).length}
                </strong>
              </div>
              <div>
                <Icon name="shield" />
                <span>Clearance</span>
                <strong>
                  {selectedJob.clearance === "active"
                    ? "Active required"
                    : selectedJob.clearance === "eligible"
                      ? "Eligibility required"
                      : "Not stated"}
                </strong>
              </div>
              <div>
                <Icon name="travel" />
                <span>Travel</span>
                <strong>
                  {selectedJob.travel === null ? "Not stated" : `Up to ${selectedJob.travel}%`}
                </strong>
              </div>
            </div>
            <div className="drawer-actions">
              {selectedJob.url && (
                <a
                  className="primary-action"
                  href={selectedJob.url}
                  target="_blank"
                  rel="noreferrer"
                >
                  {selectedJob.closed ? "View closed posting" : "View full role"}{" "}
                  <Icon name="external" size={16} />
                </a>
              )}
              <button
                className={`drawer-save ${selectedJob.saved ? "saved" : ""}`}
                aria-pressed={selectedJob.saved}
                onClick={() => toggleSaved(selectedJob)}
              >
                <Icon name="star" /> {selectedJob.saved ? "Saved" : "Save"}
              </button>
            </div>
          </aside>
        </>
      )}

      <div className="toast-region" role="status">
        {notice && (
          <div className="toast">
            <span>{notice}</span>
            <button onClick={() => setNotice("")} aria-label="Dismiss message">
              <Icon name="close" size={15} />
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
