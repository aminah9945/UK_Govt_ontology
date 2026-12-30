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
import argparse, functools, json, re, sys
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


def source_page(id):
    """A page on Parliament's side where a reader can check this record. (id.parliament.uk addresses are names, not pages.)"""
    uri = record_uri(id)
    return uri if "members-api" in uri else "https://api.parliament.uk/query/resource.html?uri=" + uri


class Problem(SystemExit):
    """A question that cannot be answered as asked. `people` lists candidates when a name is ambiguous."""
    def __init__(self, message, people=()):
        super().__init__(message)
        self.message, self.people = message, list(people)


class TracedGraph(Graph):
    """A graph that can report every lookup made while a SPARQL query runs."""
    watch = None               # called as watch(subject, predicate, object, fact or None)

    def triples(self, pattern):
        if self.watch is None or not isinstance(pattern[1], (URIRef, type(None))):   # a path is reported link by link
            yield from super().triples(pattern)
            return
        self.watch(*pattern, None)
        for fact in super().triples(pattern):
            self.watch(*pattern, fact)
            yield fact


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
        self.snapshot = (HERE / "data/snapshot_date.txt").read_text(encoding="utf-8").strip()
        self.g = g = TracedGraph()
        g.parse(f, format="nt")
        self.origin = {}       # ontology statement -> the file it came from
        for path in [HERE / "mapping.ttl", *sorted((HERE / "ontology").glob("*.ttl"))]:
            for fact in Graph().parse(path):
                g.add(fact)
                self.origin.setdefault(fact, path.name)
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
            raise Problem(f"Nobody called '{name}' in the snapshot. It covers members of Parliament and ministers only.")
        people = [(p, self.label[p], min((r.start for r in self.by_person[p]), default="none")) for p in hits]
        raise Problem(f"'{name}' matches {len(hits)} people. Use an ID instead:\n"
                      + "\n".join(f"  {p}  {label} (first record {first})" for p, label, first in people[:15]), people)


def is_pm(r):
    return r.kind == "government" and re.match(r"Prime Minister(,| and |$)", r.what) is not None


@functools.lru_cache(maxsize=None)
def ontology_links():
    """Every "is a kind of" and "is the same as" statement, with the file it comes from."""
    edges = defaultdict(list)
    for f in [HERE / "mapping.ttl", *sorted((HERE / "ontology").glob("*.ttl"))]:
        g = Graph().parse(f)
        for a, b in g.subject_objects(RDFS.subClassOf):
            edges[a].append((b, f.name))
        for a, b in g.subject_objects(OWL.equivalentClass):
            edges[a].append((b, f.name))
            edges[b].append((a, f.name))
    return edges


@functools.lru_cache(maxsize=None)
def class_chain(cls):
    """Shortest path from a live class to agency:Incumbency or GroupInclusion, naming each file used."""
    edges = ontology_links()
    goals = {URIRef(AGENCY + "Incumbency"), URIRef(AGENCY + "GroupInclusion")}
    queue, seen = [(S[cls], [])], {S[cls]}
    while queue:
        node, path = queue.pop(0)
        if node in goals:
            return path
        for nxt, src in edges.get(node, []):
            if nxt not in seen:
                seen.add(nxt)
                queue.append((nxt, path + [(node, nxt, src)]))
    return []


PUBLISHED = "https://ukparliament.github.io/ontologies/"
OUR_REPO = "https://github.com/aminah9945/UK_Govt_ontology/blob/main/"
PARLIAMENT_REPO = "https://github.com/ukparliament/ontologies/blob/master/"


def ontology_path(file):
    return HERE / file if file == "mapping.ttl" else HERE / "ontology" / file


def file_url(file, first=None, last=None):
    """The file on GitHub, at the given lines: Parliament's own copy, or ours for mapping.ttl."""
    base = OUR_REPO + file if file == "mapping.ttl" else f"{PARLIAMENT_REPO}{file.removesuffix('.ttl').removesuffix('-ontology')}/{file}"
    return base + (f"#L{first}-L{last}" if first and last != first else f"#L{first}" if first else "")


