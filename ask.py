#!/usr/bin/env python3
"""Ask about UK office-holders and trace each answer to its records, definitions and rules.

  python3 ask.py check "Keir Starmer" pm --on 2025-01-01
  python3 ask.py check "Rishi Sunak" party "Labour" --on 2025-01-01
  python3 ask.py who "Chancellor of the Exchequer" --on 2025-01-01
  python3 ask.py person "Andy Burnham"
  python3 ask.py trace znwmHWpK [--live]     show one record; --live compares it with Parliament now
  python3 ask.py audit                       find places where the data breaks the rules
  python3 ask.py sparql queries/prime_ministers.rq

Claims for check: mp, lord (sits in the House of Lords), pm, government (any government
post), office (any post or seat), party NAME, post NAME.
Dates default to the snapshot date. Use a record ID instead of a name if a name is ambiguous.
"""
import argparse, json, re, sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from rdflib import Graph, Namespace, OWL, RDF, RDFS, URIRef

HERE = Path(__file__).resolve().parent
ID = "https://id.parliament.uk/"
S = Namespace(ID + "schema/")
AGENCY = "http://parliament.uk/ontologies/agency/"
DISPLAY = [URIRef("http://example.com/F31CBD81AD8343898B49DC65743F0BDF"),
           URIRef("http://example.com/D79B0BAC513C4A9A87C9D5AFF1FC632F")]
SEATS, SEATS_FROM = 650, "2010-05-06"
HONORIFICS = r"\b(the|rt|right|hon|honourable|sir|dame|mr|mrs|ms|miss|dr|mp|qc|kc|prof|professor)\b\.?"
short = lambda uri: str(uri).rsplit("/", 1)[-1]
norm = lambda s: " ".join(re.sub(HONORIFICS, " ", s.lower()).split())


def record_id(uri):
    """Short ID: Parliament's own for posts, or e.g. 1423-seat-2 for Members API records."""
    m = re.search(r"History\?ids=(\d+)#(.+)", str(uri))
    return f"{m[1]}-{m[2]}" if m else short(uri)


def record_uri(id):
    m = re.fullmatch(r"(\d+)-((?:seat|party)-\d+)", id)
    if m:
        return f"https://members-api.parliament.uk/api/Members/History?ids={m[1]}#{m[2]}"
    return f"https://members-api.parliament.uk/api/Members/{id}" if id.isdigit() else ID + id


class Rec:
    """One dated record: someone held something from start to end."""
    def __init__(self, id, cls, person, what, start, end, kind, seat=None):
        self.id, self.cls, self.person, self.what = id, cls, person, what
        self.start, self.end, self.kind, self.seat = start, end, kind, seat

    def touches(self, d):      # generous: includes the handover day itself
        return self.start <= d and (not self.end or d <= self.end)

    def covers(self, d):       # strict: safe to use for ruling other people out
        return self.start < d and (not self.end or d < self.end)

    def holds(self, d):        # one side of a handover day only
        return self.start <= d and (not self.end or d < self.end)

    def overlaps(self, o):
        return max(self.start, o.start) < min(self.end or "9999", o.end or "9999")

    def __str__(self):
        return f"{self.what}, {self.start} to {self.end or 'no end date recorded'} [record {self.id}]"


