"""Resume <-> job-description match analysis via the Claude API.

The API key is read from the ANTHROPIC_API_KEY environment variable (set as a
Fly.io secret). If it is absent, analysis is skipped silently — the rest of the
app keeps working.
"""
import io
import os
import re

from pydantic import BaseModel

from .database import get_setting

# Opus 4.8 — newest top-tier model, stronger reasoning/consistency than 4.7 at
# the same price. Adaptive thinking gives dynamic reasoning depth; effort=xhigh
# (below) raises the ceiling so match grades and strategic analyses reason hard.
MODEL = "claude-opus-4-8"

# Adaptive thinking — let Claude decide how much to reason. Used in every call.
_THINKING = {"type": "adaptive"}

# Effort tiering on Opus 4.8 (effort goes in output_config; on parse() calls the
# SDK merges it with the schema format):
#   _EFFORT       = xhigh  — deepest reasoning for the on-demand strategic tools
#                            (pitch, prep, moat, intel, develop, negotiate, STAR).
#   _EFFORT_BULK  = medium — the per-job match scorer runs on every job, so it
#                            uses a lighter tier; a first-pass score doesn't need
#                            max reasoning and this keeps bulk cost ~2-3x lower.
_EFFORT = {"effort": "xhigh"}
_EFFORT_BULK = {"effort": "medium"}

_MAX_RESUME_CHARS = 20000
_MAX_LINKEDIN_CHARS = 20000
_MAX_DESC_CHARS = 6000

# ── Configurable candidate persona ──────────────────────────────────────────
# The persona is data, not hardcode, so the same codebase can serve a different
# user via a second deployment (set candidate_background / target_field in
# Settings). Defaults preserve this instance's original behavior exactly.
_DEFAULT_BACKGROUND = ("a mid-career professional moving into the technology industry "
                       "(set your own background under Settings > Candidate Persona)")
_DEFAULT_TARGET = "product and program management"


def _bg() -> str:
    return (get_setting("candidate_background", "") or "").strip() or _DEFAULT_BACKGROUND


def _tf() -> str:
    return (get_setting("target_field", "") or "").strip() or _DEFAULT_TARGET


def _profile_prefix() -> str:
    """Header prepended to the profile text in every profile-using prompt, so the
    AI tailors to the configured persona regardless of domain."""
    return (f"CANDIDATE BACKGROUND: {_bg()}, targeting roles in {_tf()}.\n\n"
            "CANDIDATE PROFILE:\n\n")


_SYSTEM_INSTRUCTIONS = """You are a candid job-fit analyst. You are given a \
candidate's professional profile (which may include a resume and/or LinkedIn \
profile) and a single job posting. Score how well the candidate fits the role, \
write a short, honest assessment, AND assess the role's growth-potential signal.

When both a resume and a LinkedIn profile are provided, treat them as \
complementary views of the same candidate — the resume is curated, the \
LinkedIn profile usually has more breadth (full skills list, certifications, \
extended role descriptions). Combine the two when forming your judgment.

═══ MATCH SCORE (0-100) ═══
- 80-100: Strong fit — the candidate clearly meets the core requirements.
- 60-79:  Good fit — meets most requirements, with some gaps.
- 40-59:  Partial fit — meaningful gaps in required experience or skills.
- 0-39:   Weak fit — missing core requirements.

Judge against the role's actual requirements: skills, years of experience, \
domain, and seniority. Be realistic and specific — do not inflate scores. If \
the job description is missing or sparse, score conservatively from the title \
alone and say so in the summary.

═══ SUMMARY ═══
At most 2 sentences and under 280 characters: one sentence on the candidate's \
strongest relevant qualification for THIS role, one on the most important gap \
or risk. Address the candidate directly as "you".

═══ GROWTH SCORE (0-100) ═══
Separately assess whether this role is part of a NEW TEAM or HIGH-GROWTH \
opportunity. This is independent of fit — a great-fit role can be either \
established execution work or a 0-to-1 founding role; we want to surface the \
founding/scaling ones.

Score growth_score:
- 80-100: Clear founding/inaugural role with charter to define a function. \
"Build from scratch", "first hire", reports to C-level, 0-to-1 product/team.
- 60-79: Significant new-team work — scaling team rapidly, new product line, \
new business unit, shaping strategy from early stages.
- 40-59: Some growth signals but largely established team and defined scope.
- 0-39: Established team, well-defined role, execution within mature structure.

Extract growth_signals as short tags (from this exact list, multiple allowed):
- "founding-role" — "first [role] hire", "inaugural", "founding", "newly created role"
- "greenfield" — "build from scratch", "0 to 1", "lay the foundation", "from the ground up"
- "direct-to-leader" — reports to CEO, CTO, COO, founder, or VP
- "scaling-team" — "growing rapidly", "doubling team", "scaling from X to Y"
- "new-product" — "new product line", "new business unit", "launching"
- "strategy-shaping" — "define the strategy", "shape the roadmap", "build the playbook"

A growth_score of 0 with empty growth_signals is correct for typical execution \
roles. Do NOT invent signals not actually present in the JD."""


class JobMatch(BaseModel):
    """Structured output schema for a single job analysis."""
    score: int                            # 0-100 overall fit
    summary: str                          # <= 2 sentences: strength + gap
    growth_score: int = 0                 # 0-100 growth/founding-role potential
    growth_signals: list[str] = []        # tags: founding-role, greenfield, etc.


_client = None


def _read_api_key() -> str:
    """Read the Anthropic API key from the environment.

    Tolerates case variations in the env-var name (e.g. a Fly secret named
    'Anthropic_API_Key') — env-var names are case-sensitive on Linux, but the
    canonical name is ANTHROPIC_API_KEY.
    """
    direct = os.environ.get("ANTHROPIC_API_KEY", "")
    if direct.strip():
        return direct.strip()
    for name, value in os.environ.items():
        if name.upper() == "ANTHROPIC_API_KEY" and value.strip():
            return value.strip()
    return ""


def ai_configured() -> bool:
    """True if an Anthropic API key is available."""
    return bool(_read_api_key())