@functools.lru_cache(maxsize=None)
def turtle_blocks(file):
    """Split a Turtle file into its statements: (subject, first line, last line, text)."""
    lines = ontology_path(file).read_text(encoding="utf-8").splitlines()
    prefix = dict(re.findall(r"@prefix\s+([\w-]*):\s*<([^>]*)>", "\n".join(lines)))
    out, start = [], None
    for n, line in enumerate(lines, 1):
        bare = re.sub(r'"[^"]*"|<[^>]*>', "x", line).split("#")[0].rstrip()
        if start is None:
            m = re.match(r"([\w-]*):([\w-]+)", line)
            if m and m[1] in prefix:
                start, subject = n, URIRef(prefix[m[1]] + m[2])
        if start is not None and bare.endswith("."):
            out.append((subject, start, n, "\n".join(lines[start - 1:n])))
            start = None
    return out, "\n".join(f"@prefix {k}: <{v}> ." for k, v in prefix.items())


@functools.lru_cache(maxsize=None)
def statement(a, b, file):
    """Where a file says that a is a kind of b, or the same as b: its exact lines, text and web address."""
    blocks, prefixes = turtle_blocks(file)
    wanted = {(a, RDFS.subClassOf, b), (a, OWL.equivalentClass, b), (b, OWL.equivalentClass, a)}
    for subject, first, last, text in blocks:
        if subject in (a, b) and wanted & set(Graph().parse(data=prefixes + "\n" + text, format="turtle")):
            return {"text": text, "lines": f"{first}" if first == last else f"{first} to {last}", "url": file_url(file, first, last)}
    raise LookupError(f"{a} / {b} not found in {file}")


@functools.lru_cache(maxsize=None)
def definition(uri):
    """What Parliament says a class means, with a link straight to the definition."""
    if str(uri).startswith(str(S)):      # a type in the live data; Parliament has no readable page for these
        return {"name": tidy(uri), "meaning": "", "url": None}
    name = str(uri).split("/")[-2]
    for subject, first, last, text in turtle_blocks(f"{name}-ontology.ttl")[0]:
        if subject == uri:
            g = Graph().parse(data=turtle_blocks(f"{name}-ontology.ttl")[1] + "\n" + text, format="turtle")
            return {"name": tidy(uri), "meaning": str(g.value(uri, RDFS.comment) or ""), "url": f"{PUBLISHED}{name}/{name}-ontology#{uri}",
                    "text": text, "source": file_url(f"{name}-ontology.ttl", first, last)}
    return {"name": tidy(uri), "meaning": "", "url": f"{PUBLISHED}{name}/{name}-ontology"}


def live_type(name):
    """What Parliament's live service itself says about a record type: its label and what it is a kind of."""
    from fetch import query
    if not re.fullmatch(r"[A-Za-z]+", name):
        raise Problem("That is not a record type.")
    g = Graph().parse(data=query(f"CONSTRUCT {{<{S[name]}> ?p ?o}} WHERE {{<{S[name]}> ?p ?o}}", "text/turtle"), format="turtle")
    return {"label": str(g.value(S[name], RDFS.label) or ""), "found": len(g) > 0,
            "kinds": sorted(tidy(o) for o in g.objects(S[name], RDFS.subClassOf) if o != S[name] and isinstance(o, URIRef))}


def compare_ontology(file):
    """Is our copy of an ontology file identical to the one Parliament publishes today?"""
    from fetch import download
    folder = file.removesuffix(".ttl").removesuffix("-ontology")
    theirs, ours = download(f"{PUBLISHED}{folder}/{file}"), ontology_path(file).read_bytes()
    return theirs.replace(b"\r\n", b"\n") == ours.replace(b"\r\n", b"\n")     # git on Windows changes line endings