class Data:
    def __init__(self):
        f = HERE / "data/parliament.nt"
        if not f.exists():
            sys.exit("No snapshot yet. Run: python3 fetch.py")
        self.snapshot = (HERE / "data/snapshot_date.txt").read_text().strip()
        self.g = g = Graph().parse(f, format="nt")
        val = lambda s, p: g.value(s, S[p]) if s is not None else None
        day = lambda s, p: str(val(s, p))[:10] if val(s, p) else None
        self.names, self.label = defaultdict(set), {}
        for p in g.subjects(RDF.type, S.Person):
            legal = f"{val(p, 'personGivenName') or ''} {val(p, 'personFamilyName') or ''}".strip()
            shown = [str(o) for d in DISPLAY for o in g.objects(p, d)]
            self.names[short(p)] = {norm(n) for n in shown + [legal]}
            self.label[short(p)] = shown[0] if shown else legal
        self.recs = []
        for cls in ("GovernmentIncumbency", "OppositionIncumbency"):
            for i in g.subjects(RDF.type, S[cls]):
                self.add(i, cls, val(i, "incumbencyHasPerson"),
                         val(val(i, "incumbencyHasPosition"), "positionName"),
                         day(i, "incumbencyStartDate"), day(i, "incumbencyEndDate"),
                         "government" if cls[0] == "G" else "opposition")
        for i in g.subjects(RDF.type, S.SeatIncumbency):
            kind = {"House of Commons": "mp", "House of Lords": "lord"}[str(val(i, "houseName"))]
            place = val(i, "houseSeatName")
            self.add(i, "SeatIncumbency", val(i, "incumbencyHasPerson"),
                     f"MP for {place}" if kind == "mp" else f"Member of the House of Lords ({place})",
                     day(i, "incumbencyStartDate"), day(i, "incumbencyEndDate"), kind, str(val(i, "mnisId")))
        for i in g.subjects(RDF.type, S.PartyMembership):
            self.add(i, "PartyMembership", val(i, "partyMembershipHasPartyMember"), val(i, "partyName"),
                     day(i, "partyMembershipStartDate"), day(i, "partyMembershipEndDate"), "party")
        self.by_person = defaultdict(list)
        for r in self.recs:
            self.by_person[r.person].append(r)

    def add(self, i, cls, person, what, start, end, kind, seat=None):
        if person is not None and what is not None and start:
            self.recs.append(Rec(record_id(i), cls, short(person), str(what), start, end, kind, seat))

    def find(self, name):
        if name in self.label:
            return name
        q = norm(name)
        hits = [p for p, ns in self.names.items() if q in ns]
        if not hits:
            words = set(q.split())
            hits = [p for p, ns in self.names.items() if words and any(words <= set(n.split()) for n in ns)]
        if len(hits) == 1:
            return hits[0]
        if not hits:
            sys.exit(f"Nobody called '{name}' in the snapshot. It covers members of Parliament and ministers only.")
        lines = [f"  {p}  {self.label[p]} (first record {min((r.start for r in self.by_person[p]), default='none')})"
                 for p in hits[:15]]
        sys.exit(f"'{name}' matches {len(hits)} people. Use an ID instead:\n" + "\n".join(lines))


def is_pm(r):
    return r.kind == "government" and re.match(r"Prime Minister(,| and |$)", r.what) is not None


def class_chain(cls):
    """Shortest path from a live class to agency:Incumbency or GroupInclusion, naming each file used."""
    edges = defaultdict(list)
    for f in [HERE / "mapping.ttl", *sorted((HERE / "ontology").glob("*.ttl"))]:
        g = Graph().parse(f)
        for a, b in g.subject_objects(RDFS.subClassOf):
            edges[a].append((b, f.name))
        for a, b in g.subject_objects(OWL.equivalentClass):
            edges[a].append((b, f.name))
            edges[b].append((a, f.name))
    goals = {URIRef(AGENCY + "Incumbency"), URIRef(AGENCY + "GroupInclusion")}
    queue, seen = [(S[cls], [])], {S[cls]}
    while queue:
        node, path = queue.pop(0)
        if node in goals:
            return path
        for nxt, src in edges[node]:
            if nxt not in seen:
                seen.add(nxt)
                queue.append((nxt, path + [(node, nxt, src)]))
    return []


def tidy(uri):
    return "/".join(str(uri).split("/")[-2:]).replace("schema/", "live:")


