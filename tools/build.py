"""Generate offline examples and verify the reviewed mobile baseline."""
import hashlib
import json
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
full = root / 'adaptive-review'
tools = root / 'tools'
template = (tools / 'ui.html.in').read_text(encoding='utf8')
examples = json.loads((tools / 'examples.json').read_text(encoding='utf8'))
if set(examples) != {'dashboard','answer-sheet','question-bank','quiz-group','flashcards'}:
    sys.exit('Missing or extra UI examples')
for name, data in examples.items():
    payload = (
        json.dumps(data, ensure_ascii=False)
        .replace('<', r'\u003c')
        .replace('>', r'\u003e')
        .replace('&', r'\u0026')
        .replace('\u2028', r'\u2028')
        .replace('\u2029', r'\u2029')
    )
    out = full / 'assets/ui' / (name + '.html')
    html = template.replace('@@DATA@@', payload)
    if '--check' in sys.argv:
        if out.read_text(encoding='utf8') != html:
            sys.exit(f'Regenerate {name} with python tools/build.py')
    else:
        out.write_text(html, encoding='utf8', newline='\n')
legacy_tpl = full / 'assets/ui/template.html.in'
bundled_tpl = full / 'assets/ui/template.html'
if '--check' in sys.argv:
    if legacy_tpl.exists():
        sys.exit('Remove stale template.html.in; use template.html')
    if not bundled_tpl.is_file() or bundled_tpl.read_text(encoding='utf8') != template:
        sys.exit('Sync template.html with python tools/build.py')
else:
    if legacy_tpl.exists():
        legacy_tpl.unlink()
    bundled_tpl.write_text(template, encoding='utf8', newline='\n')

mobile = root / 'gemini-mobile/SKILL.md'
version = (full / 'SKILL.md').read_text(encoding='utf8').split('# 随身学习与备考 · ')[1].splitlines()[0]
if version != (root / "VERSION").read_text().strip(): sys.exit("VERSION mismatch")
if mobile.read_text(encoding='utf8').count('v'+version) < 2:
    sys.exit('Update mobile description and heading')
sources = [full/'SKILL.md', full/'MOBILE.txt', mobile, *sorted((full/'references').glob('*.md'))]
baseline = tools/'mobile-sync.json'
digest = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_text(encoding='utf8').encode()).hexdigest() for p in sources}
if '--reviewed' in sys.argv and '--check' not in sys.argv:
    baseline.write_text(json.dumps(digest, indent=2)+'\n', encoding='utf8')
elif digest != json.loads(baseline.read_text(encoding='utf8')):
    sys.exit('Review Gemini rules and run python tools/build.py --reviewed')
