# UK_Govt_ontology: ask about UK office-holders, then trace the answer

Answers "was X an MP / peer / Prime Minister / minister / party member on this date?" using
UK Parliament's published ontologies and data, and shows the records, definitions and rules
behind each answer.

    pip install -r requirements.txt
    python3 ask.py check "Rishi Sunak" pm --on 2025-01-01
    python3 ask.py check "Boris Johnson" mp --on 2025-01-01
    python3 ask.py who "Chancellor of the Exchequer" --on 2025-01-01
    python3 ask.py person "Andy Burnham"
    python3 ask.py trace znwmHWpK --live
    python3 ask.py audit
    python3 -m unittest
    python3 fetch.py            # new snapshot; takes several minutes

## Web page
    python3 app.py              # opens http://localhost:8765

Type a question or a SPARQL query on the left and read the answer there. The right side shows each
step as the engine performs it: how the question was read, the definitions, every record tested and
why it did or didn't fit, and the rule that decided. Click any record to see its raw facts and compare
it with Parliament's live service. For SPARQL, the right side counts the lookups actually made.

The Tree tab shows the same trace as branches: the answer, what decided it, then each step down to the
raw facts. Every "is a kind of" link shows the statement itself, Parliament's definition, a link to that
definition on Parliament's site, and a link to the exact line in the source file. Each rule says whether
Parliament's ontology supports it.

"Report a problem" on any step, record or answer saves to `issues.json` on your computer, which git
ignores. Nothing is sent anywhere unless you click "Post to GitHub", which opens a draft for you to review.

## Verdicts
- SUPPORTED: a record says so.
- CONTRADICTED: a rule plus records rule it out.
- UNKNOWN: neither. "Not recorded" is never treated as "no" unless a rule justifies it.

## What comes from where
| Part | Origin |
|---|---|
| `ontology/` | UK Parliament, unchanged (Open Parliament Licence v3.0) |
| `data/`: people, posts | api.parliament.uk/sparql |
| `data/`: seats, party | members-api.parliament.uk (the SPARQL seat data stopped around the end of 2019) |
| `mapping.ttl` | Added here: joins the live data's terms to the published ontologies |
| `rules.json` | Added here: five rules, each marked law, convention or assumption, with its source and whether the ontology agrees |

## Limits
- A trace shows why the answer follows from the data and rules, not that the data is right.
  `audit` lists known conflicts, gaps and impossible dates in Parliament's data.
- Rules involve dates, which OWL reasoners handle poorly, so `ask.py` applies them in code.
  The ontologies supply the definitions ("a seat incumbency is a kind of incumbency").
- "Not an MP" is only concluded from 6 May 2010 onwards, where all 650 seats can be accounted for.
- Lords head-counts run 19 to 39 above Parliament's published totals, probably because those leave out
  members on leave or disqualified. No answer relies on the Lords list being complete.
- `lord` means a member of the House of Lords, not someone who merely holds a title.
- Covers members and government or opposition posts, not courts, devolved bodies, councils or the Crown.

## Licence of the data
Contains Parliamentary information licensed under the
[Open Parliament Licence v3.0](https://www.parliament.uk/site-information/copyright-parliament/open-parliament-licence/).
This project is not affiliated with or endorsed by UK Parliament.