def judge(d, person, claim, name, on):
    """Return (verdict, reason, records, rule ids, warnings)."""
    if on > d.snapshot:
        return "UNKNOWN", f"{on} is after the snapshot ({d.snapshot}).", [], [], []
    mine = d.by_person[person]
    tests = {"mp": lambda r: r.kind == "mp", "lord": lambda r: r.kind == "lord", "pm": is_pm,
             "government": lambda r: r.kind == "government",
             "office": lambda r: r.kind != "party",
             "party": lambda r: r.kind == "party" and r.what.lower() == name.lower(),
             "post": lambda r: r.kind in ("government", "opposition") and name.lower() in r.what.lower()}
    test = tests[claim]
    if claim in ("party", "post") and not any(test(r) for r in d.recs):
        opts = sorted({r.what for r in d.recs if r.kind == "party" and name.lower() in r.what.lower()})
        sys.exit(f"No {claim} matching '{name}'." + (f" Did you mean: {', '.join(opts[:10])}?" if opts else ""))
    yes = [r for r in mine if test(r) and r.touches(on)]
    others_party = [r for r in mine if r.kind == "party" and not test(r) and r.covers(on)] if claim == "party" else []
    if yes:
        warn = []
        if any(on in (r.start, r.end) for r in yes):
            warn.append("This is a start or end date, so it may be true for only part of the day.")
        if claim == "pm":
            clash = [r for r in d.recs if is_pm(r) and r.person != person and r.covers(on)]
            warn += [f"R3 conflict: {d.label[r.person]} is also recorded as {r}" for r in clash]
        if others_party:
            return ("UNKNOWN", "The records conflict: more than one party is recorded at once.",
                    yes + others_party, ["R4"], [])
        return "SUPPORTED", "A record says so.", yes, [], warn
    if claim in ("mp", "lord"):
        clash = [r for r in mine if r.kind == ("lord" if claim == "mp" else "mp") and r.covers(on)]
        if clash:
            return "CONTRADICTED", "They sat in the other House on that date.", clash, ["R1"], []
    if claim == "mp":
        mps = [r for r in d.recs if r.kind == "mp"]
        starts = Counter(r.start for r in mps)
        election = max(s for s, n in starts.items() if n > 300 and s <= on) if on >= SEATS_FROM else None
        # Seats filled at any point since the last election; each is now held by someone else or vacant.
        known = {r.seat for r in mps if election and election <= r.start <= on}
        if len(known) == SEATS:
            held = sum(r.holds(on) for r in mps)
            past = sorted((r for r in mine if r.kind == "mp" and r.end and r.end < on), key=lambda r: r.end)
            if held == 0:
                return "CONTRADICTED", "Parliament was dissolved on that date, so there were no MPs.", [], ["R5"], []
            return ("CONTRADICTED", f"All {SEATS} seats are accounted for on that date ({held} held by other people, "
                    f"{SEATS - held} vacant).", past[-1:], ["R2"], [])
        if not election:
            why = f"No record found, and the list of MPs is not treated as complete before {SEATS_FROM}."
        else:
            why = f"No record found, but only {len(known)} of {SEATS} seats have a record since the {election} election."
        return "UNKNOWN", why, [], [], []
    if claim == "pm":
        holder = [r for r in d.recs if is_pm(r) and r.covers(on)]
        if len({r.person for r in holder}) == 1:
            return "CONTRADICTED", f"{d.label[holder[0].person]} held the post on that date.", holder, ["R3"], []
    if others_party:
        if len({r.what for r in others_party}) == 1:
            return "CONTRADICTED", "A different party is recorded on that date.", others_party, ["R4"], []
        return "UNKNOWN", "The records conflict: more than one party is recorded at once.", others_party, ["R4"], []
    return "UNKNOWN", "No record found, and nothing here rules it out.", [], [], []


def check(d, a):
    person, on = d.find(a.name), a.on or d.snapshot
    if (a.claim in ("party", "post")) != bool(a.value):
        sys.exit("party and post need a name after them; other claims do not.")
    verdict, reason, recs, rules, warnings = judge(d, person, a.claim, a.value or "", on)
    print(f"{verdict}: {d.label[person]} / {a.claim}{' ' + a.value if a.value else ''} / {on}\n  {reason}")
    if recs:
        print("Last Commons seat before that date:" if rules == ["R2"] else "Records:")
        for r in recs:
            print(f"  - {d.label[r.person]}: {r}\n    {record_uri(r.id)}")
        print("Definitions:")
        for cls in sorted({r.cls for r in recs}):
            for x, y, src in class_chain(cls):
                print(f"  - {tidy(x)} is a kind of {tidy(y)}  ({src})")
    book = json.loads((HERE / "rules.json").read_text())
    if rules:
        print("Rules (added by this project, not by Parliament):")
        for r in rules:
            b = book[r]
            print(f"  - {r} [{b['basis']}] {b['rule']}\n    {b['source']}" + (f"\n    {b['url']}" if b["url"] else ""))
    for w in warnings:
        print("Warning:", w)


def who(d, a):
    on = a.on or d.snapshot
    if on > d.snapshot:
        sys.exit(f"{on} is after the snapshot ({d.snapshot}).")
    hits = [r for r in d.recs if r.kind in ("government", "opposition") and a.post.lower() in r.what.lower() and r.touches(on)]
    for r in sorted(hits, key=lambda r: (r.kind, r.what)):
        print(f"  {d.label[r.person]}: {r}{' (opposition)' if r.kind == 'opposition' else ''}")
    print(f"{len(hits)} holder(s) on {on}")


