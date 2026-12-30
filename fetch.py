#!/usr/bin/env python3
"""Download a fresh snapshot of UK Parliament data into data/ (Open Parliament Licence v3.0).

People and posts come from the SPARQL service. Seats and party come from the Members API,
because the SPARQL service stopped updating House seats around the end of 2019.
"""
import datetime, json, shutil, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from rdflib import Graph, Literal, Namespace, RDF, URIRef, XSD

DATA = Path(__file__).resolve().parent / "data"
API = "https://members-api.parliament.uk/api"
S = Namespace("https://id.parliament.uk/schema/")
ENDPOINT = "https://api.parliament.uk/sparql"
# Parliament's own display-name properties really do live under example.com.
DISPLAY = "http://example.com/F31CBD81AD8343898B49DC65743F0BDF"
TITLE = "http://example.com/D79B0BAC513C4A9A87C9D5AFF1FC632F"
WANTED = {
    "Person": ["personGivenName", "personFamilyName", "personDateOfDeath", "memberMnisId"],
    "GovernmentIncumbency": ["incumbencyHasPerson", "incumbencyHasPosition", "incumbencyStartDate", "incumbencyEndDate"],
    "OppositionIncumbency": ["incumbencyHasPerson", "incumbencyHasPosition", "incumbencyStartDate", "incumbencyEndDate"],
    "GovernmentPosition": ["positionName"],
    "OppositionPosition": ["positionName"],
}


def query(q, accept):
    url = ENDPOINT + "?" + urllib.parse.urlencode({"query": q})
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "ontology-trace-demo"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def get(cls):
    props = " ".join(f"<https://id.parliament.uk/schema/{p}>" for p in WANTED[cls])
    if cls == "Person":
        props += f" <{DISPLAY}> <{TITLE}>"
    c = f"<https://id.parliament.uk/schema/{cls}>"
    g = Graph().parse(data=query(
        f"CONSTRUCT {{?s a {c}; ?p ?o}} WHERE {{?s a {c} OPTIONAL {{?s ?p ?o VALUES ?p {{{props}}}}}}}", "text/turtle"), format="turtle")
    n = int(query(f"SELECT (COUNT(DISTINCT ?s) AS ?n) WHERE {{?s a {c}}}", "text/csv").split()[-1])
    got = len(set(g.subjects()))
    if got != n:
        raise SystemExit(f"{cls}: got {got} records but the service reports {n}; snapshot not saved")
    print(f"  {cls:22}{n:6} records")
    return g


