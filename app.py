#!/usr/bin/env python3
"""Web page for asking questions and watching how they are answered.

  python3 app.py            then open http://localhost:8765

Runs on your own computer only. Problems you report are saved in issues.json next to this file.
"""
import argparse, json, os, re, sys, threading, time, uuid, webbrowser
from collections import Counter
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from rdflib import Literal, OWL, RDF, RDFS, URIRef, Namespace
from rdflib.plugins.sparql import prepareQuery
import ask
from ask import AGENCY, CLAIMS, HERE, ID, Data, Problem, S, class_chain, norm, record_id, tidy

ISSUES = HERE / "issues.json"
MONTHS = {m: i for i, m in enumerate("january february march april may june july august september october november december".split(), 1)}
MONTHS |= {m[:3]: i for m, i in MONTHS.items()} | {"sept": 9}
PREFIXES = {"": S, "agency": Namespace(AGENCY), "rdf": RDF, "rdfs": RDFS, "owl": OWL,
            "house": Namespace(AGENCY.replace("agency", "house-membership")),
            "gov": Namespace(AGENCY.replace("agency", "government-organisation")),
            "bloc": Namespace(AGENCY.replace("agency", "parliamentary-bloc"))}
SPARQL_SECONDS, SPARQL_ROWS = 20, 200
query_lock, issue_lock = threading.Lock(), threading.Lock()


# ---------- understanding plain questions ----------

def take_date(text):
    """Return (question without its date, ISO date or None)."""
    lead = r"\s*,?\s*\b(?:on|at|as of|as at)?\s*(?:the\s+)?"
    m = re.search(lead + r"(\d{4})-(\d{1,2})-(\d{1,2})\b", text, re.I)
    if m:
        y, mo, day = map(int, m.groups())
    else:
        names = "|".join(sorted(MONTHS, key=len, reverse=True))
        m = re.search(lead + rf"(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({names})\.?,?\s+(\d{{4}})\b", text, re.I)
        if m:
            day, mo, y = int(m[1]), MONTHS[m[2].lower()], int(m[3])
        else:
            m = re.search(lead + rf"({names})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", text, re.I)
            if m:
                mo, day, y = MONTHS[m[1].lower()], int(m[2]), int(m[3])
    if m:
        try:
            on = date(y, mo, day).isoformat()
        except ValueError:
            raise Problem(f"'{m[0].strip()}' is not a real date.")
        return (text[:m.start()] + " " + text[m.end():]).strip(), on
    m = re.search(r"\d{1,2}/\d{1,2}/\d{2,4}", text)
    if m:
        raise Problem(f"'{m[0]}' could be read two ways. Write the date like 2025-01-31 or 31 January 2025.")
    if re.search(r"\b(?:in|during|since|before|after)\s+(?:[a-z]+\s+)?\d{4}\s*$", text, re.I):
        raise Problem("Give one exact day, such as 1 January 2025. Posts can change hands within a month or year.")
    return re.sub(r"\s+(today|now|currently|at the moment)$", "", text, flags=re.I).strip(), None


FIXED = [("mp", r"mp|m\.p\.|member of parliament|member of the (?:house of )?commons|in (?:the )?(?:house of )?commons"),
         ("lord", r"lord|peer|member of the (?:house of )?lords|in (?:the )?(?:house of )?lords"),
         ("pm", r"prime minister|pm"),
         ("government", r"(?:government )?minister|in (?:the )?government")]