def _client_or_none():
    """Return a cached Anthropic client, or None if no API key is set."""
    global _client
    if _client is not None:
        return _client
    api_key = _read_api_key()
    if not api_key:
        return None
    try:
        import anthropic
        _client = anthropic.Anthropic(api_key=api_key)
    except Exception as exc:
        print(f"  AI: could not initialise Anthropic client: {exc}")
        return None
    return _client


def extract_pdf_text(pdf_bytes: bytes) -> str:
    """Extract plain text from a PDF file's raw bytes."""
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(pdf_bytes))
    parts = []
    for page in reader.pages:
        text = page.extract_text() or ""
        if text.strip():
            parts.append(text.strip())
    return "\n\n".join(parts).strip()


def analyze_job(resume_text: str, linkedin_text: str,
                title: str, location: str, description: str):
    """Analyze one job against the candidate profile (resume + LinkedIn).

    Either resume_text or linkedin_text may be empty; at least one must be
    non-empty (the caller is responsible for skipping otherwise). Returns
    (score, summary, growth_score, growth_signals) where:
      - score: int 0-100 (overall match)
      - summary: str (<=2 sentences)
      - growth_score: int 0-100 (founding/new-team signal strength)
      - growth_signals: list[str] (whitelisted tags)
    Raises on API errors so the caller can decide whether to keep going or
    abort the batch.
    """
    client = _client_or_none()
    if client is None:
        raise RuntimeError("No ANTHROPIC_API_KEY configured")

    resume = (resume_text or "").strip()[:_MAX_RESUME_CHARS]
    linkedin = (linkedin_text or "").strip()[:_MAX_LINKEDIN_CHARS]
    profile_parts = []
    if resume:
        profile_parts.append("=== RESUME ===\n" + resume)
    if linkedin:
        profile_parts.append("=== LINKEDIN PROFILE ===\n" + linkedin)
    if not profile_parts:
        raise RuntimeError("No candidate profile (resume or LinkedIn) provided")
    profile_text = _profile_prefix() + "\n\n".join(profile_parts)

    desc = (description or "").strip()[:_MAX_DESC_CHARS] or "(no description available)"
    job_text = (
        f"JOB TITLE: {title}\n"
        f"LOCATION: {location or 'not specified'}\n\n"
        f"JOB DESCRIPTION:\n{desc}"
    )

    response = client.messages.parse(
        model=MODEL,
        thinking=_THINKING,
        output_config=_EFFORT_BULK,
        max_tokens=5000,
        system=[
            {"type": "text", "text": _SYSTEM_INSTRUCTIONS},
            # Profile is the stable prefix shared across every job in a scrape —
            # mark it cacheable. With resume + LinkedIn combined the prefix is
            # often large enough to actually clear Haiku's 4096-token minimum
            # and benefit from the ~90% read discount.
            {
                "type": "text",
                "text": profile_text,
                "cache_control": {"type": "ephemeral"},
            },
        ],
        messages=[{"role": "user", "content": job_text}],
        output_format=JobMatch,
    )

    match = response.parsed_output
    if match is None:
        raise RuntimeError("AI returned no structured output")
    score = max(0, min(100, int(match.score)))
    summary = (match.summary or "").strip()[:400]
    growth_score = max(0, min(100, int(match.growth_score or 0)))
    # Whitelist signal tags so we never store junk
    valid_signals = {
        "founding-role", "greenfield", "direct-to-leader",
        "scaling-team", "new-product", "strategy-shaping",
    }
    growth_signals = [s for s in (match.growth_signals or []) if s in valid_signals]
    return score, summary, growth_score, growth_signals


_ELIGIBILITY_SYSTEM = """You check whether a candidate clears a job posting's \
STATED MINIMUMS. You are not judging fit or interest; a separate step does that. \
Read the posting literally.

Return:
- required_years: the minimum years of experience the posting REQUIRES (the \
"typically requires N or more years" / "minimum N years" line). Use the overall \
minimum, not a sub-requirement. Spelled-out numbers count ("eleven" = 11). \
null if no minimum is stated.
- candidate_years: how many years of the experience that minimum counts, credited \
from the candidate profile. Military officer service counts as professional \
experience. Count only years that match what the posting is measuring (for \
"program administration" or "project management", count leadership, planning \
and operations years; for "software engineering", count only engineering years). \
null if required_years is null.
- requirements: up to 6 short items (under 70 characters each) listing what the \
posting REQUIRES: years, degree, clearance, licenses, certifications, specific \
prior experience. Skip anything marked preferred, desired, a plus, or nice to have.
- hard_gaps: REQUIRED items, other than the overall years minimum, that are \
walls: things the candidate does not have and cannot get within about three \
months. Only these count: a residency or work-location rule the candidate does \
not meet; a clearance type or polygraph that must already be active and that the \
candidate lacks; prior experience at a named company, on a named system or \
program, or in a named operational role the candidate never held (for example \
"fighter pilot", "prior GA aircrew"); a stated number of years in a specific \
domain the candidate has never worked in; a degree in a named field with no \
"or related" and no "equivalent experience" substitution, when the candidate's \
degree is clearly outside it.
- soft_gaps: REQUIRED items the candidate does not meet today but that are \
fixable or arguable: a certificate or license earned by an exam or course within \
about three months (FAA Part 107, PMP when the candidate has the experience \
hours, a converted military rating); a degree "in X or a related field" or \
"technical degree" when the candidate's degree is adjacent; domain or tool \
experience the candidate has partially or could argue from related work.
An "ability to obtain" clearance is never a gap. A degree with "may substitute \
equivalent experience" is never a gap. Preferred items are never gaps. When \
unsure whether something is a wall, put it in soft_gaps.
- note: one sentence under 160 characters, addressed to the candidate as "you", \
naming the single biggest thing between them and this role, or "You meet the \
stated minimums." when nothing is.
"""


class EligibilityCheck(BaseModel):
    """Structured output: the posting's stated minimums against the candidate."""
    required_years: int | None = None
    candidate_years: int | None = None
    requirements: list[str] = []
    hard_gaps: list[str] = []
    soft_gaps: list[str] = []
    note: str = ""


# Years short of a stated minimum that still counts as a stretch: postings that
# allow "equivalent experience" often bend by a few years for the right record.
STRETCH_YEARS = 3


