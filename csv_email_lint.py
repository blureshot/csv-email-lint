#!/usr/bin/env python3
"""Lint email addresses in CSV files: syntax, duplicates, disposable domains, role addresses.

Standard library only. No DNS or SMTP connections are made.
"""

import argparse
import csv
import glob
import io
import json
import os
import re
import sys

__version__ = "1.0.0"

CHECKS = ("syntax", "duplicate", "disposable", "role", "typo", "empty")
DEFAULT_FAIL = ("syntax", "duplicate", "disposable")

ROLE_LOCALS = frozenset("""
abuse accounting accounts admin administrator billing careers contact contactus customercare
customerservice dev devnull do-not-reply donotreply enquiries feedback finance hello help helpdesk
hostmaster hr info inquiries invoice invoices it jobs legal mail mailer-daemon marketing media
newsletter no-reply noreply notifications office orders postmaster press privacy recruiting
sales security service support team test webmaster
""".split())

# Domains of well known temporary inbox services. Extend with --disposable-file.
DISPOSABLE_DOMAINS = frozenset("""
10minutemail.com 10minutemail.net 20minutemail.com binkmail.com bobmail.info
burnermail.io chammy.info deadaddress.com discard.email dispostable.com dropmail.me emailondeck.com
fakeinbox.com fakemail.net getairmail.com getnada.com guerrillamail.biz guerrillamail.com
guerrillamail.de guerrillamail.info guerrillamail.net guerrillamail.org guerrillamailblock.com
grr.la harakirimail.com incognitomail.org jetable.org mailcatch.com maildrop.cc
mailinator.com mailinator.net mailnesia.com mailnull.com mailsac.com mintemail.com mohmal.com
moakt.com mytemp.email mytrashmail.com pokemail.net sharklasers.com spam4.me
spambox.us spamgourmet.com temp-mail.io temp-mail.org tempail.com tempinbox.com
tempmail.net tempmailo.com tempr.email throwawaymail.com trash-mail.com trashmail.com
trashmail.de trashmail.net yopmail.com yopmail.fr yopmail.net
""".split())

# Misspellings of large mailbox providers that are almost never real.
TYPO_DOMAINS = {
    "gamil.com": "gmail.com", "gmai.com": "gmail.com", "gmial.com": "gmail.com", "gmal.com": "gmail.com",
    "gmail.co": "gmail.com", "gmail.con": "gmail.com", "gmail.cm": "gmail.com", "gmail.om": "gmail.com",
    "gmaill.com": "gmail.com", "gnail.com": "gmail.com", "gmail.comm": "gmail.com",
    "hotmai.com": "hotmail.com", "hotmial.com": "hotmail.com", "hotmal.com": "hotmail.com",
    "hotmail.co": "hotmail.com", "hotmail.con": "hotmail.com", "hotmil.com": "hotmail.com",
    "yaho.com": "yahoo.com", "yahooo.com": "yahoo.com", "yahoo.co": "yahoo.com", "yahoo.con": "yahoo.com",
    "yhoo.com": "yahoo.com", "outlok.com": "outlook.com", "outlook.co": "outlook.com",
    "outlook.con": "outlook.com", "iclod.com": "icloud.com", "icloud.co": "icloud.com",
    "icloud.con": "icloud.com", "aol.co": "aol.com", "aol.con": "aol.com",
}

_ATOM = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
LOCAL_RE = re.compile(r"^%s(?:\.%s)*$" % (_ATOM, _ATOM))
LABEL_RE = re.compile(r"^(?!-)[A-Za-z0-9-]{1,63}(?<!-)$")
TLD_RE = re.compile(r"^(?:[A-Za-z]{2,63}|xn--[A-Za-z0-9-]{1,59})$")


def syntax_error(address):
    """Return a short reason when the address is not a plain, sendable address, else None."""
    if address.count("@") != 1:
        return "needs exactly one @"
    local, domain = address.rsplit("@", 1)
    if not local:
        return "empty local part"
    if len(local) > 64:
        return "local part longer than 64 characters"
    if not LOCAL_RE.match(local):
        return "invalid characters or dots in local part"
    if not domain:
        return "empty domain"
    try:
        ascii_domain = domain.encode("idna").decode("ascii")
    except UnicodeError:
        return "invalid international domain"
    if len(ascii_domain) > 253:
        return "domain longer than 253 characters"
    labels = ascii_domain.split(".")
    if len(labels) < 2:
        return "domain has no dot"
    if not all(LABEL_RE.match(label) for label in labels):
        return "invalid domain label"
    if not TLD_RE.match(labels[-1]):
        return "invalid top level domain"
    if len(local) + 1 + len(ascii_domain) > 254:
        return "address longer than 254 characters"
    return None