def read_question(d, text):
    """Turn a plain question into {kind, name, claim, value, on}."""
    q, on = take_date(" ".join(text.split()).rstrip("?. "))
    m = re.match(r"who (?:was|is|were|are)\s+(?:the\s+)?(.+)$", q, re.I)
    if m:
        name = m[1]
        try:
            hits = d.find(name)
        except Problem as p:
            hits = p.people
        if hits and not any(map(ask.post_test(d, name), d.recs)):
            return {"kind": "person", "name": name}
        return {"kind": "who", "value": name, "on": on or d.snapshot, "dated": bool(on)}
    m = re.match(r"(?:show|list|history of|what (?:posts|seats) (?:has|did))\s+(?:me\s+)?(.+?)(?:'s (?:history|record|posts))?$", q, re.I)
    if m:
        return {"kind": "person", "name": m[1]}
    m = re.match(r"(?:was|is|were|did|has)\s+(.+)$", q, re.I)
    if not m:
        raise Problem("Start with 'Was', 'Is', 'Who was' or 'Show'. For example: Was Rishi Sunak Prime Minister on 1 January 2025?")
    words = m[1].split()
    parties = {r.what.lower(): r.what for r in d.recs if r.kind == "party"}
    for i in range(1, len(words)):
        rest = re.sub(r"^(?:an?|the)\s+", "", " ".join(words[i:]), flags=re.I)
        for claim, pattern in FIXED:
            if re.fullmatch(pattern, rest, re.I):
                return {"kind": "check", "name": " ".join(words[:i]), "claim": claim, "value": "", "on": on or d.snapshot, "dated": bool(on)}
    for i in range(1, len(words)):
        name, rest = " ".join(words[:i]), re.sub(r"^(?:an?|the)\s+", "", " ".join(words[i:]), flags=re.I)
        party = re.sub(r"^(?:in|with|member of)\s+(?:the\s+)?", "", rest, flags=re.I)
        party = re.sub(r"\s+(?:party(?: member)?|member|mp)$", "", party, flags=re.I).lower()
        party = party if party in parties else party + " party" if party + " party" in parties else None
        claim = "party" if party else "post" if len(rest) > 3 and any(map(ask.post_test(d, rest), d.recs)) else None
        if claim:
            try:
                d.find(name)
            except Problem as p:
                if not p.people:
                    continue
            return {"kind": "check", "name": name, "claim": claim, "value": parties[party] if party else rest,
                    "on": on or d.snapshot, "dated": bool(on)}
    last = words[-1].lower()
    near = Counter(r.what for r in d.recs if r.kind == "government" and last in r.what.lower()).most_common(4) if len(last) > 3 else []
    raise Problem("I could not match that to a role, party or post in the data."
                  + (" Posts with a similar title: " + "; ".join(w for w, _ in near) + "." if near else
                     " Try 'an MP', 'a peer', 'Prime Minister', 'a minister', a party name, or part of a post's title."))


# ---------- running a question, step by step ----------

def pack(d, r):
    return {"id": r.id, "person": d.label[r.person], "person_id": r.person, "what": r.what, "start": r.start,
            "end": r.end, "kind": r.kind, "url": ask.source_page(r.id)}


def chain(cls):
    """Each "is a kind of" link from a live record type upwards: the statement itself and what the class above means."""
    return [{"from": tidy(a), "to": tidy(b), "file": f, "ours": f == "mapping.ttl", "statement": ask.statement(a, b, f),
             "meaning": ask.definition(b)} for a, b, f in class_chain(cls)]


def described(cls):
    return {"class": f"live:{cls}", "meaning": ask.definition(S[cls]), "chain": chain(cls)}


def rulebook():
    return json.loads((HERE / "rules.json").read_text(encoding="utf-8"))


def nice(iso):
    x = date.fromisoformat(iso)
    return f"{x.day} {x:%B %Y}"