def tidy(uri):
    return "/".join(str(uri).split("/")[-2:]).replace("schema/", "live:")


def post_test(d, name):
    """Match a post by part of its title. Shadow posts count only if asked for, or if no government post matches."""
    q = name.lower()
    if norm(name) in ("prime minister", "pm"):
        return is_pm
    has = lambda r, kinds: r.kind in kinds and q in r.what.lower()
    kinds = ("government", "opposition")
    if not re.search(r"shadow|opposition", q) and any(has(r, ("government",)) for r in d.recs):
        kinds = ("government",)
    return lambda r: has(r, kinds)


CLAIMS = {"mp": ("is an MP", ["SeatIncumbency"]), "lord": ("sits in the House of Lords", ["SeatIncumbency"]),
          "pm": ("is Prime Minister", ["GovernmentIncumbency"]), "government": ("holds a government post", ["GovernmentIncumbency"]),
          "office": ("holds any seat or post", ["SeatIncumbency", "GovernmentIncumbency", "OppositionIncumbency"]),
          "party": ("belongs to", ["PartyMembership"]), "post": ("is", ["GovernmentIncumbency", "OppositionIncumbency"])}


def fit(r, test, on):
    """Does this record support the claim on this date, and if not, why not?"""
    if not test(r):
        return False, "not the kind of record asked about"
    if r.end and r.end < r.start:
        return False, "impossible dates: it ends before it starts"
    if r.start > on:
        return False, f"starts later, on {r.start}"
    if r.end and r.end < on:
        return False, f"already ended, on {r.end}"
    return True, "right kind of record, and the date falls inside it"