def normalize(address, fold_plus=False, fold_gmail_dots=False):
    local, _, domain = address.strip().rpartition("@")
    local = local.lower()
    domain = domain.lower().rstrip(".")
    if fold_plus:
        local = local.split("+", 1)[0]
    if fold_gmail_dots and domain in ("gmail.com", "googlemail.com"):
        local = local.replace(".", "")
        domain = "gmail.com"
    return "%s@%s" % (local, domain)


def domain_in(domain, domains):
    labels = domain.split(".")
    return any(".".join(labels[i:]) in domains for i in range(len(labels) - 1))


def read_domain_file(path):
    domains = set()
    with open(path, encoding="utf-8-sig") as fh:
        for line in fh:
            line = line.split("#", 1)[0].strip().lower()
            if line:
                domains.add(line.lstrip("@").rstrip("."))
    return domains


def find_columns(header, wanted=None):
    lower = [h.strip().lower() for h in header]
    if wanted:
        cols = []
        for name in wanted:
            name_l = name.strip().lower()
            if name_l.isdigit():
                cols.append(int(name_l) - 1)
            elif name_l in lower:
                cols.append(lower.index(name_l))
            else:
                raise ValueError("column %r not found in header %s" % (name, header))
        return cols
    cols = [i for i, h in enumerate(lower) if h in ("email", "e-mail", "email address", "mail", "emails")]
    if not cols:
        cols = [i for i, h in enumerate(lower) if "email" in h or "e-mail" in h]
    if not cols:
        raise ValueError("no email column found in header %s, pass --column" % header)
    return cols


def lint_file(path, columns=None, disposable=DISPOSABLE_DOMAINS, fold_plus=False, fold_gmail_dots=False,
              delimiter=None, allow_roles=()):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        text = fh.read()
    if delimiter is None:
        try:
            delimiter = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    try:
        header = next(reader)
    except StopIteration:
        return {"file": path, "rows": 0, "addresses": 0, "issues": []}
    cols = find_columns(header, columns)
    issues = []
    seen = {}
    rows = addresses = 0
    for record in reader:
        line = reader.line_num
        if not any(cell.strip() for cell in record):
            continue
        rows += 1
        for col in cols:
            column = header[col] if col < len(header) else str(col + 1)
            raw = record[col].strip() if col < len(record) else ""
            if raw.lower().startswith("mailto:"):
                raw = raw[7:]
            if raw.startswith("<") and raw.endswith(">"):
                raw = raw[1:-1].strip()

            def add(check, message, value=raw):
                issues.append({"file": path, "line": line, "column": column, "value": value,
                               "check": check, "message": message})

            if not raw:
                add("empty", "empty email cell")
                continue
            addresses += 1
            reason = syntax_error(raw)
            if reason:
                add("syntax", reason)
                continue
            key = normalize(raw, fold_plus, fold_gmail_dots)
            if key in seen:
                add("duplicate", "duplicate of line %d" % seen[key])
            else:
                seen[key] = line
            local, domain = key.rsplit("@", 1)
            if domain in TYPO_DOMAINS:
                add("typo", "domain looks like a typo of %s" % TYPO_DOMAINS[domain])
            if domain_in(domain, disposable):
                add("disposable", "disposable email domain %s" % domain)
            base = local.split("+", 1)[0]
            if base in ROLE_LOCALS and base not in allow_roles:
                add("role", "role address (%s@)" % base)
    return {"file": path, "rows": rows, "addresses": addresses, "issues": issues}


def collect(patterns):
    files = []
    for pattern in patterns:
        for part in re.split(r"[\n,]+", pattern):
            part = part.strip()
            if not part:
                continue
            matches = sorted(glob.glob(part, recursive=True)) if glob.has_magic(part) else [part]
            for match in matches:
                if os.path.isdir(match):
                    for root, dirs, names in os.walk(match):
                        dirs.sort()
                        files += [os.path.join(root, n) for n in sorted(names) if n.lower().endswith((".csv", ".tsv"))]
                elif match not in files:
                    files.append(match)
    return list(dict.fromkeys(files))


def parse_list(text, allowed):
    items = [x.strip().lower() for x in re.split(r"[,\s]+", text or "") if x.strip()]
    if items == ["none"]:
        return set()
    if items == ["all"]:
        return set(allowed)
    unknown = [x for x in items if x not in allowed]
    if unknown:
        raise ValueError("unknown check %s, use: %s" % (", ".join(unknown), ", ".join(allowed)))
    return set(items)


