# Prompt used to rebuild the AI-POD monetization PDFs

Act as a senior technical editor and publication designer. Turn the two existing
AI-POD monetization Markdown guides into separate, polished A4 PDF reports.
The first audience is a project teammate learning how the monetization system
works. The second audience is a supervisor who needs a proposal, test evidence,
remaining decisions, and a short speaking guide.

## Content rules

- Use only verified facts from the repository and sandbox test record. Keep the
  wording simple enough to explain aloud.
- Clearly label the work as **Paddle sandbox tested**, not live or approved for
  real payments.
- Compare Starter, Pro, Advanced, and Enterprise. Label Enterprise as a custom
  proposal with no Paddle price, fixed limits, or automatic checkout. Explain
  the practical benefit and intended buyer of each tier.
- Define an accepted tracking event with a view-plus-click example, distinguish
  it from Paddle webhook events, and define a personalized response. State that
  the event allowances are not automatic overage charges or hard caps today.
- Explain that the current annual price gets the same numeric allowance for
  its yearly billing period as the monthly price gets for its monthly period;
  flag this as a commercial rule to approve before live sales.
- Include direct, short answers to likely supervisor questions about buyers,
  package differences, trials, pricing, events, quotas, upgrades,
  cancellations, Enterprise, evidence, costs, and remaining launch work.
- Keep the 7-day card-required Paddle trial distinct from the proposed 14-day
  cardless evaluation. Prices are sandbox starting values awaiting approval.
- Explain that AI-POD and Paddle have separate portals. A Paddle customer portal
  session requires a subscription linked to the signed-in company.
- Explain the chain from checkout to signed webhook, database mirror, entitlement,
  and API access. State the tested outcomes for decline, success, upgrade,
  scheduled cancellation, and immediate cancellation.
- Never print API keys, client token values, webhook secrets, customer emails,
  or private portal links. Do not propose deleting persistent Paddle or DB state.
- Do not claim that final live deployment, reconciliation, tax review, or all
  customer portal behavior has already passed.

## Publication design

- A4 portrait. Use a restrained navy, blue, and pale blue palette with strong
  contrast on white. Use one modern sans-serif family with a clear type scale.
- Give each PDF a designed title page with document type, date, sandbox status,
  one-sentence purpose, and a concise visual summary. Do not waste a full page
  on just a title.
- Give body pages a running header, page number, generous margins, and a clear
  section hierarchy. Keep headings with the text that follows.
- Use purposeful components: a short process flow, compact evidence cards,
  carefully aligned tables with repeat headers, and one highlighted decision
  box. Avoid decorative clutter, dense prose blocks, and tiny table text.
- The supervisor guide must have a visibly separate, numbered speaking section
  with exact simple-English lines. The work guide should let a reader follow the
  process from plan selection through access and self-service.
- Keep paragraphs short, line lengths comfortable, and table cells readable.
  Preserve all essential facts while removing repeated wording.
- Add descriptive PDF metadata and clickable source/reference links where
  practical. Use a reproducible generation script.

## Quality gate

Render every page to an image and inspect it for clipping, blank space,
awkward page breaks, weak hierarchy, and text overflow. Extract text and check
all required sections. Check that no secret values appear. Revise and rerender
until the pages are presentation-ready.

The report layout should follow ReportLab's documented table splitting and
flowable methods and W3C's guidance to use clear, meaningful headings:
https://www.reportlab.com/docs/reportlab-userguide.pdf
https://www.w3.org/WAI/tips/writing/
