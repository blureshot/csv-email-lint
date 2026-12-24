# csv-email-lint

A GitHub Action and a small Python script that check the email column of CSV contact files before they reach a CRM or a mailing tool. It catches the problems you can see in the file itself:

- **syntax**: addresses that cannot be delivered as written, such as `dan..ford@fordauto.com` or `finn@hale-legal`
- **duplicate**: the same address twice, ignoring case and spaces (optionally `name+tag@` and Gmail dots)
- **disposable**: domains of well known temporary inbox services such as mailinator.com or yopmail.com
- **role**: shared mailboxes such as `info@`, `noreply@`, `support@`, `sales@`
- **typo**: misspelled big provider domains such as `gmial.com` or `hotmail.con`
- **empty**: rows with no email

It makes no DNS or SMTP connections and sends nothing anywhere. One file, Python standard library only.

## GitHub Action

Fail a pull request that adds bad rows to a contact list:

```yaml
name: csv-email-lint
on:
  pull_request:
    paths: ["contacts/**.csv"]
jobs:
  lint:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: blureshot/csv-email-lint@v1
        with:
          files: contacts/
```

Each problem is shown as an annotation on the CSV line in the pull request, and a summary table is added to the job page. The same workflow is in [examples/csv-email-lint.yml](examples/csv-email-lint.yml).

| Input | Default | Meaning |
|---|---|---|
| `files` | required | CSV files, folders or glob patterns, separated by new lines or commas |
| `column` | detected | Email column name or 1 based number. Several separated by commas |
| `fail-on` | `syntax,duplicate,disposable` | Checks that fail the job. The rest are shown as warnings. `all` or `none` also work |
| `disposable-file` | | Your own list of disposable domains, one per line, added to the built-in one |
| `allow-role` | | Role local parts that are fine for your list, for example `sales,support` |
| `fold-plus` | `false` | Count `name+tag@` as a duplicate of `name@` |
| `fold-gmail-dots` | `false` | Count `f.last@gmail.com` as a duplicate of `flast@gmail.com` |

Outputs: `failing` (issues in the `fail-on` checks) and `counts` (JSON with the number of issues per check).

## Command line

```
python3 csv_email_lint.py examples/contacts.csv
```

```
examples/contacts.csv: 11 rows, 10 addresses, 8 issue(s)
  line 4  duplicate  error    ben@carterroofing.com  (duplicate of line 3)
  line 5  typo       warning  chloe.diaz@gmial.com  (domain looks like a typo of gmail.com)
  line 6  syntax     error    dan..ford@fordauto.com  (invalid characters or dots in local part)
  line 7  role       warning  info@greenclinic.com  (role address (info@))
  line 8  disposable error    eva.gray@mailinator.com  (disposable email domain mailinator.com)
  line 9  syntax     error    finn@hale-legal  (domain has no dot)
  line 10  empty      warning    (empty email cell)
  line 12  role       warning  noreply@shop.example.org  (role address (noreply@))

4 issue(s) fail the check (disposable, duplicate, syntax)
```

Line numbers are lines in the file, so a quoted cell that spans two lines is counted correctly. The exit code is 1 when a `fail-on` check has issues, 2 for a missing file or column, 0 otherwise. The options match the action inputs (`--column`, `--fail-on`, `--disposable-file`, `--allow-role`, `--fold-plus`, `--fold-gmail-dots`), and `--json` prints a full report.

Comma, semicolon, tab and pipe delimiters are detected, a UTF-8 byte order mark is ignored, and `mailto:` or `<...>` around an address is stripped. The email column is found by header name (`email`, `e-mail`, `Work Email` and similar).

## What it does not check

A clean result here means the file is well formed, not that the mailboxes exist. An address can pass every check and still bounce, because the domain has no mail server, the mailbox was closed, or the domain accepts everything (catch-all). Finding that out needs DNS lookups and a conversation with the receiving mail server, which this tool deliberately does not do.

The built-in disposable list is short (`DISPOSABLE_DOMAINS` in the script, about 60 domains) and covers the services you meet most often. New temporary inbox domains appear every week, so add your own with `disposable-file`.

## Tests

```
python3 -m unittest -v
```

## About

We build [VeriBulk](https://veribulk.com/?utm_source=github&utm_campaign=csv-email-lint), a bulk email verification service with a REST API. It runs the mailbox and catch-all checks this action leaves out, and its free disposable email checker uses a list of 752 temporary inbox domains. A common setup is this action on every pull request to keep the file tidy, and a verification pass before the list is used for sending.

MIT license.