def summary_table(results, fail_on):
    lines = ["| File | Rows | Addresses | " + " | ".join(CHECKS) + " |",
             "|---|---:|---:|" + "---:|" * len(CHECKS)]
    for r in results:
        counts = [sum(1 for i in r["issues"] if i["check"] == c) for c in CHECKS]
        cells = ["**%d**" % n if (n and c in fail_on) else str(n) for n, c in zip(counts, CHECKS)]
        lines.append("| %s | %d | %d | %s |" % (r["file"], r["rows"], r["addresses"], " | ".join(cells)))
    return "\n".join(lines)


def _escape(text):
    return str(text).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_prop(text):
    return _escape(text).replace(":", "%3A").replace(",", "%2C")


def build_parser():
    p = argparse.ArgumentParser(prog="csv-email-lint",
                                description="Check email columns in CSV files for syntax errors, duplicates, "
                                            "disposable domains and role addresses. No network access.")
    p.add_argument("paths", nargs="*", help="CSV files, folders or glob patterns")
    p.add_argument("-c", "--column", action="append", help="email column name or 1 based number (repeatable)")
    p.add_argument("--fail-on", default=",".join(DEFAULT_FAIL),
                   help="checks that fail the run: %s, all or none (default %s)" % (", ".join(CHECKS), ",".join(DEFAULT_FAIL)))
    p.add_argument("--disposable-file", action="append", default=[], help="extra disposable domains, one per line")
    p.add_argument("--allow-role", default="", help="role local parts to accept, for example sales,support")
    p.add_argument("--fold-plus", action="store_true", help="treat name+tag@ and name@ as duplicates")
    p.add_argument("--fold-gmail-dots", action="store_true", help="treat f.last@gmail.com and flast@gmail.com as duplicates")
    p.add_argument("--delimiter", help="CSV delimiter, detected by default")
    p.add_argument("--json", action="store_true", help="print a JSON report")
    p.add_argument("--max-lines", type=int, default=200, help="issues to print per file, default 200")
    p.add_argument("--version", action="version", version="%(prog)s " + __version__)
    return p


def main(argv=None, out=None):
    out = out or sys.stdout
    args = build_parser().parse_args(argv)
    try:
        fail_on = parse_list(args.fail_on, CHECKS)
        disposable = set(DISPOSABLE_DOMAINS)
        for path in args.disposable_file:
            disposable |= read_domain_file(path)
        allow_roles = {x.strip().lower().rstrip("@") for x in args.allow_role.split(",") if x.strip()}
        patterns = list(args.paths) + ([os.environ["CSV_EMAIL_LINT_FILES"]] if os.environ.get("CSV_EMAIL_LINT_FILES") else [])
        files = collect(patterns)
        if not files:
            raise ValueError("no CSV files given")
        results = [lint_file(f, args.column, disposable, args.fold_plus, args.fold_gmail_dots,
                             args.delimiter, allow_roles) for f in files]
    except (ValueError, OSError, UnicodeDecodeError, csv.Error) as exc:
        print("csv-email-lint: %s" % exc, file=sys.stderr)
        return 2
    failing = [i for r in results for i in r["issues"] if i["check"] in fail_on]
    in_actions = os.environ.get("GITHUB_ACTIONS") == "true"
    if args.json:
        print(json.dumps({"fail_on": sorted(fail_on), "files": results, "failing": len(failing)}, indent=2), file=out)
    else:
        for r in results:
            print("%s: %d rows, %d addresses, %d issue(s)" % (r["file"], r["rows"], r["addresses"], len(r["issues"])), file=out)
            for issue in r["issues"][:args.max_lines]:
                level = "error" if issue["check"] in fail_on else "warning"
                if in_actions:
                    text = "%s: %s" % (issue["value"], issue["message"]) if issue["value"] else issue["message"]
                    print("::%s file=%s,line=%d,title=%s::%s" % (
                        level, _escape_prop(issue["file"]), issue["line"], _escape_prop("email " + issue["check"]),
                        _escape(text)), file=out)
                else:
                    print("  line %d  %-10s %-8s %s  (%s)" % (issue["line"], issue["check"], level,
                                                              issue["value"], issue["message"]), file=out)
            if len(r["issues"]) > args.max_lines:
                print("  ... %d more, see --json" % (len(r["issues"]) - args.max_lines), file=out)
        print("\n%d issue(s) fail the check (%s)" % (len(failing), ", ".join(sorted(fail_on)) or "none"), file=out)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write("### CSV email lint\n\n%s\n\nFailing checks in bold: %s.\n\n" % (
                summary_table(results, fail_on), ", ".join(sorted(fail_on)) or "none"))
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        counts = {c: sum(1 for r in results for i in r["issues"] if i["check"] == c) for c in CHECKS}
        with open(output, "a", encoding="utf-8") as fh:
            fh.write("failing=%d\n" % len(failing))
            fh.write("counts=%s\n" % json.dumps(counts))
    return 1 if failing else 0


if __name__ == "__main__":
    sys.exit(main())