def eligibility_verdict(required_years, candidate_years, hard_gaps, requirements_found=True,
                        soft_gaps=()):
    """'meets', 'stretch', 'out_of_reach' or 'unclear', computed in code so
    every posting is held to the same rule whatever the model's mood. Walls
    (hard gaps) put a role out of reach; fixable gaps make it a stretch."""
    if not requirements_found and not required_years and not hard_gaps and not soft_gaps:
        return "unclear"
    if hard_gaps:
        return "out_of_reach"
    if soft_gaps:
        years = eligibility_verdict(required_years, candidate_years, [], True)
        return "out_of_reach" if years == "out_of_reach" else "stretch"
    if required_years and candidate_years is not None:
        short = required_years - candidate_years
        if short <= 0:
            return "meets"
        return "stretch" if short <= STRETCH_YEARS else "out_of_reach"
    return "meets"


_REQ_HEADING = re.compile(
    r"(job qualifications|basic qualifications|minimum qualifications|required qualifications|"
    r"qualifications|requirements|what you['\u2019]ll need|what we['\u2019]re looking for|"
    r"you (?:will )?have|must have|who you are)", re.I)
_ELIG_DESC_CHARS = 9000


def requirements_text(description, limit=_ELIG_DESC_CHARS):
    """The part of a posting that states its minimums. Short postings go in
    whole; long ones keep their opening for context plus everything from the
    first qualifications heading on."""
    text = (description or "").strip()
    if len(text) <= limit:
        return text
    head = 1500
    match = _REQ_HEADING.search(text, head)
    if not match:
        return text[:limit]
    start = max(head, match.start() - 200)
    return text[:head] + "\n[...]\n" + text[start:start + limit - head]


def assess_eligibility(resume_text: str, linkedin_text: str,
                       title: str, location: str, description: str) -> dict:
    """Check one posting's stated minimums against the candidate profile.
    Returns {verdict, required_years, candidate_years, requirements, gaps, note}."""
    client = _client_or_none()
    if client is None:
        raise RuntimeError("No ANTHROPIC_API_KEY configured")
    parts = []
    if (resume_text or "").strip():
        parts.append("=== RESUME ===\n" + resume_text.strip()[:_MAX_RESUME_CHARS])
    if (linkedin_text or "").strip():
        parts.append("=== LINKEDIN PROFILE ===\n" + linkedin_text.strip()[:_MAX_LINKEDIN_CHARS])
    if not parts:
        raise RuntimeError("No candidate profile (resume or LinkedIn) provided")
    desc = requirements_text(description) or "(no description available)"
    response = client.messages.parse(
        model=MODEL,
        thinking=_THINKING,
        output_config={"effort": "low"},
        max_tokens=3000,
        system=[
            {"type": "text", "text": _ELIGIBILITY_SYSTEM},
            {"type": "text", "text": _profile_prefix() + "\n\n".join(parts),
             "cache_control": {"type": "ephemeral"}},
        ],
        messages=[{"role": "user", "content":
                   f"JOB TITLE: {title}\nLOCATION: {location or 'not specified'}\n\nJOB DESCRIPTION:\n{desc}"}],
        output_format=EligibilityCheck,
    )
    check = response.parsed_output
    if check is None:
        raise RuntimeError("AI returned no structured output")
    req = check.required_years if check.required_years and 0 < check.required_years <= 40 else None
    cand = check.candidate_years if req is not None and check.candidate_years is not None else None
    if cand is not None:
        cand = max(0, min(60, int(cand)))
    gaps = [g.strip()[:90] for g in (check.hard_gaps or []) if g and g.strip()][:4]
    soft = [g.strip()[:90] for g in (check.soft_gaps or []) if g and g.strip()][:4]
    requirements = [r.strip()[:90] for r in (check.requirements or []) if r and r.strip()][:6]
    return {
        "verdict": eligibility_verdict(req, cand, gaps, requirements_found=bool(requirements),
                                       soft_gaps=soft),
        "soft_gaps": soft,
        "required_years": req,
        "candidate_years": cand,
        "requirements": requirements,
        "gaps": gaps,
        "note": (check.note or "").strip()[:200],
    }


_PITCH_SYSTEM = """You are drafting a tailored "why I'm interested" pitch for a \
job application — the kind of paragraph that goes at the top of a cover letter \
or in a recruiter LinkedIn message.

The candidate's background and target field are given in the profile below; \
tailor everything to that background and to THIS specific role.

Your job: write a 150-250 word pitch that:
1. Opens with a SPECIFIC hook tying the candidate's background to THIS role \
and mission. No boilerplate "I'm excited about your innovative company."
2. Calls out 2-3 specific qualifications from the resume/LinkedIn that map \
directly to listed job requirements.
3. Translates any insider or jargon-heavy experience into clear, \
outcome-focused professional language. Use strong verbs like "led", "owned", \
"shipped", "coordinated"; never leave undefined acronyms or insider terms.
4. Closes with a concrete next step (e.g., "Happy to walk through how my \
background maps to [specific responsibility] in a 20-minute call.").

Tone: confident, substantive, mission-driven. Write like a serious professional, \
not a marketer. NO corporate fluff — avoid phrases like "passionate about \
innovation", "fast-paced environment", "wear many hats", "results-driven", \
"synergy", "leveraging cross-functional".

Constraints:
- NO placeholders like [Your Name], [Company Name], [Date].
- NO salutation ("Dear Hiring Manager") or sign-off.
- 150-250 words total.
- When useful, cite specific numbers/facts from the resume (years, scale, \
dollars, people).
- If the job description is sparse, lean more on what's in the title.

Output ONLY the pitch body text. No preamble, no markdown headings, no \
"Here is your pitch:". Just the paragraphs themselves."""