def person(d, a):
    p = d.find(a.name)
    print(f"{d.label[p]}  {record_uri(p)}")
    for r in sorted(d.by_person[p], key=lambda r: r.start):
        print(f"  {r.kind:11}{r}")


def trace(d, a):
    node = URIRef(record_uri(a.id))
    facts = {(short(p), str(o)) for p, o in d.g.predicate_objects(node)}
    if not facts:
        sys.exit(f"No record {a.id} in the snapshot.")
    for p, o in sorted(facts):
        named = d.label.get(short(o)) or next((str(x) for q in ("positionName",) if o.startswith(ID)
                                                for x in d.g.objects(URIRef(o), S[q])), "")
        print(f"  {p}: {o}{'  = ' + named if named else ''}")
    print("Source:", node)
    if a.live and "members-api" in node:
        sys.exit("--live works for post and person records. For this one, open the source link.")
    if a.live:
        from fetch import query
        now = Graph().parse(data=query(f"CONSTRUCT {{<{node}> ?p ?o}} WHERE {{<{node}> ?p ?o}}", "text/turtle"), format="turtle")
        gone = facts - {(short(p), str(o)) for p, o in now.predicate_objects(node)}
        print("Live check: " + ("CHANGED or removed since the snapshot: " + str(sorted(gone)) if gone else "every fact above still matches Parliament's service"))


def audit(d, a):
    def clashes(group, same_ok):
        out = []
        for rs in group.values():
            rs.sort(key=lambda r: r.start)
            for i, x in enumerate(rs):
                for y in rs[i + 1:]:
                    if y.start >= (x.end or "9999"):
                        break
                    if not same_ok(x, y) and x.overlaps(y):
                        out.append((x, y))
        return out
    group = lambda key, test: (lambda g: ([g[key(r)].append(r) for r in d.recs if test(r)], g)[1])(defaultdict(list))
    seats = group(lambda r: r.person, lambda r: r.kind in ("mp", "lord"))
    cons = group(lambda r: r.seat, lambda r: r.kind == "mp")
    pms = group(lambda r: 0, is_pm)
    parties = group(lambda r: r.person, lambda r: r.kind == "party")
    results = [("R1 one House at a time", clashes(seats, lambda x, y: x.kind == y.kind)),
               ("R2 one MP per constituency", clashes(cons, lambda x, y: False)),
               ("R3 one Prime Minister at a time", clashes(pms, lambda x, y: x.person == y.person)),
               ("R4 one party at a time", clashes(parties, lambda x, y: x.what == y.what))]
    for title, bad in results:
        print(f"{title}: {len(bad)} conflict(s)")
        for x, y in bad[:5]:
            print(f"  - {d.label[x.person]}: {x}\n    {d.label[y.person]}: {y}")
    backwards = [r for r in d.recs if r.end and r.end < r.start]
    print(f"Records that end before they start: {len(backwards)}")
    for r in backwards[:5]:
        print(f"  - {d.label[r.person]}: {r}")
    line = pms[0]
    gaps = [(x, y) for x, y in zip(line, line[1:]) if x.end and (date.fromisoformat(y.start) - date.fromisoformat(x.end)).days > 1]
    print(f"Gaps with no Prime Minister recorded: {len(gaps)}")
    for x, y in gaps:
        print(f"  - {x.end} to {y.start}, between {d.label[x.person]} and {d.label[y.person]}")


def sparql(d, a):
    for row in d.g.query(Path(a.file).read_text()):
        print("  " + " | ".join(str(v).replace(ID, "") for v in row))


def iso(s):
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError:
        raise argparse.ArgumentTypeError("use YYYY-MM-DD")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check"); c.add_argument("name"); c.set_defaults(fn=check)
    c.add_argument("claim", choices=["mp", "lord", "pm", "government", "office", "party", "post"])
    c.add_argument("value", nargs="?"); c.add_argument("--on", type=iso)
    c = sub.add_parser("who"); c.add_argument("post"); c.add_argument("--on", type=iso); c.set_defaults(fn=who)
    c = sub.add_parser("person"); c.add_argument("name"); c.set_defaults(fn=person)
    c = sub.add_parser("trace"); c.add_argument("id"); c.add_argument("--live", action="store_true"); c.set_defaults(fn=trace)
    sub.add_parser("audit").set_defaults(fn=audit)
    c = sub.add_parser("sparql"); c.add_argument("file"); c.set_defaults(fn=sparql)
    a = ap.parse_args()
    a.fn(Data(), a)


if __name__ == "__main__":
    main()