def run_question(d, text, send):
    began, count, book = time.perf_counter(), 0, rulebook()

    def step(title, finding, classes=(), records=(), rule=None, **more):
        nonlocal count
        count += 1
        event = {"type": "step", "n": count, "title": title, "finding": finding, "ms": round((time.perf_counter() - began) * 1000, 1), **more}
        if classes:
            event["definitions"] = [described(c) for c in classes]
        if records:
            event["records"] = [{**pack(d, r), "ok": ok, "why": why} for r, ok, why in records]
        if rule:
            event["rule"] = {"id": rule, **book[rule]}
        send(event)

    q = read_question(d, text)
    dated = "" if q.get("dated", True) else " You gave no date, so this uses the day the data was downloaded."
    if q["kind"] == "who":
        step("Read the question", f"Who held a post called \"{q['value']}\" on {nice(q['on'])}?{dated}")
        test = ask.post_test(d, q["value"])
        titles = Counter(r.what for r in d.recs if test(r))
        if not titles:
            raise Problem(f"No post has \"{q['value']}\" in its title.")
        step("Look up the definition", "Posts are held through these kinds of record.", classes=CLAIMS["post"][1])
        step("Match the post title", f"{len(titles)} title{'s' * (len(titles) != 1)} matched, across {sum(titles.values())} records of any date.",
             items=[f"{w} ({n})" for w, n in titles.most_common(30)])
        hits = ask.holders(d, q["value"], q["on"])
        step("Keep records covering the date", f"{len(hits)} of {sum(titles.values())} records include {nice(q['on'])}.", ok=bool(hits),
             records=[(r, True, "date falls inside it") for r in hits])
        people = {r.person for r in hits}
        send({"type": "answer", "verdict": "LIST", "headline": f"{len(people)} {'person' if len(people) == 1 else 'people'} on {nice(q['on'])}",
              "reason": "" if hits else "No record covers that day. That can mean a gap in the data, not that the post was empty.",
              "records": [pack(d, r) for r in hits], "rules": [], "warnings": []})
        return
    if q["kind"] == "person":
        step("Read the question", f"Show everything recorded about \"{q['name']}\".")
    else:
        words = CLAIMS[q["claim"]][0]
        step("Read the question", f"Check that \"{q['name']}\" {words}{' ' + q['value'] if q['value'] else ''}, on {nice(q['on'])}.{dated}")
    person = d.find(q["name"])
    step("Find the person", f"Compared the name with {len(d.names):,} people and found {d.label[person]}.",
         link={"text": f"Person record {person}", "id": person, "url": ask.source_page(person)})
    mine = sorted(d.by_person[person], key=lambda r: r.start)
    bad = [r for r in mine if r.end and r.end < r.start]
    warn = [f"{len(bad)} of this person's records end before they start, so they were ignored."] if bad else []
    if q["kind"] == "person":
        step("Fetch their records", f"{len(mine)} records found.", classes=sorted({r.cls for r in mine}),
             records=[(r, r not in bad, "impossible dates: it ends before it starts" if r in bad else "") for r in mine])
        send({"type": "answer", "verdict": "LIST", "headline": f"{d.label[person]}: {len(mine)} records", "reason": "",
              "records": [pack(d, r) for r in mine], "rules": [], "warnings": warn})
        return
    verdict, reason, recs, rules, warnings = ask.judge(d, person, q["claim"], q["value"], q["on"], step)
    step("Decide", {"SUPPORTED": "A record fits, so the answer is yes.", "CONTRADICTED": f"Rule {', '.join(rules)} rules it out, so the answer is no.",
                    "UNKNOWN": "Nothing proves yes and nothing proves no."}[verdict])
    send({"type": "answer", "verdict": verdict, "headline": f"{d.label[person]}, {nice(q['on'])}", "reason": reason,
          "records": [pack(d, r) for r in recs], "rules": [{"id": r, **book[r]} for r in rules], "warnings": warnings + warn})


def cell(d, x):
    if x is None:
        return {"text": ""}
    if not isinstance(x, URIRef):
        return {"text": re.sub(r"^(\d{4}-\d\d-\d\d)([+-]\d\d:\d\d|Z)$", r"\1", str(x))}
    if str(x).startswith((ID, "https://members-api.")) and not str(x).startswith(str(S)):
        rid = record_id(x)
        return {"text": d.label.get(rid, rid), "id": rid}
    return {"text": term(x)}


def term(x):
    for prefix, ns in PREFIXES.items():
        if str(x).startswith(str(ns)):
            return f"{prefix}:{str(x)[len(str(ns)):]}"
    return str(x)


