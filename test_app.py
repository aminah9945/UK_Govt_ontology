"""Reading questions and streaming steps. Run: python3 -m unittest"""
import unittest
import app
import ask
from ask import Problem
from test_ask import D


def run(text, mode=app.run_question):
    out = []
    mode(D, text, out.append)
    return out


class Reading(unittest.TestCase):
    def test_questions(self):
        for text, want in [
            ("Was Rishi Sunak Prime Minister on 1 January 2025?", ("check", "Rishi Sunak", "pm", "", "2025-01-01")),
            ("was Boris Johnson an MP on 2025-01-01", ("check", "Boris Johnson", "mp", "", "2025-01-01")),
            ("Is Keir Starmer a member of the House of Lords?", ("check", "Keir Starmer", "lord", "", D.snapshot)),
            ("Was Rishi Sunak in the Labour Party on January 1st, 2025?", ("check", "Rishi Sunak", "party", "Labour", "2025-01-01")),
            ("Was Rachel Reeves the Chancellor of the Exchequer on 1 Jan 2025?", ("check", "Rachel Reeves", "post", "Chancellor of the Exchequer", "2025-01-01")),
            ("Was Andy Burnham a minister on 1 June 2008?", ("check", "Andy Burnham", "government", "", "2008-06-01")),
        ]:
            with self.subTest(text):
                q = app.read_question(D, text)
                self.assertEqual((q["kind"], q["name"], q["claim"], q["value"], q["on"]), want)
        self.assertEqual(app.read_question(D, "Who was Prime Minister on 8 May 2010?")["kind"], "who")
        self.assertEqual(app.read_question(D, "Who is Andy Burnham?")["kind"], "person")
        self.assertEqual(app.read_question(D, "Show Andy Burnham")["name"], "Andy Burnham")

    def test_unclear_questions_are_refused(self):
        for text in ("Was Boris Johnson an MP in 2020?", "Was Boris Johnson an MP on 01/02/2020?", "Was Boris Johnson an MP on 31 February 2020?",
                     "hello", "Was Boris Johnson an astronaut on 1 May 2020?", "Was Smith an MP on 1 May 2020?"):
            with self.subTest(text), self.assertRaises(Problem):
                run(text)


class Links(unittest.TestCase):
    def test_every_definition_link_points_at_the_real_statement(self):
        for cls in ("SeatIncumbency", "GovernmentIncumbency", "OppositionIncumbency", "PartyMembership"):
            links = app.chain(cls)
            self.assertTrue(links)
            for x in links:
                with self.subTest(x["from"] + " > " + x["to"]):
                    first = int(x["statement"]["lines"].split()[0])
                    line = ask.ontology_path(x["file"]).read_text(encoding="utf-8").splitlines()[first - 1]
                    self.assertIn(x["from"].split("/")[-1].split(":")[-1], line)
                    self.assertIn(f"#L{first}", x["statement"]["url"])
                    self.assertIn(x["to"].split("/")[-1], x["meaning"]["url"])
                    self.assertTrue(x["meaning"]["meaning"])

    def test_quotes_on_rules_are_in_the_ontology(self):
        text = " ".join(" ".join(f.read_text(encoding="utf-8").split()) for f in (app.HERE / "ontology").glob("*.ttl"))
        for name, rule in app.rulebook().items():
            with self.subTest(name):
                quote = rule["ontology"]["quote"]
                self.assertEqual(bool(quote), rule["ontology"]["verdict"] != "silent")
                if quote:
                    self.assertIn(quote, text)
                    self.assertIn("<" + rule["ontology"]["url"].split("#")[1].rsplit("/", 1)[0] + "/>", text)

    def test_record_links_are_pages_not_names(self):
        self.assertTrue(ask.source_page("znwmHWpK").startswith("https://api.parliament.uk/query/resource.html?uri="))
        self.assertIn("ids=1423", ask.source_page("1423-seat-5"))


class Steps(unittest.TestCase):
    def test_no_answer_shows_the_rule_that_caused_it(self):
        out = run("Was Boris Johnson an MP on 1 January 2025?")
        self.assertEqual(out[-1]["verdict"], "CONTRADICTED")
        self.assertEqual([e["rule"]["id"] for e in out if e.get("fired")], ["R2"])
        self.assertEqual([e["n"] for e in out[:-1]], list(range(1, len(out))))

    def test_sparql_reports_real_lookups(self):
        for f, rows in (("chancellors", None), ("kinds_of_office", 3), ("prime_ministers", 15)):
            with self.subTest(f):
                out = run((app.HERE / f"queries/{f}.rq").read_text(encoding="utf-8"), app.run_sparql)
                self.assertTrue(any(e["type"] == "step" for e in out))
                self.assertEqual(out[-1]["warnings"], [])
                if rows:
                    self.assertEqual(len(out[-1]["rows"]), rows)
        self.assertIsNone(D.g.watch)

    def test_chancellors_query_includes_longer_titles(self):
        rows = run((app.HERE / "queries/chancellors.rq").read_text(encoding="utf-8"), app.run_sparql)[-1]["rows"]
        self.assertTrue(any("Osborne" in r[0]["text"] and r[2]["text"] >= "2015-05-08" for r in rows))
        self.assertFalse(any("Shadow" in r[1]["text"] for r in rows))

    def test_sparql_limits(self):
        for q in ("SELECT * WHERE { SERVICE <http://x.test/> { ?s ?p ?o } }", "SELECT nonsense", "CONSTRUCT WHERE { ?s ?p ?o }"):
            with self.subTest(q), self.assertRaises(Problem):
                run(q, app.run_sparql)
        self.assertEqual(len(run("SELECT ?s WHERE { ?s :partyName ?n }", app.run_sparql)[-1]["rows"]), app.SPARQL_ROWS)
        self.assertIn(":partyNam ", run("SELECT ?s WHERE { ?s :partyNam ?n }", app.run_sparql)[-1]["warnings"][0])


if __name__ == "__main__":
    unittest.main()