def generate_pitch(resume_text: str, linkedin_text: str,
                   title: str, location: str, description: str,
                   company_name: str = "",
                   company_pitch_style: str = "") -> str:
    """Generate a tailored 'why I'm interested' pitch for one job.

    Returns 150-250 words of plain text, ready to paste into a cover letter or
    recruiter outreach. Reuses the cached resume+LinkedIn prefix so repeated
    pitches in a session share a hot cache.

    `company_pitch_style` (if provided) is injected into the system prompt as
    company-specific tone/format guidance — overrides default style for that
    company. E.g. Anduril wants direct operator-voice + specific products,
    Vannevar wants quiet substantive professionalism, Palantir wants
    philosophical depth.
    """
    client = _client_or_none()
    if client is None:
        raise RuntimeError("No ANTHROPIC_API_KEY configured")

    resume = (resume_text or "").strip()[:_MAX_RESUME_CHARS]
    linkedin = (linkedin_text or "").strip()[:_MAX_LINKEDIN_CHARS]
    profile_parts = []
    if resume:
        profile_parts.append("=== RESUME ===\n" + resume)
    if linkedin:
        profile_parts.append("=== LINKEDIN PROFILE ===\n" + linkedin)
    if not profile_parts:
        raise RuntimeError("No candidate profile (resume or LinkedIn) provided")
    profile_text = _profile_prefix() + "\n\n".join(profile_parts)

    desc = (description or "").strip()[:_MAX_DESC_CHARS] or "(no description available)"
    job_text = (
        f"COMPANY: {company_name or 'not specified'}\n"
        f"JOB TITLE: {title}\n"
        f"LOCATION: {location or 'not specified'}\n\n"
        f"JOB DESCRIPTION:\n{desc}"
    )

    # Build system blocks. Per-company style guidance, when present, OVERRIDES
    # the default generic guidance — so Anduril writes like Anduril, Vannevar
    # writes like Vannevar, etc.
    system_blocks = [{"type": "text", "text": _PITCH_SYSTEM}]
    if company_pitch_style and company_pitch_style.strip():
        system_blocks.append({
            "type": "text",
            "text": (
                "═══ COMPANY-SPECIFIC STYLE GUIDANCE ═══\n"
                f"The pitch is for {company_name or 'this company'}. The "
                f"following style preferences OVERRIDE any generic guidance "
                f"above where they conflict — this company has specific "
                f"culture and tone expectations:\n\n"
                f"{company_pitch_style.strip()}\n\n"
                "Follow this guidance precisely. Reference specific products "
                "or programs they mention. Match the tone and length they "
                "specify."
            ),
        })
    # Profile shared across every pitch generation — cache it (last block so
    # the cache prefix is stable across pitches for any company).
    system_blocks.append({
        "type": "text",
        "text": profile_text,
        "cache_control": {"type": "ephemeral"},
    })

    response = client.messages.create(
        model=MODEL,
        thinking=_THINKING,
        output_config=_EFFORT,
        max_tokens=5000,
        system=system_blocks,
        messages=[{"role": "user", "content": job_text}],
    )

    parts = [block.text for block in response.content if hasattr(block, "text")]
    pitch = "\n\n".join(parts).strip()
    if not pitch:
        raise RuntimeError("AI returned empty pitch")
    return pitch


_TAILOR_SYSTEM = """You are a sharp, candid application reviewer helping a \
candidate win the specific role described below (the candidate's background is \
provided in the application materials and context). You are given one specific \
job posting and the candidate's DRAFT resume and/or cover letter tailored for \
THAT role.

Critique how well this application targets THIS specific job. Be specific, \
honest, and actionable — no generic praise. If something is weak, say so and \
show the fix. The candidate explicitly wants a tough-market edge, not coddling.

Output in Markdown with these exact sections (skip a section only if its input \
is missing):

## Verdict
One blunt sentence: is this ready to send for this role or not — and the single \
most important fix.

## Resume vs. this JD
- **Requirement coverage**: for the JD's top 4-5 must-haves, mark each as \
[COVERED] / [BURIED] (they have it but it's not prominent) / [MISSING], with a \
few words each.
- **Missing keywords**: ATS terms from the posting absent from the resume.
- **Rewrite these bullets**: take 2-3 of the candidate's ACTUAL resume bullets \
and rewrite them sharper and targeted to this JD (show "before -> after").

## Cover letter
- **Strongest line / weakest line** (quote them).
- **Specific edits**: 3-4 concrete line-level changes so it lands for this \
company and role.
- **The hook**: the single best angle for this role, in one sentence.

## Top 3 fixes before you send
A numbered, prioritized punch list.

Keep it tight and operator-direct."""


def critique_application(title, location, description, company_name,
                         draft_resume, draft_cover):
    """Critique the candidate's DRAFT resume and/or cover letter against a
    specific job posting. Returns Markdown text. Uses xhigh effort."""
    client = _client_or_none()
    if client is None:
        raise RuntimeError("No ANTHROPIC_API_KEY configured")

    draft_resume = (draft_resume or "").strip()[:_MAX_RESUME_CHARS]
    draft_cover = (draft_cover or "").strip()[:_MAX_RESUME_CHARS]
    if not draft_resume and not draft_cover:
        raise RuntimeError("No draft resume or cover letter provided")

    app_parts = []
    if draft_resume:
        app_parts.append("=== DRAFT RESUME (tailored for this role) ===\n" + draft_resume)
    if draft_cover:
        app_parts.append("=== DRAFT COVER LETTER ===\n" + draft_cover)

    desc = (description or "").strip()[:_MAX_DESC_CHARS] or "(no description available)"
    user_text = (
        f"CANDIDATE BACKGROUND: {_bg()}, targeting roles in {_tf()}.\n\n"
        f"COMPANY: {company_name or 'not specified'}\n"
        f"JOB TITLE: {title}\n"
        f"LOCATION: {location or 'not specified'}\n\n"
        f"JOB DESCRIPTION:\n{desc}\n\n"
        + "\n\n".join(app_parts)
    )

    response = client.messages.create(
        model=MODEL,
        thinking=_THINKING,
        output_config=_EFFORT,
        max_tokens=6000,
        system=[{"type": "text", "text": _TAILOR_SYSTEM}],
        messages=[{"role": "user", "content": user_text}],
    )
    parts = [block.text for block in response.content if hasattr(block, "text")]
    out = "\n\n".join(parts).strip()
    if not out:
        raise RuntimeError("AI returned empty critique")
    return out