def run_sparql(d, text, send):
    bare = re.sub(r"<[^>]*>|\"[^\"]*\"|'[^']*'|#[^\n]*", " ", text)
    if re.search(r"\b(SERVICE|FROM)\b", bare, re.I):
        raise Problem("SERVICE and FROM are turned off: queries here only read the downloaded data.")
    try:
        prepared = prepareQuery(text, initNs=PREFIXES)
    except Exception as e:
        raise Problem("That query has a syntax error. " + " ".join(str(e).split())[:300])
    if prepared.algebra.name not in ("SelectQuery", "AskQuery"):
        raise Problem("Only SELECT and ASK queries can be shown here.")
    began, seen, last = time.perf_counter(), {}, 0.0
    ms = lambda: round((time.perf_counter() - began) * 1000, 1)

    def report(final=False):
        for n, ((s, p, o), x) in enumerate(list(seen.items()), 1):
            if not x["changed"] and not final:
                continue
            x["changed"] = False
            prop = p or "any property"
            if s == "any" and o == "any":
                title = f"Read every {prop} in the data"
            elif s == "any":
                title = f"Find records of type {o}" if p == "rdf:type" and o != "each" else \
                        f"Find everything whose {prop} is " + ("one of the items already found" if o == "each" else o)
            else:
                who = "each item already found" if s == "each" else s
                title = f"Read {prop} from {who}" if o == "any" else f"Check that {prop} of {who} is " + ("the expected value" if o == "each" else o)
            files = sorted(x["files"])
            send({"type": "step", "n": n, "key": n, "title": title, "ms": ms(), "ok": x["facts"] > 0, "done": final,
                  "finding": f"{x['asked']:,} lookup{'s' * (x['asked'] != 1)}, {x['facts']:,} fact{'s' * (x['facts'] != 1)} found."
                             + (f" From {', '.join(files)}." if files else ""),
                  "samples": x["samples"], "files": [{"name": f, "url": ask.file_url(f)} for f in files], "definitions": x["defs"],
                  "note": x["note"]})

    def watch(s, p, o, fact):
        nonlocal last
        now = time.perf_counter()
        if now - began > SPARQL_SECONDS:
            raise Problem(f"Stopped after {SPARQL_SECONDS} seconds. Add a more specific condition or put the narrowest one first.")
        side = lambda v: "any" if v is None else term(v) if v in fixed else "each"
        key = (side(s), term(p) if p is not None else None, side(o))
        x = seen.get(key)
        if x is None:
            cls = str(o).replace(str(S), "") if p == RDF.type and o is not None and str(o).startswith(str(S)) else None
            x = seen[key] = {"asked": 0, "facts": 0, "samples": [], "files": set(), "changed": True, "note": "",
                             "defs": [described(cls)] if cls and class_chain(cls) else []}
        x["changed"] = True
        if fact is None:
            x["asked"] += 1
        else:
            x["facts"] += 1
            if len(x["samples"]) < 5:
                x["samples"].append([cell(d, v) for v in fact])
            if fact in d.origin:
                x["files"].add(d.origin[fact])
        if now - last > 0.25:
            last = now
            report()

    fixed = set()

    def collect(node):
        if isinstance(node, dict):
            for v in node.values():
                collect(v)
        elif isinstance(node, (list, tuple, set)):
            for v in node:
                collect(v)
        elif isinstance(node, (URIRef, Literal)):
            fixed.add(node)
    collect(prepared.algebra)

    with query_lock:
        d.g.watch, began = watch, time.perf_counter()
        try:
            result = d.g.query(prepared)
            if result.type == "ASK":
                columns, rows, more = ["answer"], [[{"text": "yes" if result.askAnswer else "no"}]], False
            else:
                columns, rows, more = [str(v) for v in result.vars], [], False
                for row in result:
                    if len(rows) == SPARQL_ROWS:
                        more = True
                        break
                    rows.append([cell(d, v) for v in row])
        finally:
            d.g.watch = None
    warnings = []
    for (s, p, o), x in seen.items():
        if p and p != "rdf:type" and not x["facts"] and s == "any" and o == "any":
            x["note"] = f"No fact anywhere uses {p}. Check the spelling."
    for u in sorted(fixed):
        if isinstance(u, URIRef) and str(u).startswith(str(S)) and (None, u, None) not in d.g and (None, None, u) not in d.g and (u, None, None) not in d.g:
            warnings.append(f"{term(u)} does not appear anywhere in the data. Check the spelling.")
    report(final=True)
    if more:
        warnings.append(f"Showing the first {SPARQL_ROWS} rows only.")
    send({"type": "answer", "verdict": "TABLE", "headline": f"{len(rows)}{'+' if more else ''} row{'s' * (len(rows) != 1)}",
          "reason": f"Took {ms():,.0f} ms.", "columns": columns, "rows": rows, "records": [], "rules": [], "warnings": warnings})


# ---------- reported problems ----------

def load_issues():
    return json.loads(ISSUES.read_text(encoding="utf-8")) if ISSUES.exists() else []


def change_issues(edit):
    with issue_lock:
        items = edit(load_issues())
        tmp = ISSUES.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(ISSUES)
        return items


def new_issue(body):
    keep = {k: str(body.get(k) or "")[:4000] for k in ("type", "note", "mode", "query", "about", "record", "verdict")}
    if not keep["note"].strip():
        raise Problem("Describe what looks wrong.")
    issue = {"id": uuid.uuid4().hex[:8], "status": "open", "created": datetime.now().isoformat(timespec="minutes"),
             "snapshot": DATA.snapshot, **keep}
    return change_issues(lambda items: [issue] + items)