def judge(d, person, claim, name, on, step=lambda *a, **k: None):
    """Return (verdict, reason, records, rule ids, warnings).

    `step(title, finding, **details)` is called as each stage happens, so an interface can show the working.
    """
    if on > d.snapshot:
        step("Check the date", f"{on} is after the snapshot was taken ({d.snapshot}), so nothing can be said.", ok=False)
        return "UNKNOWN", f"{on} is after the snapshot ({d.snapshot}).", [], [], []
    tests = {"mp": lambda r: r.kind == "mp", "lord": lambda r: r.kind == "lord", "pm": is_pm,
             "government": lambda r: r.kind == "government",
             "office": lambda r: r.kind != "party",
             "party": lambda r: r.kind == "party" and r.what.lower() == name.lower(),
             "post": post_test(d, name)}
    test, (_, classes) = tests[claim], CLAIMS[claim]
    if claim in ("party", "post") and not any(test(r) for r in d.recs):
        opts = sorted({r.what for r in d.recs if r.kind == "party" and name.lower() in r.what.lower()})
        raise Problem(f"No {claim} matching '{name}'." + (f" Did you mean: {', '.join(opts[:10])}?" if opts else ""))
    step("Look up the definition", "This tool's code picks the kind of record to search. The ontology defines that kind like this.", classes=classes)

    mine = sorted(d.by_person[person], key=lambda r: r.start)
    judged = [(r, *fit(r, test, on)) for r in mine]
    yes = [r for r, ok, _ in judged if ok]
    step("Test each of their records", f"{len(yes)} of {len(mine)} records fit the question on {on}.", records=judged, ok=bool(yes))
    others_party = [r for r in mine if r.kind == "party" and not test(r) and r.covers(on)] if claim == "party" else []
    if yes:
        warn = []
        if any(on in (r.start, r.end) for r in yes):
            warn.append("This is a start or end date, so it may be true for only part of the day.")
        if claim == "pm":
            clash = [r for r in d.recs if is_pm(r) and r.person != person and r.covers(on)]
            step("Look for a conflict", f"{len(clash)} other people are recorded as Prime Minister that day.", rule="R3",
                 ok=not clash, records=[(r, False, "conflicts with this answer") for r in clash])
            warn += [f"R3 conflict: {d.label[r.person]} is also recorded as {r}" for r in clash]
        if others_party:
            step("Look for a conflict", "Another party is recorded for the same date, so the records disagree.", rule="R4", ok=False,
                 records=[(r, False, "conflicts with the record above") for r in others_party])
            return ("UNKNOWN", "The records conflict: more than one party is recorded at once.",
                    yes + others_party, ["R4"], [])
        return "SUPPORTED", "A record says so.", yes, [], warn

    # No record says yes. That alone is not a "no": a rule has to justify one.
    if claim in ("mp", "lord"):
        clash = [r for r in mine if r.kind == ("lord" if claim == "mp" else "mp") and r.covers(on)]
        step("Try rule R1", "They sat in the other House that day, which rules this out." if clash
             else "They were not in the other House that day, so this rule says nothing.", rule="R1", fired=bool(clash),
             records=[(r, True, "puts them in the other House") for r in clash])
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
                step("Try rule R5", f"All {SEATS} seats filled at the {election} election have ended and none is held: "
                     "Parliament was dissolved.", rule="R5", fired=True)
                return "CONTRADICTED", "Parliament was dissolved on that date, so there were no MPs.", [], ["R5"], []
            step("Try rule R2", f"Checked every Commons seat since the {election} election: {held} held by other people, "
                 f"{SEATS - held} vacant. That accounts for all {SEATS}.", rule="R2", fired=True,
                 records=[(r, False, "their last Commons seat before this date") for r in past[-1:]])
            return ("CONTRADICTED", f"All {SEATS} seats are accounted for on that date ({held} held by other people, "
                    f"{SEATS - held} vacant).", past[-1:], ["R2"], [])
        if not election:
            why = f"No record found, and the list of MPs is not treated as complete before {SEATS_FROM}."
        else:
            why = f"No record found, but only {len(known)} of {SEATS} seats have a record since the {election} election."
        step("Try rule R2", why, rule="R2", fired=False)
        return "UNKNOWN", why, [], [], []
    if claim == "pm":
        holder = [r for r in d.recs if is_pm(r) and r.covers(on)]
        one = len({r.person for r in holder}) == 1
        step("Try rule R3", f"{d.label[holder[0].person]} was Prime Minister that day, which rules this out." if one
             else f"{len(holder)} Prime Ministers are recorded for that day, so this rule cannot be used.", rule="R3", fired=one,
             records=[(r, True, "holds the post that day") for r in holder])
        if one:
            return "CONTRADICTED", f"{d.label[holder[0].person]} held the post on that date.", holder, ["R3"], []
    if claim == "party":
        one = len({r.what for r in others_party}) == 1
        step("Try rule R4", "A different party is recorded that day, which rules this out." if one
             else f"{len(others_party)} other parties are recorded that day, so this rule cannot be used.", rule="R4", fired=one,
             records=[(r, True, "a different party that day") for r in others_party])
        if one:
            return "CONTRADICTED", "A different party is recorded on that date.", others_party, ["R4"], []
        if others_party:
            return "UNKNOWN", "The records conflict: more than one party is recorded at once.", others_party, ["R4"], []
    if claim in ("lord", "government", "office", "post"):
        step("Look for another rule", "None applies. A missing record is not proof of a no.", ok=False)
    return "UNKNOWN", "No record found, and nothing here rules it out.", [], [], []


def holders(d, post, on):
    """Everyone recorded in a post on a date. "Prime Minister" means that post, not its deputies or staff."""
    if on > d.snapshot:
        raise Problem(f"{on} is after the snapshot ({d.snapshot}).")
    test = post_test(d, post)
    return sorted((r for r in d.recs if test(r) and r.touches(on)), key=lambda r: (r.kind, r.what))