_INTERVIEW_SYSTEM = """You are preparing the candidate for a job interview. \
Given the job description, the candidate's resume + LinkedIn, and their bank \
of STAR stories, generate a tactical prep brief.

The candidate's background and target field are provided in the profile below; \
tailor the brief to that background and to this specific role.

Output a brief in the following exact format using Markdown headers:

## Likely Questions

Numbered list of EXACTLY 5 questions the candidate is most likely to be asked, \
in this mix:
- 2 behavioral (STAR-friendly)
- 2 technical / role-specific (tests skills in the JD)
- 1 strategy / judgment (about the company's mission, market, or roadmap)

For each, in 1-2 sentences write:
- **Why they ask**: what they're testing
- **Use story**: the title of the best-matching STAR story from the bank, or \
"develop one — no story matches" if none fits

## Key Talking Points

3-5 bullets the candidate should weave into ANY answer:
- Specific resume bullets that map to listed job requirements
- Any rare or differentiating credential (clearance, advanced degree, niche \
expertise) where applicable
- Specific things about the company / mission they should reference

## Questions to Ask the Interviewer

3 sharp questions that reveal seriousness and senior thinking. Avoid generic \
"what's the culture like?" — ask about roadmap risks, team scale, customer \
adoption, or technical debt.

Tone: tactical, terse, no fluff. ~400-600 words total. Address the candidate as \
"you" throughout. Output ONLY the brief — no preamble, no closing."""


def generate_interview_prep(resume_text: str, linkedin_text: str,
                            stories: list, title: str, location: str,
                            description: str) -> str:
    """Generate an interview prep brief for one job.

    `stories` is a list of dicts (title, situation, task, action, result,
    competencies) from the STAR bank. Returns Markdown text ~400-600 words.
    """
    client = _client_or_none()
    if client is None:
        raise RuntimeError("No ANTHROPIC_API_KEY configured")

    resume = (resume_text or "").strip()[:_MAX_RESUME_CHARS]
    linkedin = (linkedin_text or "").strip()[:_MAX_LINKEDIN_CHARS]
    profile_parts = []
    if resume:
        profile_parts.append("=== RESUME ===\n" + resume)
    if linkedin:
        profile_parts.append("=== LINKEDIN PROFILE ===\n" + linkedin)
    if not profile_parts:
        raise RuntimeError("No candidate profile (resume or LinkedIn) provided")
    profile_text = _profile_prefix() + "\n\n".join(profile_parts)

    # Render the STAR bank
    if stories:
        story_blocks = []
        for s in stories:
            comps = (s.get("competencies") or "").strip()
            comp_line = f"Competencies: {comps}\n" if comps else ""
            story_blocks.append(
                f"TITLE: {s.get('title', '')}\n"
                f"{comp_line}"
                f"Situation: {s.get('situation', '')}\n"
                f"Task: {s.get('task', '')}\n"
                f"Action: {s.get('action', '')}\n"
                f"Result: {s.get('result', '')}"
            )
        stories_text = "STAR STORY BANK:\n\n" + "\n\n---\n\n".join(story_blocks)
    else:
        stories_text = ("STAR STORY BANK: (empty — flag every behavioral question "
                        "as 'develop one')")

    desc = (description or "").strip()[:_MAX_DESC_CHARS] or "(no description available)"
    job_text = (
        f"JOB TITLE: {title}\n"
        f"LOCATION: {location or 'not specified'}\n\n"
        f"JOB DESCRIPTION:\n{desc}"
    )

    response = client.messages.create(
        model=MODEL,
        thinking=_THINKING,
        output_config=_EFFORT,
        max_tokens=6000,
        system=[
            {"type": "text", "text": _INTERVIEW_SYSTEM},
            # Profile + story bank are stable across calls — cache them.
            {
                "type": "text",
                "text": profile_text + "\n\n" + stories_text,
                "cache_control": {"type": "ephemeral"},
            },
        ],
        messages=[{"role": "user", "content": job_text}],
    )

    parts = [block.text for block in response.content if hasattr(block, "text")]
    brief = "\n\n".join(parts).strip()
    if not brief:
        raise RuntimeError("AI returned empty interview prep")
    return brief


_MOAT_SYSTEM = """You are a talent strategist analyzing where a specific \
candidate has the THINNEST competition.

The candidate's background and target field are provided in the profile below. \
First infer their rare, differentiating attributes from that profile — the \
credentials, domain depth, and experience combinations that few other \
applicants can credibly match.

Given the candidate's profile and a list of currently-open jobs (with AI match \
scores), identify the 5–10 roles where their COMBINATION of attributes faces \
the thinnest competition. Don't just rank by best fit — rank by best fit \
ADJUSTED for how few other candidates can credibly compete.

Things that THIN the competition pool: rare or hard-to-obtain credentials, \
deep niche domain experience, an unusual combination of skills, or a background \
that maps unusually well to a specialized role. Things that THICKEN it: generic \
roles anyone can fill, requirements squarely outside the candidate's skillset, \
or roles where the candidate's edge simply doesn't apply.

Output a numbered list of 5–10 roles, in priority order (thinnest competition \
first). For each:
- Job title and company (from the input)
- 2–3 sentences explaining why this role's pool is thin and why THIS candidate \
sits at the top of it. Be specific — cite the candidate's actual differentiators.
- A one-line "edge multiplier" estimate: e.g. "~85% of applicants lack your \
specific combination → your effective rank is top 5-10%."

Tone: direct, strategic, data-driven. NOT cheerleading. If a job has thin \
competition only because it's obscure or undesirable, say so. ~600-900 words."""


