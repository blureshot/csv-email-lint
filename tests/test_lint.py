import io
import json
import os
import tempfile
import unittest

import csv_email_lint as lint

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(os.path.dirname(HERE), "examples", "contacts.csv")


def write(tmp, name, text):
    path = os.path.join(tmp, name)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    return path


class SyntaxTests(unittest.TestCase):
    def test_valid(self):
        for address in ("ana@lopezbakery.com", "o'brien@example.ie", "first.last+tag@sub.example.co.uk",
                        "x@xn--bcher-kva.example", "user@münchen.de"):
            self.assertIsNone(lint.syntax_error(address), address)

    def test_invalid(self):
        cases = {
            "plainaddress": "needs exactly one @",
            "a@b@c.com": "needs exactly one @",
            "@example.com": "empty local part",
            "dan..ford@x.com": "invalid characters or dots in local part",
            ".dan@x.com": "invalid characters or dots in local part",
            "dan @x.com": "invalid characters or dots in local part",
            "finn@hale-legal": "domain has no dot",
            "a@-bad.com": "invalid domain label",
            "a@x.c0m": "invalid top level domain",
            "a@x.c": "invalid top level domain",
            ("x" * 65) + "@x.com": "local part longer than 64 characters",
        }
        for address, reason in cases.items():
            self.assertEqual(lint.syntax_error(address), reason, address)


class HelperTests(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(lint.normalize(" Ben@Carter.COM. "), "ben@carter.com")
        self.assertEqual(lint.normalize("a+x@y.com", fold_plus=True), "a@y.com")
        self.assertEqual(lint.normalize("F.Last@googlemail.com", fold_gmail_dots=True), "flast@gmail.com")
        self.assertEqual(lint.normalize("f.last@example.com", fold_gmail_dots=True), "f.last@example.com")

    def test_subdomain_of_disposable(self):
        self.assertTrue(lint.domain_in("eu.mailinator.com", lint.DISPOSABLE_DOMAINS))
        self.assertFalse(lint.domain_in("notmailinator.com", lint.DISPOSABLE_DOMAINS))

    def test_columns(self):
        self.assertEqual(lint.find_columns(["Name", "Work Email", "Phone"]), [1])
        self.assertEqual(lint.find_columns(["email", "backup email"]), [0])
        self.assertEqual(lint.find_columns(["a", "b"], ["2"]), [1])
        with self.assertRaises(ValueError):
            lint.find_columns(["name", "phone"])

    def test_parse_list(self):
        self.assertEqual(lint.parse_list("none", lint.CHECKS), set())
        self.assertEqual(lint.parse_list("all", lint.CHECKS), set(lint.CHECKS))
        with self.assertRaises(ValueError):
            lint.parse_list("smtp", lint.CHECKS)


class SampleTests(unittest.TestCase):
    def test_sample_findings(self):
        result = lint.lint_file(SAMPLE)
        found = sorted((i["line"], i["check"]) for i in result["issues"])
        self.assertEqual(found, [(4, "duplicate"), (5, "typo"), (6, "syntax"), (7, "role"),
                                 (8, "disposable"), (9, "syntax"), (10, "empty"), (12, "role")])
        self.assertEqual((result["rows"], result["addresses"]), (11, 10))

    def test_exit_codes(self):
        self.assertEqual(lint.main([SAMPLE], out=io.StringIO()), 1)
        self.assertEqual(lint.main([SAMPLE, "--fail-on", "none"], out=io.StringIO()), 0)
        self.assertEqual(lint.main([SAMPLE, "--fail-on", "role"], out=io.StringIO()), 1)
        self.assertEqual(lint.main([SAMPLE, "--fail-on", "role", "--allow-role", "info,noreply"],
                                   out=io.StringIO()), 0)
        self.assertEqual(lint.main(["missing.csv"], out=io.StringIO()), 2)


class FileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_semicolon_bom_quotes_and_multiline(self):
        path = write(self.tmp.name, "eu.csv", '\ufeffName;E-mail\n"Smith; John";<john@example.de>\n'
                                              '"Two\nlines";mailto:JOHN@example.de\n')
        result = lint.lint_file(path)
        self.assertEqual([(i["line"], i["check"]) for i in result["issues"]], [(4, "duplicate")])

    def test_extra_disposable_file_and_folding(self):
        csv_path = write(self.tmp.name, "a.csv", "email\nann@burner.example\nbob+1@x.com\nbob@x.com\n")
        domains = write(self.tmp.name, "d.txt", "# ours\nburner.example\n")
        out = io.StringIO()
        code = lint.main([csv_path, "--disposable-file", domains, "--fold-plus", "--json"], out=out)
        report = json.loads(out.getvalue())
        self.assertEqual(code, 1)
        self.assertEqual(sorted(i["check"] for i in report["files"][0]["issues"]), ["disposable", "duplicate"])

    def test_folder_annotations_and_outputs(self):
        os.makedirs(os.path.join(self.tmp.name, "lists"))
        write(self.tmp.name, "lists/one.csv", "email\nok@example.com\nbad@@example.com\n")
        write(self.tmp.name, "lists/notes.txt", "ignore")
        env = {"GITHUB_ACTIONS": "true", "GITHUB_OUTPUT": os.path.join(self.tmp.name, "out"),
               "GITHUB_STEP_SUMMARY": os.path.join(self.tmp.name, "sum")}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        out = io.StringIO()
        try:
            code = lint.main([os.path.join(self.tmp.name, "lists")], out=out)
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.assertEqual(code, 1)
        self.assertIn(",line=3,title=email syntax::bad@@example.com: needs exactly one @", out.getvalue())
        self.assertTrue(out.getvalue().splitlines()[1].startswith("::error file="))
        with open(env["GITHUB_OUTPUT"]) as fh:
            self.assertIn("failing=1", fh.read())
        with open(env["GITHUB_STEP_SUMMARY"]) as fh:
            self.assertIn("| 2 | 2 | **1** |", fh.read())

    def test_empty_file(self):
        path = write(self.tmp.name, "empty.csv", "")
        self.assertEqual(lint.lint_file(path)["rows"], 0)


if __name__ == "__main__":
    unittest.main()