def check(d, a):
    person, on = d.find(a.name), a.on or d.snapshot
    if (a.claim in ("party", "post")) != bool(a.value):
        sys.exit("party and post need a name after them; other claims do not.")
    verdict, reason, recs, rules, warnings = judge(d, person, a.claim, a.value or "", on)
    print(f"{verdict}: {d.label[person]} / {a.claim}{' ' + a.value if a.value else ''} / {on}\n  {reason}")
    if recs:
        print("Last Commons seat before that date:" if rules == ["R2"] else "Records:")
        for r in recs:
            print(f"  - {d.label[r.person]}: {r}\n    {source_page(r.id)}")
        print("Definitions:")
        for cls in sorted({r.cls for r in recs}):
            for x, y, src in class_chain(cls):
                print(f"  - {tidy(x)} is a kind of {tidy(y)}  ({src})")
    book = json.loads((HERE / "rules.json").read_text(encoding="utf-8"))
    if rules:
        print("Rules (added by this project, not by Parliament):")
        for r in rules:
            b = book[r]
            print(f"  - {r} [{b['basis']}] {b['rule']}\n    {b['source']}" + (f"\n    {b['url']}" if b["url"] else ""))
    for w in warnings:
        print("Warning:", w)


def who(d, a):
    on = a.on or d.snapshot
    hits = holders(d, a.post, on)
    for r in hits:
        print(f"  {d.label[r.person]}: {r}{' (opposition)' if r.kind == 'opposition' else ''}")
    print(f"{len(hits)} holder(s) on {on}")


def person(d, a):
    p = d.find(a.name)
    print(f"{d.label[p]}  {source_page(p)}")
    for r in sorted(d.by_person[p], key=lambda r: r.start):
        print(f"  {r.kind:11}{r}")


def facts_of(d, id):
    """The raw facts held about one record: (property, value, readable name)."""
    out = []
    for p, o in d.g.predicate_objects(URIRef(record_uri(id))):
        named = d.label.get(short(o)) or (str(d.g.value(o, S.positionName) or "") if isinstance(o, URIRef) else "")
        out.append((short(p).split("#")[-1], str(o), named))
    if not out:
        raise Problem(f"No record {id} in the snapshot.")
    return sorted(out)


def compare_live(d, id):
    """Facts in our copy of a record that Parliament's service no longer gives. Empty means it still matches."""
    from fetch import api, query
    m = re.fullmatch(r"(\d+)-(seat|party)-(\d+)", id)
    if m:
        value = api(f"/Members/History?ids={m[1]}")[0]["value"]
        items = value["houseMembershipHistory" if m[2] == "seat" else "partyHistory"]
        if int(m[3]) > len(items):
            return ["the whole record"]
        now, seat = items[int(m[3]) - 1], m[2] == "seat"
        start, end = ("membershipStartDate", "membershipEndDate") if seat else ("startDate", "endDate")
        fresh = {now[start][:10], (now[end] or "")[:10] or None, now["membershipFrom"] if seat else now["party"]["name"]}
        r = next(r for r in d.recs if r.id == id)
        ours = {"start date": r.start, "end date": r.end}
        gone = [f"{k}: {v or 'none'}" for k, v in ours.items() if v not in fresh]
        return gone + ([] if any(f and f in r.what for f in fresh) else [f"name: {r.what}"])
    node = record_uri(id)
    now = Graph().parse(data=query(f"CONSTRUCT {{<{node}> ?p ?o}} WHERE {{<{node}> ?p ?o}}", "text/turtle"), format="turtle")
    fresh = {(short(p).split("#")[-1], str(o)) for p, o in now.predicate_objects(URIRef(node))}
    return [f"{p}: {o}" for p, o, _ in facts_of(d, id) if (p, o) not in fresh]


def trace(d, a):
    for p, o, named in facts_of(d, a.id):
        print(f"  {p}: {o}{'  = ' + named if named else ''}")
    print("Source:", source_page(a.id))
    if a.live:
        gone = compare_live(d, a.id)
        print("Live check: " + ("CHANGED or removed since the snapshot: " + "; ".join(gone) if gone
                                else "every fact above still matches Parliament's service"))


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
    for row in d.g.query(Path(a.file).read_text(encoding="utf-8")):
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