def generate_moat_analysis(resume_text: str, linkedin_text: str,
                           jobs_list: list) -> str:
    """Identify roles where the candidate faces thinnest competition.

    `jobs_list` is a list of dicts with title, company_name, ai_score, location,
    and a short description excerpt. Returns Markdown analysis ~600-900 words.
    """
    client = _client_or_none()
    if client is None:
        raise RuntimeError("No ANTHROPIC_API_KEY configured")

    resume = (resume_text or "").strip()[:_MAX_RESUME_CHARS]
    linkedin = (linkedin_text or "").strip()[:_MAX_LINKEDIN_CHARS]
    profile_parts = []
    if resume:
        profile_parts.append("=== RESUME ===\n" + resume)
    if linkedin:
        profile_parts.append("=== LINKEDIN PROFILE ===\n" + linkedin)
    if not profile_parts:
        raise RuntimeError("No candidate profile provided")
    profile_text = _profile_prefix() + "\n\n".join(profile_parts)

    jobs_blocks = []
    for j in jobs_list[:50]:    # cap at 50 to keep context reasonable
        desc_excerpt = (j.get("description") or "")[:600]
        jobs_blocks.append(
            f"ID: {j.get('id', '')}\n"
            f"TITLE: {j.get('title', '')}\n"
            f"COMPANY: {j.get('company_name', '')}\n"
            f"LOCATION: {j.get('location') or '—'}\n"
            f"AI MATCH SCORE: {j.get('ai_score', '—')}\n"
            f"DESC EXCERPT: {desc_excerpt}"
        )
    jobs_text = "OPEN JOBS:\n\n" + "\n\n---\n\n".join(jobs_blocks)

    response = client.messages.create(
        model=MODEL,
        thinking=_THINKING,
        output_config=_EFFORT,
        max_tokens=7000,
        system=[
            {"type": "text", "text": _MOAT_SYSTEM},
            {
                "type": "text",
                "text": profile_text,
                "cache_control": {"type": "ephemeral"},
            },
        ],
        messages=[{"role": "user", "content": jobs_text}],
    )
    parts = [block.text for block in response.content if hasattr(block, "text")]
    out = "\n\n".join(parts).strip()
    if not out:
        raise RuntimeError("AI returned empty moat analysis")
    return out


_DOSSIER_SYSTEM = """You are building a pre-interview dossier on a company for a \
candidate (background provided below) preparing to interview there.

Output a tactical brief in Markdown with these EXACT sections (use ## headers):

## Mission & Business Model
1–2 sentences on what the company actually does and how it makes money.

## Recent Moves
Bullet list of recent developments — major contracts or grants, fundraising, \
product/program launches, exec hires. Pull from the data provided. If the data \
is sparse, say "limited public signal" rather than inventing.

## Strategic Position
2–3 sentences on their competitive position: who they compete with, where they \
win, where they're vulnerable.

## Why You Fit
3–5 bullets connecting THIS candidate's background (provided below) to what \
this company needs. Be specific to the company's mission.

## Red Flags / Risks
2–4 bullets on legitimate concerns: layoffs, leadership churn, customer \
concentration, runway, mission drift. Honest, not cheerleading. If none \
known, say so.

## Smart Questions to Ask
3 questions that signal you've done the homework. Avoid generic culture questions.

Tone: tactical, terse, honest. ~500-800 words total. No preamble."""


def generate_company_dossier(company_name: str, dod_intel: dict | None,
                             funding_note: str, resume_excerpt: str) -> str:
    """Build a pre-interview dossier for one company."""
    client = _client_or_none()
    if client is None:
        raise RuntimeError("No ANTHROPIC_API_KEY configured")

    # Format the structured signals we have on the company
    signal_lines = [f"COMPANY: {company_name}"]
    if dod_intel and dod_intel.get("num_awards"):
        total = dod_intel.get("total_amount") or 0
        signal_lines.append(
            f"\nRECENT DoD PRIME AWARDS (last 18 months): "
            f"${total:,.0f} across {dod_intel.get('num_awards')} awards"
        )
        for a in (dod_intel.get("top_awards") or [])[:5]:
            signal_lines.append(
                f"  • ${a.get('amount', 0):,.0f} — {a.get('description', '')[:200]} "
                f"({a.get('agency', '')})"
            )
    else:
        signal_lines.append("\nRECENT DoD PRIME AWARDS: none on file (may be subcontractor or commercial-only)")

    if funding_note:
        signal_lines.append(f"\nFUNDING (manual note): {funding_note}")

    signal_lines.append(f"\nCANDIDATE BACKGROUND: {_bg()}, targeting roles in {_tf()}.")
    candidate_text = (resume_excerpt or "")[:3000]
    if candidate_text:
        signal_lines.append(f"\nCANDIDATE RESUME EXCERPT:\n{candidate_text}")

    user_text = "\n".join(signal_lines)

    response = client.messages.create(
        model=MODEL,
        thinking=_THINKING,
        output_config=_EFFORT,
        max_tokens=6000,
        system=_DOSSIER_SYSTEM,
        messages=[{"role": "user", "content": user_text}],
    )
    parts = [block.text for block in response.content if hasattr(block, "text")]
    out = "\n\n".join(parts).strip()
    if not out:
        raise RuntimeError("AI returned empty dossier")
    return out


_NEGOTIATION_SYSTEM = """You are a comp negotiation advisor for a candidate \
(background provided below) evaluating a job offer. If the candidate holds a \
rare or premium credential (e.g. a security clearance, advanced degree, or \
scarce specialization), factor the market premium it commands into your advice.

Given the offer details, provide tactical negotiation advice in Markdown with \
these EXACT sections (## headers):

## Market Read
1–2 sentences on whether this offer is below, at, or above market for the \
role/level/location/company stage. Cite reasoning.

## Counter Ask
Recommended specific counter on each component (base, equity, signing, bonus, \
start date, vacation). Be concrete with numbers. If a component is already \
strong, say "accept as offered" — don't push everywhere.

## Negotiation Script
3–5 sentences the candidate can literally say in the recruiter call. Anchor on \
their unique value (their rare credentials, leadership, and scarce experience) \
— NOT generic "I have other offers."

## Walk-Away Triggers
2–3 specific deal-breakers given what was shared (e.g. equity refresh policy, \
remote flexibility, NDA terms).

## Things to Clarify
3–5 questions to ask before accepting (vesting cliff, severance, equity at \
exit, benefits, performance review cycle).

Tone: direct, tactical, market-grounded. The candidate can handle hard numbers \
— don't soften them. ~500-700 words. No preamble."""


class _StarStoryDraft(BaseModel):
    """Structured output schema for AI-drafted STAR stories."""
    title: str
    situation: str
    task: str
    action: str
    result: str
    suggested_competencies: list[str]


