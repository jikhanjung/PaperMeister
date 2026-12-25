"""Compare search modes on questions whose answers are known (devlog 20261225_P01, "시범과 평가").

The file is JSON: [{"q": "question", "docs": [doc ids that answer it], "kind": "concept"}, ...]
(`kind` optional: concept, multilingual, name — the results are also given per kind).
Read-only. Each question is asked as `--user` in each mode; recall@k and nDCG@k (binary).

    manage.py embed_eval questions.json --user jikhanjung
    manage.py embed_eval questions.json --user jikhanjung --modes text,hybrid --k 20 --per-question
"""
import json
import math
import time
from collections import defaultdict

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from library import search as library_search


def _scores(found: list[int], answers: set[int], k: int) -> tuple[float, float]:
    top = found[:k]
    recall = len(answers & set(top)) / len(answers)
    dcg = sum(1 / math.log2(i + 2) for i, d in enumerate(top) if d in answers)
    ideal = sum(1 / math.log2(i + 2) for i in range(min(k, len(answers))))
    return recall, dcg / ideal


class Command(BaseCommand):
    help = 'recall@k and nDCG@k of the search modes on a question file (read-only).'

    def add_arguments(self, parser):
        parser.add_argument('file')
        parser.add_argument('--user', required=True)
        parser.add_argument('--modes', default='text,semantic,hybrid')
        parser.add_argument('--k', type=int, default=10)
        parser.add_argument('--per-question', action='store_true')

    def handle(self, *args, file, user, modes, k, per_question, **options):
        try:
            questions = json.load(open(file, encoding='utf-8'))
        except (OSError, ValueError) as exc:
            raise CommandError(f'{file}: {exc}') from exc
        who = get_user_model().objects.filter(username=user).first()
        if who is None:
            raise CommandError(f'no user {user}')
        modes = [m for m in modes.split(',') if m]
        bad = [m for m in modes if m not in library_search.MODES]
        if bad:
            raise CommandError(f'modes are {", ".join(library_search.MODES)}')
        if any(m != 'text' for m in modes) and not library_search.semantic_ready():
            self.stdout.write('note: meaning search is not available here — semantic and hybrid fall back to text')
        totals = defaultdict(lambda: [0.0, 0.0, 0, 0.0])     # (mode, kind) → recall, ndcg, n, seconds
        for q in questions:
            answers = set(q['docs'])
            if not answers:
                continue
            row = []
            for mode in modes:
                started = time.monotonic()
                found = [r['document'].pk for r in library_search.search(
                    who, q['q'], limit=max(k, 50), snippets=False, mode=mode)]
                took = time.monotonic() - started
                recall, ndcg = _scores(found, answers, k)
                for kind in ['all'] + ([q['kind']] if q.get('kind') else []):
                    t = totals[(mode, kind)]
                    t[0] += recall
                    t[1] += ndcg
                    t[2] += 1
                    t[3] += took
                row.append(f'{mode} R{recall:.2f} N{ndcg:.2f}')
            if per_question:
                self.stdout.write(f'{q["q"][:60]:60}  ' + '  '.join(row))
        self.stdout.write(f'{"mode":10} {"kind":14} {"n":>4} {"recall@" + str(k):>10} {"nDCG@" + str(k):>9} {"s/q":>6}')
        for (mode, kind), (r, n_, n, s) in sorted(totals.items(), key=lambda kv: (kv[0][1] != 'all', kv[0][1], modes.index(kv[0][0]))):
            self.stdout.write(f'{mode:10} {kind:14} {n:4} {r / n:10.3f} {n_ / n:9.3f} {s / n:6.2f}')
