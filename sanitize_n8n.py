#!/usr/bin/env python3
"""
sanitize_n8n.py — strip secrets from n8n workflow exports before committing.

Usage:
    python3 sanitize_n8n.py input.json [-o output.json]
    python3 sanitize_n8n.py *.json --in-place

Removes / replaces:
  - credential IDs and names
  - workflow id, versionId, meta.instanceId, tags
  - webhookId fields (UUID-shaped)
  - values listed in SECRETS below (edit before first run)

Then verifies the output contains none of them and exits non-zero if it does.
"""

import argparse, json, re, sys, os

# ---------------------------------------------------------------------------
# EDIT THIS before your first run. Left side = your real value, right side =
# the placeholder that ends up in the public file.
# ---------------------------------------------------------------------------
SECRETS = {
    # "1uqW29yFRyz8tYOLNSqDEpMlSfAAt1cmo": "REPLACE_WITH_YOUR_DRIVE_FOLDER_ID",
    # "you@example.com":                   "REPLACE_WITH_YOUR_EMAIL",
    # "Label_1234567890":                  "REPLACE_WITH_LABEL_ID_INBOX",
}

# Anything matching these gets flagged even if you forgot to list it above.
DANGER_PATTERNS = [
    (re.compile(r'[\w.+-]+@[\w-]+\.[\w.]+'),                  'adres e-mail'),
    (re.compile(r'Label_\d{10,}'),                            'ID etykiety Gmail'),
    (re.compile(r'\b1[A-Za-z0-9_-]{25,}\b'),                  'ID pliku/folderu Google Drive'),
    (re.compile(r'[0-9a-f]{40,}@group\.calendar\.google\.com'), 'ID kalendarza Google'),
    (re.compile(r'sk-[A-Za-z0-9_-]{10,}'),                    'klucz API OpenAI'),
    (re.compile(r'https://[a-z0-9]{20}\.supabase\.co'),        'URL projektu Supabase'),
    (re.compile(r'\bBearer\s+[A-Za-z0-9._-]{10,}'),           'token Bearer'),
    (re.compile(r'https?://[^"\s]*/webhook/[^"\s]+'),           'URL webhooka n8n'),
]

UUID_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
PLACEHOLDER_RE = re.compile(r'REPLACE_WITH_[A-Z_]+')
# n8n node/condition ids are UUID fragments and are not secrets — don't flag them.
UUID_FRAGMENT_RE = re.compile(r'-[0-9a-f]{4}-')


def sanitize(wf, report):
    for key in ('id', 'versionId'):
        if key in wf:
            report.append(f'usunięto top-level "{key}"')
            del wf[key]
    if isinstance(wf.get('meta'), dict) and 'instanceId' in wf['meta']:
        report.append('usunięto meta.instanceId')
        del wf['meta']['instanceId']
    if 'tags' in wf:
        report.append('usunięto tags')
        del wf['tags']

    def walk(obj, path=''):
        if isinstance(obj, dict):
            for k in list(obj.keys()):
                v, p = obj[k], (f'{path}.{k}' if path else k)

                if k == 'credentials' and isinstance(v, dict):
                    for cname, cval in v.items():
                        if isinstance(cval, dict):
                            report.append(f'wyczyszczono credentials {cname} w {path}')
                            cval.pop('id', None)
                            cval['name'] = 'REPLACE_WITH_YOUR_CREDENTIAL'
                    continue

                if k == 'webhookId' and isinstance(v, str) and UUID_RE.match(v):
                    report.append(f'usunięto {p}')
                    del obj[k]
                    continue

                if k == 'path' and isinstance(v, str) and UUID_RE.match(v):
                    report.append(f'zastąpiono {p} (ścieżka webhooka)')
                    obj[k] = 'REPLACE_WITH_YOUR_WEBHOOK_PATH'
                    continue

                if k == 'cachedResultUrl':
                    report.append(f'usunięto {p}')
                    del obj[k]
                    continue

                if isinstance(v, str):
                    for old, new in SECRETS.items():
                        if old in v:
                            report.append(f'zastąpiono wartość z SECRETS w {p}')
                            v = v.replace(old, new)
                    obj[k] = v
                elif isinstance(v, list) and v and all(isinstance(x, str) for x in v):
                    out = []
                    for x in v:
                        for old, new in SECRETS.items():
                            if old in x:
                                report.append(f'zastąpiono wartość z SECRETS w {p} (lista)')
                                x = x.replace(old, new)
                        out.append(x)
                    obj[k] = out
                else:
                    walk(v, p)
        elif isinstance(obj, list):
            for i, item in enumerate(obj):
                walk(item, f'{path}[{i}]')

    walk(wf)
    return wf


def verify(raw):
    """Return a list of (label, sample) still present in the sanitized text."""
    findings = []
    for old in SECRETS:
        if old in raw:
            findings.append(('wartość z SECRETS nie została podmieniona', old[:24]))
    for rx, label in DANGER_PATTERNS:
        for m in set(rx.findall(raw)):
            if PLACEHOLDER_RE.search(m):
                continue
            if label.startswith('ID pliku') and UUID_FRAGMENT_RE.search(m):
                continue  # n8n internal node id, not a Drive ID
            findings.append((label, m[:48]))
    return findings


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('files', nargs='+')
    ap.add_argument('-o', '--output')
    ap.add_argument('--in-place', action='store_true')
    args = ap.parse_args()

    if args.output and len(args.files) > 1:
        sys.exit('-o działa tylko z jednym plikiem wejściowym')

    failed = False
    for path in args.files:
        wf = json.load(open(path, encoding='utf-8'))
        report = []
        wf = sanitize(wf, report)

        if args.in_place:
            out = path
        elif args.output:
            out = args.output
        else:
            base, ext = os.path.splitext(path)
            out = f'{base}.sanitized{ext}'

        json.dump(wf, open(out, 'w', encoding='utf-8'), indent=2, ensure_ascii=False)
        raw = open(out, encoding='utf-8').read()
        findings = verify(raw)

        print(f'\n=== {os.path.basename(path)} -> {os.path.basename(out)} ===')
        for r in report:
            print('  -', r)
        if findings:
            failed = True
            print('  !! NIE COMMITUJ — pozostały wrażliwe wartości:')
            for label, sample in findings:
                print(f'     • {label}: {sample}')
            print('     Dodaj je do SECRETS na górze skryptu i uruchom ponownie.')
        else:
            print('  OK — czysto.')

    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
