"""Bounded major_news checks by publisher for unstable same-second pagination."""
from collections import Counter, defaultdict

from . import corpus

KEY = "major_news"


def blocks(checks):
    """Bound both memory and the largest possible request span."""
    current = []
    for check in checks:
        if not check["unresolved"] or "issue" in check:
            continue
        if current and (len(current) >= 28 or
                        corpus.local(check["second"])-corpus.local(current[0]["second"]) >= 28*corpus.DAY):
            yield current
            current = []
        current.append(check)
    if current:
        yield current


def grouped_requests(c, proofs):
    """Share a request across nearby seconds for publishers with sparse output.

    Estimates only guide request cost. A count estimate never certifies coverage.
    Leave 20% headroom for missing articles and avoid gathering unrelated daytime
    output from sites that publish all day.
    """
    if len(proofs) < 2:
        return
    counts = defaultdict(Counter)
    for day, src, total in c.execute("""SELECT substr(published,1,10),publisher,count(*) FROM articles
            WHERE published BETWEEN ? AND ? GROUP BY 1,2""", (proofs[0].ts,proofs[-1].ts)):
        counts[src][day] = total
    providers = Counter(src for proof in proofs for src in proof.publishers)
    for src, frequency in providers.most_common():
        available = [p for p in proofs if p.next_offset(src) == 0]
        if len(available) < 2 or not any(p.publishers[src] for p in available):
            continue
        # The only article from a small publisher may have fallen between two
        # pages. Include adjacent target seconds even when that name was absent.
        known = sum(p.publishers[src] for p in available)
        if sum(counts[src].values()) <= min(corpus.CAP[KEY]*4//5, max(known+20, 2*known)):
            yield src, available
            continue
        if frequency < 2:
            continue
        pending = []
        observed = 0
        for proof in proofs:
            if src not in proof.publishers or proof.next_offset(src) != 0:
                continue
            if pending:
                amount = sum(n for d,n in counts[src].items() if pending[0].ts[:10] <= d <= proof.ts[:10])
                known = observed+proof.publishers[src]
                if amount > min(corpus.CAP[KEY]*4//5, max(known+20, 2*known)):
                    if len(pending) > 1:
                        yield src, pending
                    pending = []
                    observed = 0
            pending.append(proof)
            observed += proof.publishers[src]
        if len(pending) > 1:
            yield src, pending


def nearby_publishers(c, proof):
    """Last resort for a source absent on exactly this second, e.g. a one-off posting."""
    at = corpus.local(proof.ts)
    weights = Counter()
    for distance in range(1, 15):
        for nearby in (at-distance*corpus.DAY, at+distance*corpus.DAY):
            for (src,) in c.execute("SELECT DISTINCT publisher FROM articles WHERE published=?",
                                    (corpus.stamp(nearby),)):
                if (src not in proof.publishers and src not in proof.offsets
                        and src and src != "来源未标注"):
                    weights[src] += 15-distance
    return sorted(weights, key=lambda src: (-weights[src], src))[:16]


def cross_pages(expected, size):
    """A smaller page can reveal an item missed at every full-size offset."""
    # Check the tail early. An unstable last page can hide an entire publisher.
    smaller = max(1, size*7//8)
    starts = set()
    for limit, shift in ((size, 0), (smaller, 0), (size, size//4), (size, 3*size//4)):
        for offset in reversed(range(shift, expected, limit)):
            if (offset, limit) not in starts:
                yield offset, limit
                starts.add((offset, limit))
                if len(starts) >= 16:
                    return


def remaining_pages(expected, covered, visited):
    """Limited recovery for up to ten residual rows after publisher and regular probes."""
    if not 1 <= expected-covered <= 10:
        return
    cap = corpus.CAP[KEY]
    # 3,500-row seconds can exhaust the regular 16 requests before even
    # reaching the first few short pages. Shift a boundary, then vary its size.
    seen = set(visited)
    attempts = 0
    for width, phase in ((350, 0), (300, 75), (375, 0), (275, 0)):
        if width > cap:
            continue
        for offset in reversed(range(phase, min(expected, 16*cap), width)):
            if (offset, width) in seen:
                continue
            yield offset, width
            seen.add((offset, width))
            attempts += 1
            if attempts >= 48:
                return


def publisher_overlaps(proof, src, target):
    """Cross-check a publisher that itself needed multiple unstable pages.

    The filtered short page only tells us where to probe. It never adds rows
    to the evidence. A contradictory tail is not usable even as a hint.
    """
    totals = proof.publisher_totals.get(src, set())
    if len(totals) != 1 or proof.next_offset(src) is not None:
        return
    total = next(iter(totals))
    if not proof.publisher_rows[src] < total <= target:
        return
    cap = corpus.CAP[KEY]
    stop = min(total, 16*cap)
    # Try the ordinary publisher page boundaries first. A provider can return
    # 800 rows by default, although an explicit request is limited to 400.
    starts = [(max(0, edge-cap//2), cap) for edge in sorted(proof.offsets[src])
              if 0 < edge < stop]
    # A later invocation can continue past the 48-page allowance. Prefer
    # non-aligned boundaries when earlier passes leave a small residue.
    for width, phase in ((cap, 0), (cap*7//8, 0), (cap*3//4, cap//4), (cap, cap//2),
                         (cap*15//16, 0), (cap, cap//4), (cap*13//16, cap//8),
                         (cap, 3*cap//4), (cap*11//16, 0)):
        if width < 1:
            continue
        starts.extend((offset, width) for offset in range(phase, stop, width))
    for offset, size in dict.fromkeys(starts):
        if proof.publisher_rows[src] >= total or proof.covered >= target:
            break
        if (src, offset, size) not in proof.publisher_overlaps:
            yield offset, size
    # Only for a few remaining rows, try shifted windows with the provider's
    # observed default. An explicit page size is never set above the cap.
    normal = proof.offsets[src]
    step = normal.get(0)
    if not step or step <= cap or not 1 <= total-proof.publisher_rows[src] <= 10:
        return
    middle = [o+n//2 for o,n in sorted(normal.items()) if n and n > cap and o < stop]
    tail = range(total-step, max(0,total-16*step), -step)
    for offset in dict.fromkeys([*middle, *tail]):
        if proof.publisher_rows[src] >= total or proof.covered >= target:
            break
        if offset not in normal and (src, offset, None) not in proof.publisher_overlaps:
            yield offset, None


def reconcile(c, directory, before_request, progress, stats, since, until, max_pages=None):
    """Check observed publishers and look for sources missed by every original page."""
    def exhausted():
        return max_pages is not None and stats["pages"] >= max_pages

    def probe_source(proof, target, src, budget):
        while budget and not exhausted() and proof.covered < target:
            offset = proof.next_offset(src)
            if offset is None:
                break
            corpus.auxiliary_page(c, directory, KEY, [proof], offset, None, before_request,
                                  progress, stats, 32, src)
            budget -= 1
        return budget

    def probe_overlap(proof, target, offset, size, budget):
        # A new publisher may be visible only on a shifted page. Its own page
        # can prove multiplicity that overlapping receipts alone cannot prove.
        known = set(proof.publishers)
        corpus.auxiliary_page(c, directory, KEY, [proof], offset, size, before_request,
                              progress, stats, 32)
        for src in sorted(proof.publishers.keys() - known):
            if not budget or exhausted() or proof.covered >= target:
                break
            budget = probe_source(proof, target, src, budget)
        return budget

    checks = corpus.tied_seconds(c, since=since, until=until)
    for group in blocks(checks):
        if exhausted():
            return
        expected = {t["second"]: t["expected"] for t in group}
        proofs = []
        for ts, count in expected.items():
            proof = corpus.second_proof(c, directory, KEY, ts)
            if proof.covered < count:
                proofs.append(proof)
        for src, batch in grouped_requests(c, proofs):
            if exhausted():
                return
            batch = [p for p in batch if p.covered < expected[p.ts]]
            if len(batch) < 2 or (src, batch[0].ts, batch[-1].ts) in batch[0].batches:
                continue
            corpus.auxiliary_page(c, directory, KEY, batch, 0, None, before_request, progress,
                                  stats, 32, src)
        for proof in proofs:
            target = expected[proof.ts]
            filtered_budget = 48
            for src, _ in proof.publishers.most_common():
                if exhausted():
                    return
                if proof.covered >= target:
                    break
                probe_source(proof, target, src, 16)
                for offset, size in publisher_overlaps(proof, src, target):
                    if exhausted():
                        return
                    if not filtered_budget:
                        break
                    corpus.auxiliary_page(c, directory, KEY, [proof], offset, size, before_request,
                                          progress, stats, 32, src)
                    filtered_budget -= 1
            # A publisher with a single item can be absent from all original pages.
            # Both overlap passes share one allowance for newly seen publishers.
            new_budget = 16
            for offset, size in cross_pages(target, corpus.CAP[KEY]):
                if exhausted():
                    return
                if proof.covered >= target:
                    break
                if (offset, size) in proof.overlaps:
                    continue
                new_budget = probe_overlap(proof, target, offset, size, new_budget)
            if not exhausted() and proof.covered < target:
                for src in nearby_publishers(c, proof):
                    if exhausted() or proof.covered >= target:
                        break
                    corpus.auxiliary_page(c, directory, KEY, [proof], 0, None, before_request,
                                          progress, stats, 32, src)
            for offset, size in remaining_pages(target, proof.covered, proof.overlaps):
                if exhausted() or proof.covered >= target:
                    break
                new_budget = probe_overlap(proof, target, offset, size, new_budget)