def update_issue(body):
    if body.get("status") not in ("open", "resolved", "deleted"):
        raise Problem("Unknown status.")
    def edit(items):
        if body["status"] == "deleted":
            return [i for i in items if i["id"] != body.get("id")]
        return [{**i, "status": body["status"]} if i["id"] == body.get("id") else i for i in items]
    return change_issues(edit)


# ---------- web server ----------

DATA = None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def allowed(self):
        """Only answer pages opened as localhost, so other websites cannot reach this server."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        origin = self.headers.get("Origin")
        return host in ("localhost", "127.0.0.1") and (not origin or origin == f"http://{self.headers.get('Host')}")

    def reply(self, body, kind="application/json", status=200):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self.allowed():
            return self.reply({"error": "Open this page as http://localhost"}, status=403)
        path = self.path.split("?")[0]
        if path == "/":
            return self.reply(PAGE, "text/html")
        if path == "/api/start":
            examples = {f.stem.replace("_", " ").capitalize(): f.read_text(encoding="utf-8") for f in sorted((HERE / "queries").glob("*.rq"))}
            return self.reply({"snapshot": DATA.snapshot, "people": len(DATA.names), "facts": len(DATA.g), "sparql": examples, "issues": load_issues()})
        if path.startswith("/api/record/"):
            rid = path.rsplit("/", 1)[-1]
            try:
                facts = [{"property": p, "value": v, "name": n} for p, v, n in ask.facts_of(DATA, rid)]
                return self.reply({"id": rid, "url": ask.source_page(rid), "facts": facts})
            except Problem as p:
                return self.reply({"error": p.message}, status=404)
        self.reply({"error": "Not found"}, status=404)

    def do_POST(self):
        if not self.allowed() or not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self.reply({"error": "Not allowed"}, status=403)
        size = int(self.headers.get("Content-Length") or 0)
        if size > 100_000:
            return self.reply({"error": "Too long"}, status=413)
        try:
            body = json.loads(self.rfile.read(size))
        except ValueError:
            return self.reply({"error": "Bad request"}, status=400)
        if self.path == "/api/run":
            return self.run(body)
        try:
            if self.path == "/api/issues":
                return self.reply(new_issue(body))
            if self.path == "/api/issues/update":
                return self.reply(update_issue(body))
            if self.path == "/api/ontology":
                file = str(body.get("file"))
                if file == "mapping.ttl" or not re.fullmatch(r"[a-z-]+\.ttl", file) or not ask.ontology_path(file).exists():
                    raise Problem("That is not one of Parliament's files.")
                return self.reply({"same": ask.compare_ontology(file)})
            if self.path == "/api/type":
                return self.reply(ask.live_type(str(body.get("name"))))
            if self.path == "/api/live":
                return self.reply({"changed": ask.compare_live(DATA, str(body.get("id")))})
        except Problem as p:
            return self.reply({"error": p.message}, status=400)
        except Exception as e:
            return self.reply({"error": f"Could not reach Parliament's service ({type(e).__name__})."}, status=502)
        self.reply({"error": "Not found"}, status=404)

    def run(self, body):
        """Send each step as one line of JSON the moment it happens."""
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        def send(event):
            self.wfile.write((json.dumps(event) + "\n").encode())
            self.wfile.flush()
        try:
            text = str(body.get("query") or "").strip()
            if not text:
                raise Problem("Type a question first.")
            (run_sparql if body.get("mode") == "sparql" else run_question)(DATA, text, send)
        except Problem as p:
            send({"type": "problem", "message": p.message.split("\n")[0],
                  "people": [{"id": i, "name": n, "first": f} for i, n, f in p.people[:60]]})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            send({"type": "problem", "message": f"Something went wrong: {type(e).__name__}: {e}", "people": []})


# Read once, so that after an update a running copy never serves a newer page than its own code.
PAGE = (HERE / "web/index.html").read_bytes()


class Server(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"     # on Windows, True would let two copies share one port


def main():
    global DATA
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    a = ap.parse_args()
    try:
        server = Server(("127.0.0.1", a.port), Handler)
    except OSError:
        sys.exit(f"Port {a.port} is already in use, probably by another copy of this app.\n"
                 f"Close its window or press Ctrl+C there, or run: python app.py --port {a.port + 1}")
    print("Loading the data (about 10 seconds)...", flush=True)
    DATA = Data()
    url = f"http://localhost:{a.port}"
    print(f"Ready: {url}\nPress Ctrl+C to stop.", flush=True)
    if not a.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