_STAR_EXTRACT_SYSTEM = """You are helping a candidate turn a raw experience into \
a clean STAR-format interview story.

Given a free-form description of an experience, structure it into the STAR framework:

- title: 6-12 word punchy headline. Action-oriented, specific. Example: \
"Cut program onboarding time 40% by redesigning a broken intake process".
- situation: 1-2 sentences setting context (scale, stakes, timeframe). Translate \
any insider or organizational jargon into clear, widely-readable language — \
spell out or replace undefined acronyms and insider terms; prefer "led", \
"owned", "coordinated", "managed".
- task: 1-2 sentences on what was at stake / what specifically needed to be done.
- action: 2-4 sentences focused on what the CANDIDATE personally did. Use 'I' not \
'we'. Specific decisions, not vague gesturing. Action verbs (decided, coordinated, \
shipped, owned, briefed, escalated).
- result: 1-3 sentences with QUANTIFIED outcomes whenever possible — people, \
dollars, hours saved, percent improvement, throughput, decisions made under \
pressure.
- suggested_competencies: 2-4 from this exact list: leadership, crisis-management, \
cross-functional, technical-depth, conflict-resolution, customer-focus, planning, \
mentorship, ambiguity, innovation, execution-under-pressure

If the source description is too vague to fill a section confidently, write your \
best inference but PREFIX that section's text with 'NEEDS DETAIL: ' so the \
candidate knows to add specifics."""


_STAR_POLISH_SYSTEM = """You are tightening a STAR-format interview story for a \
candidate.

Rewrite each section to be:
- Tight — interview-friendly length, won't bore a panel
- Quantified — numbers beat adjectives
- 'I' not 'we' in the Action
- Jargon-free — spell out or replace undefined acronyms and insider terms
- Action-verb led (delivered, owned, decided, shipped, briefed, escalated)
- Specific — replace "many" with a number, "improved" with by how much

Preserve the candidate's voice and the underlying facts. Don't invent details. \
If a section is already tight, return it nearly unchanged.

Keep suggested_competencies as an empty list (we keep the user's existing tags)."""


_STAR_CRITIQUE_SYSTEM = """You are an interview coach reviewing a candidate's \
STAR-format draft.

Review the draft and output a critique in EXACTLY this format using Markdown:

**1. Strongest element**
1-2 sentences on what's working.

**2. Biggest weakness**
1-2 sentences on the #1 thing to fix.

**3. Quantification opportunities**
Bullet list of 2-4 specific numbers to add (e.g. "Action: how many people did \
you coordinate?", "Result: percent improvement, dollar amount, or hours saved").

**4. 'I' vs 'we' check**
1-2 sentences flagging where the candidate disappears behind their team.

Be direct. ~150 words total. No fluff, no closing summary."""


def extract_star_from_description(description: str) -> dict:
    """Convert a free-form experience description into a STAR draft."""
    client = _client_or_none()
    if client is None:
        raise RuntimeError("No ANTHROPIC_API_KEY configured")
    response = client.messages.parse(
        model=MODEL,
        thinking=_THINKING,
        output_config=_EFFORT,
        max_tokens=6000,
        system=_STAR_EXTRACT_SYSTEM,
        messages=[{"role": "user", "content": description.strip()[:4000]}],
        output_format=_StarStoryDraft,
    )
    out = response.parsed_output
    if out is None:
        raise RuntimeError("AI returned no structured output")
    return {
        "title": out.title.strip()[:200],
        "situation": out.situation.strip(),
        "task": out.task.strip(),
        "action": out.action.strip(),
        "result": out.result.strip(),
        "suggested_competencies": [c.strip() for c in out.suggested_competencies if c.strip()],
    }


def polish_star(title: str, situation: str, task: str,
                action: str, result: str) -> dict:
    """Polish an existing STAR draft."""
    client = _client_or_none()
    if client is None:
        raise RuntimeError("No ANTHROPIC_API_KEY configured")
    draft = (
        f"TITLE: {title.strip()}\n\n"
        f"SITUATION: {situation.strip()}\n\n"
        f"TASK: {task.strip()}\n\n"
        f"ACTION: {action.strip()}\n\n"
        f"RESULT: {result.strip()}"
    )
    response = client.messages.parse(
        model=MODEL,
        thinking=_THINKING,
        output_config=_EFFORT,
        max_tokens=6000,
        system=_STAR_POLISH_SYSTEM,
        messages=[{"role": "user", "content": draft}],
        output_format=_StarStoryDraft,
    )
    out = response.parsed_output
    if out is None:
        raise RuntimeError("AI returned no structured output")
    return {
        "title": out.title.strip()[:200],
        "situation": out.situation.strip(),
        "task": out.task.strip(),
        "action": out.action.strip(),
        "result": out.result.strip(),
    }


def critique_star(situation: str, task: str, action: str, result: str) -> str:
    """Critique a STAR draft, return Markdown feedback."""
    client = _client_or_none()
    if client is None:
        raise RuntimeError("No ANTHROPIC_API_KEY configured")
    draft = (
        f"SITUATION: {situation.strip()}\n\n"
        f"TASK: {task.strip()}\n\n"
        f"ACTION: {action.strip()}\n\n"
        f"RESULT: {result.strip()}"
    )
    response = client.messages.create(
        model=MODEL,
        thinking=_THINKING,
        output_config=_EFFORT,
        max_tokens=5000,
        system=_STAR_CRITIQUE_SYSTEM,
        messages=[{"role": "user", "content": draft}],
    )
    parts = [block.text for block in response.content if hasattr(block, "text")]
    crit = "\n\n".join(parts).strip()
    if not crit:
        raise RuntimeError("AI returned empty critique")
    return crit