def download(url):
    req = urllib.request.Request(url, headers={"User-Agent": "ontology-trace-demo"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def api(path):
    req = urllib.request.Request(API + path, headers={"Accept": "application/json", "User-Agent": "ontology-trace-demo"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def members(people):
    """Seats and party for everyone with a Members API number, as RDF. Each record's address is a working link."""
    ids = {str(o): p for p, o in people.subject_objects(S.memberMnisId)}
    # The SPARQL service does not list some recent members, so add everyone who joined since 2019.
    search = "/Members/Search?MembershipStartedSince=2019-01-01&take=20&skip="
    count = api(search + "0")["totalResults"]
    with ThreadPoolExecutor(6) as ex:
        recent = {str(i["value"]["id"]) for r in ex.map(lambda k: api(search + str(k)), range(0, count, 20)) for i in r["items"]}
    if len(recent) != count:
        raise SystemExit(f"Members search returned {len(recent)} of {count}; snapshot not saved")
    new = recent - set(ids)
    ids.update({i: URIRef(f"{API}/Members/{i}") for i in new})
    keys = sorted(ids, key=int)
    batches = [keys[i:i + 20] for i in range(0, len(keys), 20)]
    cache = DATA / f"partial-{datetime.date.today()}"      # lets an interrupted download resume the same day
    cache.mkdir(parents=True, exist_ok=True)

    def history(batch):
        f = cache / f"{batch[0]}-{batch[-1]}.json"
        if not f.exists():
            text = json.dumps(api("/Members/History?" + "&".join("ids=" + i for i in batch)))
            f.write_text(text, encoding="utf-8")
        return json.loads(f.read_text(encoding="utf-8"))

    print(f"  Members API: {len(keys)} members to fetch; this takes several minutes", flush=True)
    with ThreadPoolExecutor(6) as ex:
        items = [x["value"] for r in ex.map(history, batches) for x in r]
    for i in set(ids) - {str(m["id"]) for m in items}:
        try:
            api(f"/Members/{i}")
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            print(f"  Skipped member {i}: Parliament's API has no such member (404)")
        else:
            raise SystemExit(f"Member {i} exists but was not returned; snapshot not saved")
    print(f"  Added {len(new)} members missing from the SPARQL service")
    g, seats = Graph(), []
    day = lambda s: Literal(s[:10], datatype=XSD.date)
    for m in items:
        person, link = ids[str(m["id"])], f"{API}/Members/History?ids={m['id']}"
        if str(m["id"]) in new:
            g.add((person, RDF.type, S.Person))
            g.add((person, URIRef(DISPLAY), Literal(max(m["nameHistory"], key=lambda n: n["startDate"])["nameDisplayAs"])))
        for n, h in enumerate(m["houseMembershipHistory"], 1):
            r, house = URIRef(f"{link}#seat-{n}"), "House of Commons" if h["house"] == 1 else "House of Lords"
            g.add((r, RDF.type, S.SeatIncumbency)); g.add((r, S.incumbencyHasPerson, person))
            g.add((r, S.houseName, Literal(house))); g.add((r, S.houseSeatName, Literal(h["membershipFrom"] or "")))
            g.add((r, S.mnisId, Literal(str(h["membershipFromId"]))))
            g.add((r, S.incumbencyStartDate, day(h["membershipStartDate"])))
            if h["membershipEndDate"]:
                g.add((r, S.incumbencyEndDate, day(h["membershipEndDate"])))
            seats.append((h["house"], m["id"], h["membershipStartDate"][:10], (h["membershipEndDate"] or "9999")[:10]))
        for n, h in enumerate(m["partyHistory"], 1):
            r = URIRef(f"{link}#party-{n}")
            g.add((r, RDF.type, S.PartyMembership)); g.add((r, S.partyMembershipHasPartyMember, person))
            g.add((r, S.partyName, Literal(h["party"]["name"]))); g.add((r, S.partyMembershipStartDate, day(h["startDate"])))
            if h["endDate"]:
                g.add((r, S.partyMembershipEndDate, day(h["endDate"])))
    print(f"  Members API: {len(items)} members, {len(seats)} seat records")
    return g, seats


def compare(seats):
    """Compare our head-count with the totals Parliament publishes. Wrong Commons totals stop the save."""
    today = datetime.date.today().isoformat()
    jobs = [(h, d) for h in (1, 2) for d in ("2012-06-01", "2016-06-01", "2020-06-01", "2022-06-01", "2025-01-01", today)]
    with ThreadPoolExecutor(5) as ex:
        totals = list(ex.map(lambda j: sum(x["value"]["total"] for x in api(f"/Parties/StateOfTheParties/{j[0]}/{j[1]}")["items"]), jobs))
    bad = False
    for (h, d), official in zip(jobs, totals):
        ours = len({m for hh, m, s, e in seats if hh == h and s <= d < e})
        print(f"  {'Commons' if h == 1 else 'Lords  '} {d}: ours {ours}, Parliament's total {official}")
        bad |= h == 1 and ours != official
    if bad:
        raise SystemExit("Commons totals differ from Parliament's; snapshot not saved")


if __name__ == "__main__":
    with ThreadPoolExecutor(3) as ex:
        graphs = list(ex.map(get, WANTED))
    total = Graph()
    for g in graphs:
        total += g
    extra, seats = members(total)
    compare(seats)
    total += extra
    DATA.mkdir(exist_ok=True)
    total.serialize(DATA / "parliament.nt", format="nt", encoding="utf-8")
    (DATA / "snapshot_date.txt").write_text(datetime.date.today().isoformat() + "\n", encoding="utf-8")
    for old in DATA.glob("partial-*"):
        shutil.rmtree(old)
    print(f"Saved {len(total)} facts")
