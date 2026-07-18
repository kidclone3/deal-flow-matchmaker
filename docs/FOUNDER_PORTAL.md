# Founder Portal MVP — user stories, product logic, and insights

## Product outcome

Founder does not come to the product to browse a directory. They come with one current
job: raise capital, find a corporate pilot, or find an R&D collaborator. The portal turns
that job and a founder-confirmed profile into five explainable partner candidates, then
lets the founder ask NIC for a human-reviewed introduction.

Product inputs:

- [User-story workspace](https://docs.google.com/spreadsheets/d/11XfU-Tf3dV1OJO8EklAO1q1c1KCVWKjQl9H6tEoCXrU/edit?gid=1752148877#gid=1752148877)
- [Reference implementation and accepted data dump](https://github.com/kidclone3/deal-flow-matchmaker)
- [DQplus documentation](https://dqplus.ddns.net/docs)

## Primary persona

The MVP serves a startup founder who knows their business but does not necessarily know
which NIC ecosystem partner is relevant, why that partner is relevant, or how to reach
the right person. The founder needs a trustworthy shortlist and a concrete next action,
not another long generic application form.

## Implemented user stories

| ID | User story | Why it matters | Acceptance in localhost MVP |
|---|---|---|---|
| F-01 | As a founder, I can create a local account so my profile and requests are private to me. | A personal workflow needs ownership and continuity. | Email/password account, Argon2 password hash, opaque HttpOnly session, CSRF protection. |
| F-02 | As a founder, I can state my current goal before matching. | The right partner changes with the job to be done. | Choose one or two of funding, corporate pilot, or R&D collaboration; conditional criteria appear for each. |
| F-03 | As a founder, I can provide only decision-relevant company information. | A generic company directory profile does not reveal readiness or ask. | Problem, solution, customer, sector, stage, traction, team, collaboration ask, and goal-specific details. |
| F-04 | As a founder, I can control visibility field by field. | Founders need to share enough for matching without publishing everything. | Each supported field is public, NIC-only, or private; private fields are excluded from normalized matching data. |
| F-05 | As a founder, I can ask the system to inspect my public website. | Public evidence reduces manual entry and provides a verification point. | Safe HTTP(S) metadata collector records URL, date, confidence, and warning; private-network and unsafe URLs are blocked. |
| F-06 | As a founder, I review research before it affects my workflow. | Automated extraction can be incomplete or wrong. | Founder data is never overwritten; research is shown as suggestions/evidence and profile must be confirmed. |
| F-07 | As a founder, I receive a small ranked shortlist rather than all partners. | A shortlist reduces comparison cost and creates a decision. | Transparent deterministic rules rank the accepted 32-partner cohort and return the top five. |
| F-08 | As a founder, I understand each recommendation. | An opaque score cannot support a high-trust introduction. | Each match shows score breakdown, Vietnamese/English rationale, confidence, sources, and one explicit risk. |
| F-09 | As a founder, I can request an introduction without causing an automatic external action. | Introductions need consent and ecosystem context. | Request is stored as `pending`; no email or calendar event is sent. |
| N-01 | As an NIC operator, I can review founder introduction requests. | NIC remains accountable for relationship quality. | Role-protected `/ops` queue supports approve/reject and a review note. |
| N-02 | As an NIC operator, I can retain the existing operations view. | The new founder flow must not remove observability of the agent platform. | Existing entities, matches, sagas, jobs, events, workers, cost, and run controls remain at `/ops`. |

## Goal-dependent criteria

### Funding

Relevant information: stage, amount sought, use of funds, sector, traction, country, and
investor thesis. Candidate type is investor. The MVP assigns up to 30 points for goal
type, 40 for sector overlap, 15 for stage eligibility, and 10 for geography.

### Corporate pilot

Relevant information: use case, intended KPI, target customer, sector, readiness, and
corporate innovation areas. Candidate type is corporation. Pilot use case and KPI improve
the eligibility component; missing information lowers confidence rather than inventing a
claim.

### R&D collaboration

Relevant information: research domain, technology readiness level (TRL), sector, and the
specific collaboration ask. Candidate type is university or research institution. Domain
and TRL improve eligibility and remain visible in the score explanation.

## Data and provenance model

The localhost fallback uses `seed/partner_research_snapshot.json`, generated reproducibly
by `scripts/build_partner_snapshot.py` from the accepted repository dump. It contains
exactly 32 partners: 20 investors, 7 corporations, 4 universities, and 1 research
institution.

Every partner has one or more evidence URLs and an observation date. Source tiers mean:

- `official`: the partner's own website or a page on the same domain;
- `ecosystem`: NIC, government, or education ecosystem evidence;
- `secondary`: media, databases, social profiles, and other corroborating sources.

The tier is provenance, not a truth guarantee. Unknown or unreachable evidence remains
unknown. The system does not turn an absent fact into a positive claim.

## Matching interpretation

The local score is a prioritization aid, not a probability of deal success:

`fit = goal type (30) + sector overlap (0–40) + eligibility/readiness (0–15) + geography (7–10) + relationship (0)`

Relationship is intentionally zero in the local snapshot because a warm path has not
been verified. This produces a useful product insight: the highest-value future data is
not more company description; it is current partner appetite and verified relationship
paths. Until that exists, the UI explicitly asks NIC to confirm interest.

## Product insights reflected in the interface

1. **Start with intent, not organization type.** The founder selects their job first;
   candidate types and criteria follow from it.
2. **Evidence earns trust better than an opaque score.** Rationale, source, date,
   confidence, and risk are shown together.
3. **Founder-confirmed data has higher authority.** Website research suggests; it never
   silently replaces a founder's statement.
4. **A clear unknown is useful information.** Missing evidence lowers confidence and is
   surfaced as a risk instead of being filled with plausible text.
5. **The best next action is a reviewed introduction.** A top-five list alone is not an
   outcome, while automatic outreach would be premature.
6. **Privacy is granular.** A whole-profile public/private switch is too coarse for
   traction, fundraising needs, and technical detail.

## Deliberately out of scope for this local MVP

- Sending email, booking meetings, or contacting a partner automatically.
- Treating deterministic matching as investment, procurement, or research advice.
- Continuous web crawling or claiming live partner appetite from the checked snapshot.
- Requiring a paid model or agent runtime for the core founder journey.