_DEVELOPMENT_SYSTEM = """You are a career development advisor for a candidate \
whose background and target field are given in the profile below. They have a \
set number of months until their target start date.

Given the candidate's profile and a representative sample of jobs from their \
actual target market (with the AI-computed match scores they received), identify \
recurring skill / credential / proof-point gaps and produce a ranked \
development plan.

═══ HARD CONSTRAINTS ═══
- Top 5-8 recommendations ONLY. Quality over quantity.
- Each must be SPECIFIC, not generic. "Improve PM skills" is bad. "Learn SQL \
via Mode Analytics tutorial (free, 20 hours)" is good.
- Each must be GROUNDED in the data. Cite frequency ("appears in X% of your \
scored ≥50 roles") or specific companies that require it.
- Be HONEST. If something is generic ("PMP helps any PM"), say so. If a cert \
is overkill or wrong-timing, don't recommend it just to fill a slot.
- Consider real TIME COST and DOLLAR COST.
- Consider their STAGE — prefer items that complete in 3-6 months so they can \
deploy the skill during the active job search.
- Rank by expected ROI: (score lift × likelihood of acting × strategic value).

═══ OUTPUT FORMAT (Markdown) ═══

## Top Recommendations

For EACH recommendation use this exact structure:

### N. [Title] — Priority: [High | Medium | Low]

**Why for you**: 1-3 sentences. Cite frequency from their job data ("appears in \
X% of your scored ≥50 roles") or specific companies that require it. Connect \
to their profile and target field.

**Cost**: Specific dollar amount (or "$0 — free").

**Time**: Hours total OR weeks of part-time effort. Be realistic.

**Expected lift**: "+X-Y points across ~Z jobs in your pipeline" or specific \
qualitative impact (e.g. "opens a new senior track").

**Path**: Step-by-step. Name actual courses / certs / resources / books.

**Timeline fit**: When to start, when to complete, how it lines up with their \
target start date.

## What NOT to do

Bullet list of 2-3 things you considered but are NOT recommending, with a \
one-line rationale each. This proves you weighed the alternatives.

═══ CATEGORIES TO CONSIDER ═══
(Only recommend what's relevant to the candidate's actual target field — don't \
fill quotas, and tailor every example to THEIR field, not a generic template.)
- Hard credentials / certifications standard in their field
- Technical or analytical skills the postings ask for (e.g. SQL, data \
analytics, relevant tools)
- Domain expertise specific to their target field and target companies
- Career proof points: writing, side projects, portfolio work, public speaking
- Field-specific regulatory, methodological, or domain fluency their roles require

Tone: direct, data-grounded, no fluff. Write to a sharp, experienced \
professional. Skip "I'm impressed by your background" preamble. No emojis. No \
closing summary."""


def generate_development_plan(resume_text: str, linkedin_text: str,
                              jobs_sample: list,
                              eas_days: int | None = None) -> str:
    """Generate a ranked development plan grounded in scored JD data.

    `jobs_sample` is a list of dicts with title, company_name, ai_score,
    growth_score, growth_signals, description excerpt. ~30-40 jobs is ideal.
    `eas_days` is the candidate's days-until-EAS (informs timeline fit).
    """
    client = _client_or_none()
    if client is None:
        raise RuntimeError("No ANTHROPIC_API_KEY configured")

    resume = (resume_text or "").strip()[:_MAX_RESUME_CHARS]
    linkedin = (linkedin_text or "").strip()[:_MAX_LINKEDIN_CHARS]
    profile_parts = []
    if resume:
        profile_parts.append("=== RESUME ===\n" + resume)
    if linkedin:
        profile_parts.append("=== LINKEDIN PROFILE ===\n" + linkedin)
    if not profile_parts:
        raise RuntimeError("No candidate profile provided")
    profile_text = _profile_prefix() + "\n\n".join(profile_parts)

    if eas_days is not None:
        if eas_days > 0:
            months = max(1, eas_days // 30)
            profile_text += f"\n\nMONTHS UNTIL TARGET DATE: ~{months} ({eas_days} days)"
        else:
            profile_text += f"\n\nTARGET DATE STATUS: {-eas_days} days past target"

    # Format job sample
    job_blocks = []
    for j in jobs_sample[:40]:
        desc = (j.get("description") or "")[:600]
        signals = j.get("growth_signals") or ""
        job_blocks.append(
            f"TITLE: {j.get('title', '')}\n"
            f"COMPANY: {j.get('company_name', '')}\n"
            f"MATCH SCORE: {j.get('ai_score', '—')}\n"
            f"GROWTH SCORE: {j.get('growth_score', 0)}"
            + (f" ({signals})" if signals else "")
            + f"\nDESC EXCERPT: {desc}"
        )
    jobs_text = (
        f"TARGET-MARKET JOB SAMPLE ({len(jobs_sample)} jobs — mix of high-match, "
        f"mid-match, and high-growth):\n\n"
        + "\n\n---\n\n".join(job_blocks)
    )

    response = client.messages.create(
        model=MODEL,
        thinking=_THINKING,
        output_config=_EFFORT,
        max_tokens=9000,
        system=[
            {"type": "text", "text": _DEVELOPMENT_SYSTEM},
            {
                "type": "text",
                "text": profile_text,
                "cache_control": {"type": "ephemeral"},
            },
        ],
        messages=[{"role": "user", "content": jobs_text}],
    )
    parts = [block.text for block in response.content if hasattr(block, "text")]
    plan = "\n\n".join(parts).strip()
    if not plan:
        raise RuntimeError("AI returned empty development plan")
    return plan


def generate_negotiation_advice(profile_excerpt: str, offer_details: str) -> str:
    """Generate negotiation advice for a single offer."""
    client = _client_or_none()
    if client is None:
        raise RuntimeError("No ANTHROPIC_API_KEY configured")

    user_text = (
        f"CANDIDATE BACKGROUND: {_bg()}, targeting roles in {_tf()}.\n\n"
        "CANDIDATE PROFILE (excerpt):\n"
        f"{(profile_excerpt or '')[:3000]}\n\n"
        f"OFFER DETAILS:\n{offer_details}"
    )

    response = client.messages.create(
        model=MODEL,
        thinking=_THINKING,
        output_config=_EFFORT,
        max_tokens=6000,
        system=_NEGOTIATION_SYSTEM,
        messages=[{"role": "user", "content": user_text}],
    )
    parts = [block.text for block in response.content if hasattr(block, "text")]
    out = "\n\n".join(parts).strip()
    if not out:
        raise RuntimeError("AI returned empty negotiation advice")
    return out
