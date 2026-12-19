"""Read a finished genotype-level research report back into structured findings.

The genotype prompt asks for its answer in a fixed shape: a phenotype catalogue
with one column per background (section 4), a cascade matrix of dismech nodes
against backgrounds (section 7), and a verdict under each phenotype saying
whether the backgrounds were set against each other and how. That shape is the
point of the prompt, so it is worth reading back out rather than leaving in
prose, and this module does that: report in, tables out.

Why it is here rather than in a notebook. The matrix answers "what has already
been compared", which is the smaller half. The useful half for an informatics
group is the other one: phenotypes the literature already measures on two or
more backgrounds that **nobody has set side by side**, because each of those is
a side-by-side study someone could run now, with the papers for each arm
already in hand. ``candidates`` ranks exactly those, and nothing in it is
specific to 5XFAD.

The one judgement here is ``status``:

``done``
    Two or more backgrounds, compared head-to-head in one study under one
    protocol. Settled; the report already carries the answer.
``ready``
    Two or more backgrounds carry a readout, but no head-to-head study exists.
    A comparison is possible today from published data. This is the output the
    exercise is for.
``blocked``
    Fewer than two backgrounds have the phenotype measured at all. No
    comparison can be assembled until somebody measures a second background.

``ready`` is a lead, never a result. Two laboratories' numbers differ for many
reasons, which is why ``same_assay`` and ``ages`` are carried alongside: a
candidate whose arms used one assay at matched ages is a far stronger lead than
one that did not, and the caller can see which it has.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from .registry import ROOT

RESEARCH = ROOT / "research"

# A reference cell writes a PMID either as a bare `PMID:24709310` or as a
# markdown link built from `PMID: 24709310`. Both appear in one report, so
# matching only the spaced form silently drops arms and turns a `ready`
# candidate into a `blocked` one.
PMID = re.compile(r"PMID:?\s*(\d+)")

SECTION = re.compile(r"^## (?P<number>\d+)\. (?P<title>.+)$")
SUBSECTION = re.compile(r"^### (?P<id>\d+\.\d+) (?P<title>.+)$")
VERDICT = re.compile(r"\*\*Verdict:?\s*(?P<text>.+?)\*\*")
TAGS = re.compile(r"<[^>]+>")

HEAD_TO_HEAD = "head-to-head"
CROSS_STUDY = "cross-study"
NOT_STATED = "not stated"

# A verdict names a grade as often to deny it as to claim it: "the licence does
# not extend to cross-study contrasts" is a report saying there is no such
# comparison, and reading the phrase alone turns that into one. So a grade
# counts only where nothing negates it in the same clause.
NEGATION = re.compile(r"\b(not|no|never|cannot|can't|without|neither|nor|rather than)\b")
CLAUSE = re.compile(r"[.;:]")


def _graded(text: str) -> str:
    """The comparison grade a verdict claims, ignoring the ones it denies."""
    for grade in (HEAD_TO_HEAD, CROSS_STUDY):
        for hit in re.finditer(re.escape(grade), text):
            before = text[max(0, hit.start() - 120) : hit.start()]
            if not NEGATION.search(CLAUSE.split(before)[-1]):
                return grade
    return NOT_STATED


def report_path(slug: str, provider: str = "openscientist") -> Path:
    """Where ``scripts/run_research.sh`` leaves a finished report."""
    return RESEARCH / f"{slug}-deep-research-{provider}.md"


def _clean(text: str) -> str:
    """A cell as prose: no HTML icons, no markdown emphasis or code ticks."""
    return TAGS.sub("", text).replace("**", "").replace("`", "").strip()


@dataclass
class Subsection:
    """One phenotype of the catalogue: its table, by column, and its verdict."""

    id: str
    title: str
    columns: list[str] = field(default_factory=list)
    fields: dict[str, list[str]] = field(default_factory=dict)
    verdict: str = ""
    # The whole verdict paragraph. A run puts the headline in bold and then
    # qualifies it in the sentence after — "The comparison is `cross-study`, so
    # it is a lead and not proof" — so reading only the bold span loses the
    # grading that decides how much the comparison is worth.
    verdict_context: str = ""

    def row(self, name: str) -> list[str]:
        """A field's cells, one per column. Matched on prefix, as the report
        writes `readout / assay` where the prompt said `readout`."""
        for key, cells in self.fields.items():
            if key.startswith(name.lower()):
                return cells
        return []

    @property
    def comparison(self) -> str:
        """How the backgrounds were set against each other, per the verdict.

        The prompt grades these: head-to-head is evidence of a background
        effect, cross-study is only a lead. A verdict that says neither, or that
        names one only to rule it out, has not claimed a comparison at all.
        """
        return _graded((self.verdict_context or self.verdict).lower())


def parse(text: str) -> dict[str, list[Subsection]]:
    """Every numbered section of a report, as its subsections.

    Keyed by section number as a string, so a caller asks for ``"4"`` without
    knowing what the run titled it.
    """
    sections: dict[str, list[Subsection]] = {}
    current: list[Subsection] | None = None
    sub: Subsection | None = None

    for line in text.splitlines():
        if (hit := SECTION.match(line)) and not line.startswith("### "):
            current = sections.setdefault(hit.group("number"), [])
            sub = None
            continue
        if current is None:
            continue
        if hit := SUBSECTION.match(line):
            sub = Subsection(id=hit.group("id"), title=hit.group("title").strip())
            current.append(sub)
            continue
        if sub is None:
            continue
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if not cells:
                continue
            if set("".join(cells[1:])) <= {"-", " ", ":"}:
                continue  # the header rule, not a field
            if not sub.columns:
                sub.columns = cells[1:]
            else:
                sub.fields.setdefault(cells[0].lower(), cells[1:])
        elif hit := VERDICT.search(line):
            sub.verdict = _clean(hit.group("text"))
            sub.verdict_context = _clean(line)

    return sections


@dataclass
class Arm:
    """One side of a possible comparison: a background, and what was read on it.

    ``node`` is the cascade node the arm bears on, as the catalogue's
    ``mechanism step`` field names it. Arms of one phenotype need not share it:
    a readout taken on a panel of backgrounds can land on a later node than the
    same assay taken on a single background, and the catalogue says so per
    column rather than per phenotype.
    """

    background: str
    pmids: list[str]
    assay: str = ""
    age: str = ""
    node: str = ""


@dataclass
class Candidate:
    """A phenotype, and whether the literature already supports comparing it."""

    id: str
    phenotype: str
    status: str
    comparison: str
    arms: list[Arm]
    verdict: str = ""
    # The cascade node this candidate bears on, once ``by_node`` has split it.
    # Empty from ``candidates`` alone, where a phenotype may still span nodes.
    node: str = ""

    @property
    def same_assay(self) -> bool | None:
        """Whether every arm used the same assay. ``None`` with fewer than two.

        A cross-study contrast between two different assays is much the weaker
        lead, so this is the first thing to look at after ``status``.
        """
        if len(self.arms) < 2:
            return None
        return len({a.assay for a in self.arms}) == 1


def candidates(sections: dict[str, list[Subsection]]) -> list[Candidate]:
    """Rank the phenotype catalogue by whether a comparison can be assembled.

    An arm counts only where the report gives a reference for it: a column
    describing a background with no paper behind it cannot be one side of a
    comparison, however much prose it carries.
    """
    out: list[Candidate] = []
    for sub in sections.get("4", []):
        references = sub.row("reference")
        assays = sub.row("readout")
        ages = sub.row("age")
        steps = sub.row("mechanism step")
        arms = []
        for index, background in enumerate(sub.columns):
            cell = references[index] if index < len(references) else ""
            found = PMID.findall(cell)
            if not found:
                continue
            arms.append(
                Arm(
                    background=_clean(background),
                    pmids=found,
                    assay=_clean(assays[index]) if index < len(assays) else "",
                    age=_clean(ages[index]) if index < len(ages) else "",
                    node=_clean(steps[index]) if index < len(steps) else "",
                )
            )
        if len(arms) < 2:
            status = "blocked"
        elif sub.comparison == HEAD_TO_HEAD:
            status = "done"
        else:
            status = "ready"
        out.append(
            Candidate(
                id=sub.id,
                phenotype=sub.title,
                status=status,
                comparison=sub.comparison,
                arms=arms,
                verdict=sub.verdict,
            )
        )

    return sorted(out, key=lambda c: (STATUS_ORDER[c.status], -len(c.arms), c.id))


def matrix(text: str) -> list[dict]:
    """The cascade matrix: one row per node, one column per background.

    A genotype report prints the matrix twice, once as the deliverable and
    again in its assessment. They should agree, and a run that contradicts
    itself is reporting two different answers, so this refuses rather than
    picking one.
    """
    lines = text.splitlines()
    heads = [
        i
        for i, line in enumerate(lines)
        if line.startswith("| mechanistic phenotype |") and "<" not in line
    ]
    if not heads:
        raise SystemExit("this report carries no cascade matrix")

    tables = []
    for head in heads:
        columns = [c.strip() for c in lines[head].strip().strip("|").split("|")]
        rows = []
        for line in lines[head + 2 :]:
            if not line.startswith("|"):
                break
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            rows.append(dict(zip(columns, cells)))
        tables.append(rows)

    for other in tables[1:]:
        if other != tables[0]:
            raise SystemExit(
                "the report's copies of the cascade matrix disagree: "
                "it gives two different answers and neither can be trusted"
            )
    return tables[0]


NODE_COLUMN = "mechanistic phenotype"
DIFFERS_COLUMN = "differs"
UNPLACED_COLUMN = "unplaced"
NOT_COMPARED = "not compared"
PRESENT = {"X", "(X)"}


STATUS_ORDER = {"ready": 0, "done": 1, "blocked": 2}
SUFFIXES = "abcdefghijklmnopqrstuvwxyz"


def by_node(found: list[Candidate], rows: list[dict]) -> list[Candidate]:
    """One candidate per catalogue entry **per cascade node**, graded by the matrix.

    A catalogue entry is a heading in the report, not a node: the run files
    every readout it considers one phenotype under one heading, and those
    readouts can land on different nodes. 5XFAD's fibrillar-plaque entry is the
    case in point — two arms on plaque deposition, a third on cortical
    accumulation one node later — so the entry as a whole carries a status that
    only one of its nodes earned. Split per node and each part answers for the
    node it is actually about.

    Status then comes from the matrix rather than the arm count, because the
    arm count cannot see a comparison made *inside* one paper. A panel study
    that measures one phenotype across 23 backgrounds is one arm here and a
    head-to-head comparison there, and grading it from the arms alone calls it
    ``blocked`` when the report says the node is settled. The matrix's
    ``differs`` column is the report's own record of whether anybody compared
    the backgrounds at a node, so it decides ``done``, and the arms decide
    whether what is left is ``ready`` or ``blocked``.

    The verdict's grade is per entry, so a part the matrix says was never
    compared cannot keep a ``head-to-head`` grade it did not earn: it degrades
    to ``cross-study`` where the part still has two arms from separate papers,
    and to ``not stated`` where it has fewer.

    Parts of a split entry take a letter suffix (``4.2a``, ``4.2b``) in cascade
    order. An entry that lands on one node, or on none, keeps its id, so a
    reference to it survives this call.
    """
    order = {row.get(NODE_COLUMN, ""): index for index, row in enumerate(rows)}
    differs_at = {
        row.get(NODE_COLUMN, ""): (row.get(DIFFERS_COLUMN) or "").strip() for row in rows
    }

    out: list[Candidate] = []
    for candidate in found:
        groups: dict[str, list[Arm]] = {}
        for arm in candidate.arms:
            groups.setdefault(arm.node, []).append(arm)
        if not groups:
            out.append(candidate)
            continue

        nodes = sorted(groups, key=lambda node: (order.get(node, len(rows)), node))
        for index, node in enumerate(nodes):
            arms = groups[node]
            differs = differs_at.get(node, "")
            if differs and differs != NOT_COMPARED:
                status, comparison = "done", candidate.comparison
            elif len(arms) >= 2:
                status = "ready"
                comparison = (
                    CROSS_STUDY if candidate.comparison == HEAD_TO_HEAD else candidate.comparison
                )
            else:
                status = "blocked"
                comparison = (
                    NOT_STATED if candidate.comparison == HEAD_TO_HEAD else candidate.comparison
                )
            out.append(
                replace(
                    candidate,
                    id=candidate.id + (SUFFIXES[index] if len(nodes) > 1 else ""),
                    status=status,
                    comparison=comparison,
                    arms=arms,
                    node=node,
                )
            )

    return sorted(
        out,
        key=lambda c: (STATUS_ORDER[c.status], -len(c.arms), order.get(c.node, len(rows)), c.id),
    )


def node_status(rows: list[dict], found: list[Candidate]) -> list[dict]:
    """Per cascade node: was it compared, and could it be?

    The two halves of the report answer different questions and each is wrong
    about the other. The matrix knows whether anybody set the backgrounds
    against each other, because that is what its ``differs`` column records.
    But it marks a node ``not compared`` whether two backgrounds each carry a
    readout or nobody measured it at all, and those are opposite situations: the
    first is an experiment waiting to be run, the second needs new measurement
    before there is anything to run. The catalogue draws that distinction and
    holds the papers, but does not reach every node.

    So the status of a node is read from the matrix, and the papers for its arms
    from the catalogue:

    ``done``
        The ``differs`` column says anything but ``not compared``: somebody
        compared the backgrounds, whether they found a difference or not.
    ``ready``
        Not compared, and two or more *placed* backgrounds carry the phenotype.
        The comparison can be assembled from published data.
    ``blocked``
        Not compared, and fewer than two placed backgrounds carry it.

    The ``unplaced`` column never counts toward ``ready``. A finding that states
    no background cannot be one side of a comparison between backgrounds, which
    is the whole reason the matrix keeps that column apart.
    """
    papers: dict[str, list[str]] = {}
    phenotypes: dict[str, set[str]] = {}
    catalogued: dict[str, set[str]] = {}
    for candidate in found:
        for arm in candidate.arms:
            if not arm.node:
                continue
            papers.setdefault(arm.node, []).extend(arm.pmids)
            phenotypes.setdefault(arm.node, set()).add(candidate.phenotype)
            catalogued.setdefault(arm.node, set()).add(candidate.id)

    out = []
    for row in rows:
        node = row.get(NODE_COLUMN, "")
        differs = (row.get(DIFFERS_COLUMN) or "").strip()
        placed = [
            column
            for column, cell in row.items()
            if column not in (NODE_COLUMN, DIFFERS_COLUMN, UNPLACED_COLUMN)
            and cell.strip() in PRESENT
        ]
        if differs and differs != NOT_COMPARED:
            status = "done"
        elif len(placed) >= 2:
            status = "ready"
        else:
            status = "blocked"
        seen = sorted(set(papers.get(node, [])))
        out.append(
            {
                "node": node,
                "status": status,
                "differs": differs,
                "backgrounds_with_readout": len(placed),
                "placed": ", ".join(placed),
                "pmids": ", ".join(seen),
                "phenotypes": "; ".join(sorted(phenotypes.get(node, ()))),
                # Which catalogue entries cover this node. A node can be in the
                # matrix and in no catalogue entry at all: the matrix carries
                # every node of the cascade, while the catalogue carries only
                # the phenotypes somebody published a readout for.
                "catalogue_ids": ", ".join(sorted(catalogued.get(node, ()))),
            }
        )
    return out


def load(slug: str, provider: str = "openscientist") -> str:
    path = report_path(slug, provider)
    if not path.exists():
        raise SystemExit(f"no report at {path}. Run scripts/run_research.sh {slug} {provider}")
    return path.read_text(encoding="utf-8")


def summary(slug: str, provider: str = "openscientist") -> dict:
    """Everything this module reads out of one report, ready to serialise."""
    text = load(slug, provider)
    rows = matrix(text)
    # Per node, not per catalogue heading: a heading that spans two nodes would
    # otherwise hand both of them a status only one of them earned.
    found = by_node(candidates(parse(text)), rows)
    return {
        "slug": slug,
        "provider": provider,
        "matrix": rows,
        "nodes": node_status(rows, found),
        "candidates": [
            {**asdict(c), "same_assay": c.same_assay, "arm_count": len(c.arms)} for c in found
        ],
        "counts": {
            status: sum(1 for c in found if c.status == status)
            for status in ("ready", "done", "blocked")
        },
    }
